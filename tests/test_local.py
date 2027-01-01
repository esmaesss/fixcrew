import contextlib
import shutil
import subprocess
from pathlib import Path

import pytest

from fixcrew.demo import DemoSandbox
from fixcrew.local import ConsentNeeded, NotAllowed, Workspace
from fixcrew.models import (
    CodeRef,
    Diagnosis,
    FileEdit,
    FixExplanation,
    Investigation,
    Patch,
    Plan,
    Review,
)
from fixcrew.ports import Reply, ServiceError

SHOP = Path(__file__).parent.parent / "examples" / "shop"


class NoModels:
    keys: dict = {}
    chains: dict = {}

    def health(self):
        return {}

    def chat(self, *arguments, **options):
        raise ServiceError("no models in tests")

    embed = chat


class ShopAgents:
    """Fix the shipping limit of the sample shop."""

    def __init__(self, repo, on_use):
        self.repo = repo
        self.on_use = on_use

    def investigate(self, issue):
        self.on_use("detective", "read_file", "shop/cart.py")
        diagnosis = Diagnosis(
            title="Wrong limit",
            why_it_is_a_bug="> instead of >=",
            trigger_scenarios=["Exactly 100.00"],
            evidence=[CodeRef(path="shop/cart.py", start_line=16, end_line=16)],
        )
        proof = FileEdit(path="tests/test_issue_1.py", new_text="def test_limit():\n    pass\n")
        return Reply(Investigation(notes="n", diagnosis=diagnosis, proof_test=proof), 10)

    def read_amounts(self, issue, investigation):
        return Reply([])

    def check_proof(self, issue, investigation, result):
        return Reply(None)

    def plan(self, issue, investigation, memory):
        return Reply(Plan(files=["shop/cart.py"], approach="Use >="), 10)

    def write_patch(self, issue, investigation, plan, memory):
        text = (self.repo / "shop/cart.py").read_text().replace("> 10_000", ">= 10_000")
        why = FixExplanation(reasoning="r", pros=[], cons=[])
        return Reply(
            Patch(edits=[FileEdit(path="shop/cart.py", new_text=text)], explanation=why), 5
        )

    def review(self, issue, investigation, edits, tests):
        test = FileEdit(path="tests/test_new_2.py", new_text="def test_two(): ...\n")
        return Reply(Review(passed=True, old_behaviour_test=test), 10)


def git(repo, *arguments):
    done = subprocess.run(["git", "-C", repo, *arguments], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("FIXCREW_CACHE", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root, ignore=shutil.ignore_patterns("__pycache__"))
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.com")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")
    return root


@pytest.fixture
def workspace(repo):
    sandbox = DemoSandbox()
    sandbox.runs = 5  # The next test run passes.
    made = Workspace(
        repo,
        client=NoModels(),
        make_agents=lambda on_use, settings: ShopAgents(repo, on_use),
        make_sandbox=lambda: contextlib.nullcontext(sandbox),
    )
    yield made
    made.index.close()


@pytest.fixture
def fixed(workspace):
    workspace.give_consent()
    run = workspace.start_run("Shipping is wrong", wait=True)
    assert run.outcome == "pull_request", run.reason
    return run


def confirm(workspace, action, run):
    return workspace.confirm(workspace.prepare(action, run.id)["token"])


def test_nothing_is_sent_before_the_user_agrees(workspace):
    for action in (lambda: workspace.ask("What?"), lambda: workspace.start_run("Bug")):
        with pytest.raises(ConsentNeeded):
            action()
    workspace.give_consent()
    assert workspace.consent


def test_a_run_changes_no_files_and_is_saved(workspace, repo, fixed):
    assert git(repo, "status", "--porcelain") == ""
    saved = workspace.run(fixed.id)
    assert saved.status == "done" and "+        if total >= 10_000:" in saved.diff
    assert saved.activity[0]["detail"] == "shop/cart.py"


def test_apply_makes_one_commit_and_undo_reverts_it(workspace, repo, fixed):
    (repo / "notes.txt").write_text("mine")
    git(repo, "add", "notes.txt")
    before = (repo / "shop/cart.py").read_text()

    run = confirm(workspace, "apply", fixed)
    assert git(repo, "log", "-1", "--format=%s") == "[fixcrew] fix: Shipping is wrong"
    changed = git(repo, "show", "--name-only", "--format=", run.commit).split()
    assert changed == ["shop/cart.py", "tests/test_issue_1.py"]
    assert git(repo, "status", "--porcelain") == "A  notes.txt"  # The user's own work is untouched.
    with pytest.raises(NotAllowed, match="already"):
        workspace.prepare("apply", run.id)

    git(repo, "commit", "-qm", "notes")
    confirm(workspace, "undo", run)
    assert (repo / "shop/cart.py").read_text() == before
    assert not (repo / "tests/test_issue_1.py").exists()
    confirm(workspace, "apply", run)  # It can be applied again.


def test_confirmation_works_once_and_only_for_the_same_state(workspace, repo, fixed):
    with pytest.raises(NotAllowed, match="expired"):
        workspace.confirm("made-up")
    token = workspace.prepare("apply", fixed.id)["token"]
    git(repo, "commit", "-q", "--allow-empty", "-m", "other")
    with pytest.raises(NotAllowed, match="changed in the meantime"):
        workspace.confirm(token)
    with pytest.raises(NotAllowed, match="expired"):
        workspace.confirm(token)


def test_changed_files_are_never_overwritten(workspace, repo, fixed):
    (repo / "shop/cart.py").write_text("my own work\n")
    with pytest.raises(NotAllowed, match="has changed"):
        workspace.prepare("apply", fixed.id)
    assert (repo / "shop/cart.py").read_text() == "my own work\n"


def test_a_failing_commit_leaves_everything_as_it_was(workspace, repo, fixed):
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(NotAllowed):
        confirm(workspace, "apply", fixed)
    assert git(repo, "status", "--porcelain") == ""
    assert not workspace.run(fixed.id).commit


def test_a_failed_undo_leaves_everything_as_it_was(workspace, repo, fixed):
    run = confirm(workspace, "apply", fixed)
    text = (repo / "shop/cart.py").read_text()
    (repo / "shop/cart.py").write_text(text.replace(">= 10_000", ">= 20_000"))
    git(repo, "commit", "-qam", "later change")
    with pytest.raises(NotAllowed, match="could not be undone"):
        confirm(workspace, "undo", run)
    assert git(repo, "status", "--porcelain") == ""


def test_a_merge_in_progress_is_left_alone(workspace, repo, fixed):
    run = confirm(workspace, "apply", fixed)
    (repo / ".git/REVERT_HEAD").write_text(git(repo, "rev-parse", "HEAD"))
    with pytest.raises(NotAllowed, match="in progress"):
        workspace.prepare("undo", run.id)
    assert (repo / ".git/REVERT_HEAD").exists()


def test_plan_approval_continues_the_run(workspace, repo):
    (repo / ".fixcrew.yml").write_text("require_plan_approval: true\n")
    workspace.give_consent()
    run = workspace.start_run("Bug", wait=True)
    assert run.outcome == "awaiting_plan_approval" and not run.diff
    with pytest.raises(NotAllowed):
        workspace.prepare("apply", run.id)
    workspace.approve_plan(run.id)
    with workspace._busy:  # Wait until the run is over.
        pass
    assert workspace.run(run.id).outcome == "pull_request"


def test_existing_tests_are_locked_unless_allowed_for_one_run(workspace, repo):
    class EditsTests(ShopAgents):
        def write_patch(self, issue, investigation, plan, memory):
            reply = super().write_patch(issue, investigation, plan, memory)
            text = (self.repo / "tests/test_shop.py").read_text() + "\n# changed\n"
            reply.value.edits.append(FileEdit(path="tests/test_shop.py", new_text=text))
            return reply

    workspace._make_agents = lambda on_use, settings: EditsTests(repo, on_use)
    workspace.give_consent()
    locked = workspace.start_run("Bug", wait=True)
    assert locked.outcome == "report" and "existing tests cannot be changed" in locked.failures[0]
    allowed = workspace.start_run("Bug", wait=True, may_edit_tests=True)
    assert allowed.outcome == "pull_request"
    confirm(workspace, "apply", allowed)
    assert "# changed" in (repo / "tests/test_shop.py").read_text()


def test_one_run_at_a_time(workspace):
    workspace.give_consent()
    with workspace._busy, pytest.raises(NotAllowed, match="already working"):
        workspace.start_run("Bug")


def test_an_unexpected_error_ends_the_run_with_a_reason(workspace):
    workspace.give_consent()
    workspace._make_agents = lambda on_use, settings: 1 / 0
    run = workspace.start_run("Bug", wait=True)
    assert run.status == "done" and "ZeroDivisionError" in run.reason
    assert not workspace._busy.locked()


def test_interrupted_runs_are_marked(workspace, repo, fixed):
    fixed.status = "running"
    workspace._save("runs", fixed)
    again = Workspace(repo, client=NoModels())
    assert again.run(fixed.id).status == "stopped"
    again.index.close()


def test_chat_is_saved_and_can_be_deleted(workspace):
    workspace.give_consent()
    chat, _ = workspace.ask("en çok hangi dil kullanılmış?")
    workspace.ask("hangi diller var?", chat.id)
    assert [turn.question for turn in workspace.conversation(chat.id).turns] == [
        "en çok hangi dil kullanılmış?",
        "hangi diller var?",
    ]
    workspace.delete_conversation(chat.id)
    assert workspace.conversations() == []
    with pytest.raises(KeyError):
        workspace.conversation("../../consent")
