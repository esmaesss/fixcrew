"""`/fix` in a pull request, with a real git repo and a GitHub that is kept in memory."""

import contextlib

import httpx
import pytest
from test_github import BOT, NOW, FakeGitHub
from test_local import ShopAgents, git, repo  # noqa: F401

from fixcrew.demo import DemoSandbox
from fixcrew.github import ActionRun, GitHub, load_request, without_tests
from fixcrew.models import (
    Amount,
    ChangedTests,
    CheckResult,
    CodeRef,
    Conflict,
    FileEdit,
    FixExplanation,
)
from fixcrew.ports import Reply, ServiceError
from fixcrew.pulls import fix_request, load_pull
from fixcrew.questions import save_question
from fixcrew.unfinished import _explain, working_mark

SHA = "abcdef1234567890"  # What the fake GitHub calls every new commit.


class Agents(ShopAgents):
    conflict = changed = None

    def __init__(self, repo, **found):  # noqa: F811
        super().__init__(repo, lambda *_: None)
        self.found, self.issues = found, []

    def investigate(self, issue):
        self.issues.append(issue)
        reply = super().investigate(issue)
        changes = {"decision": "change_behaviour"} | self.found
        reply.value.__dict__.update(reply.value.model_copy(update=changes).__dict__)
        return reply

    def change_tests(self, issue, investigation, edits, tests, result, complaint):
        self.asked_to_change = tests
        return Reply(self.changed)

    def test_in_the_way(self, *_):
        return Reply(self.conflict)

    def fallbacks(self):
        return []


class Box(DemoSandbox):
    def __init__(self, failing=(), broken=()):
        super().__init__()
        self.runs, self.failing, self.broken = 5, list(failing), list(broken)

    def failing_tests(self):
        return self.failing

    def failing_details(self):
        return "what the failing tests printed"

    def run_tests(self, proof_test, edits, **options):
        self.options = options
        adapted = any(edit.path == "tests/test_shop.py" for edit in edits)
        if self.broken and not adapted:
            return CheckResult(passed=False, details="boom", broken=self.broken)
        return super().run_tests(proof_test, edits, **options)


@pytest.fixture
def server(repo):  # noqa: F811
    """A pull request whose code differs from the main branch, which is checked out."""
    git(repo, "checkout", "-qb", "feature/limit#1")
    (repo / "shop/only_here.py").write_text("HERE = True\n")
    (repo / ".fixcrew.yml").write_text("allow_private: true\nmax_files: 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "work")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    server = FakeGitHub()
    server.pull = {
        "number": 7, "title": "Shipping", "body": "Free <!-- secret mark -->", "state": "open",
        "merged": False, "mergeable": True, "base": {"ref": "main"},
        "head": {"ref": "feature/limit#1", "sha": head, "repo": {"full_name": "Me/Shop"}},
    }  # fmt: skip
    return server


@pytest.fixture
def ask(repo, server, tmp_path):  # noqa: F811
    def run(comment="/fix make the limit 150", user="dev", *, box=None, on_issue=False, **found):
        run.seen = []

        def make_agents(index, client, settings, runner, on_use):
            root = index.reader.root
            run.agents = Agents(root, **found)
            run.seen.append((root, (root / "shop/only_here.py").exists(), settings))
            return run.agents

        item = {"number": 7, "title": "Shipping", "body": "Free"}
        event = {
            "action": "created",
            "sender": {"login": user, "type": "User"},
            "issue": item if on_issue else item | {"pull_request": {}},
            "comment": server.add(comment, user),
            "repository": {"private": False, "default_branch": "main"},
        }
        return ActionRun(
            "issue_comment",
            event,
            repo,
            GitHub("me/shop", "token", transport=httpx.MockTransport(server)),
            client=object(),
            make_agents=make_agents,
            make_sandbox=lambda _, runner: contextlib.nullcontext(box or Box()),
            index_file=tmp_path / "action.sqlite",
            now=lambda: NOW,
        ).handle()

    run.seen = []
    return run


@pytest.fixture(autouse=True)
def no_search(monkeypatch):
    monkeypatch.setattr("fixcrew.index.RepoIndex.embed", lambda *_, **__: None)


def moves(server):
    return [(path, data) for method, path, data in server.calls if "/refs/" in path]


def last(server):
    return server.comments[-1]["body"]


@pytest.mark.parametrize(
    ("text", "result"),
    [
        ("/fix make it 150", ("make it 150", False)),
        (" /fix\nmake it\n150 ", ("make it\n150", False)),
        ("/fix", ("", False)),
        ("/fix-tests go", ("go", True)),
        ("/fixed it", None),
        ("/fix-it", None),
        ("please /fix this", None),
        (None, None),
    ],
)
def test_what_counts_as_a_request(text, result):
    assert fix_request(text) == result


def test_adds_one_commit_to_the_branch(ask, server, repo):  # noqa: F811
    head = server.pull["head"]["sha"]
    before = git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")
    assert ask().startswith("pull_request")
    # A `#` in the name of a branch must not cut the address.
    ((path, data),) = moves(server)
    assert path == "/git/refs/heads/feature/limit#1" and data == {"sha": SHA, "force": False}
    (commit,) = server.sent("/git/commits")
    assert commit["parents"] == [head] and commit["message"] == "[fixcrew] Wrong limit"
    (tree,) = server.sent("/git/trees")
    assert [entry["path"] for entry in tree["tree"]] == ["shop/cart.py", "tests/test_issue_1.py"]
    assert not server.sent("/pulls")
    assert f"/pull/7/commits/{SHA}" in last(server) and "What changed?" in last(server)
    assert "fixcrew:fix user=dev" in last(server) and "working" not in last(server)
    assert (git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")) == before
    assert git(repo, "worktree", "list").count("\n") == 0


def test_works_on_the_branch_with_the_settings_of_main(ask):
    ask()
    ((root, has_file, settings),) = ask.seen
    assert has_file and not root.exists()  # Its folder is gone afterwards.
    assert settings.max_files == 5 and not settings.allow_private


def test_agents_get_the_request_the_changes_and_the_talk(ask, server):
    server.add("I would take 150 <!-- fixcrew:plan AAAA -->", "reader")
    ask()
    (issue,) = ask.agents.issues
    assert issue.request == "make the limit 150" and "secret mark" not in issue.body
    assert "LIMIT = 100" in issue.changes and "Not shown: .env" in issue.changes
    assert "dev on shop/cart.py:16:\nWhy this limit?" in issue.comments
    assert "I would take 150" in issue.comments and "fixcrew:plan" not in issue.comments
    assert "make the limit 150" not in issue.comments


@pytest.mark.parametrize("user", ["reader", "triager", "stranger"])
def test_only_write_access_can_change_code(ask, server, user):
    assert ask(user=user).startswith("Stopped") and len(server.comments) == 1 and not ask.seen


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"state": "closed"}, "is closed"),
        ({"state": "closed", "merged": True}, "already merged"),
        ({"head": {"ref": "x", "sha": "1", "repo": {"full_name": "you/shop"}}}, "fork"),
        ({"head": {"ref": "x", "sha": "1", "repo": None}}, "fork"),
        ({"head": {"ref": "main", "sha": "1", "repo": {"full_name": "me/shop"}}}, "main branch"),
        ({"mergeable": False}, "Resolve conflicts"),
    ],
)
def test_pull_requests_that_cannot_be_changed(ask, server, change, words):
    server.pull |= change
    assert ask() == "Stopped: /fix is not possible here"
    assert words in last(server) and "fixcrew:" not in last(server)  # Uses up nothing.
    assert not ask.seen and not moves(server)


@pytest.mark.parametrize(
    ("comment", "on_issue", "words"),
    [
        ("/fix it", True, "add the label `ai-fix`"),
        ("/fix", False, "What should change?"),
        ("/fix-tests it", True, "add the label `ai-fix`"),
        ("/fix-tests", False, "found no request"),
    ],
)
def test_requests_that_lead_nowhere_are_explained(ask, server, comment, on_issue, words):
    assert ask(comment, on_issue=on_issue).startswith("Stopped")
    assert words in last(server) and not ask.seen


@pytest.mark.parametrize(
    ("decision", "words"),
    [
        ("unclear", "I need to ask you something"),
        ("too_big", "too big"),
        ("already_done", "already does this"),
        ("not_allowed", "not allowed"),
        ("tests_must_change", "existing test has to change"),
    ],
)
def test_a_question_changes_nothing_and_costs_no_fix(ask, server, decision, words):
    result = ask(decision=decision, notes="Which one? @dev", proof_test=None, diagnosis=None)
    assert result == f"question: {decision}"
    assert words in last(server) and "Which one?" in last(server) and "@dev" not in last(server)
    assert "fixcrew:question user=dev" in last(server) and "fixcrew:fix" not in last(server)
    assert not moves(server)


def test_same_behaviour_needs_no_proof_test(ask, server):
    assert ask(decision="keep_behaviour", proof_test=None).startswith("pull_request")
    (tree,) = server.sent("/git/trees")
    assert [entry["path"] for entry in tree["tree"]] == ["shop/cart.py"]
    assert "What will be different?" not in last(server)


def test_changed_behaviour_without_proof_is_not_committed(ask, server, repo):  # noqa: F811
    (repo / ".fixcrew.yml").write_text("unproven_fix: draft_pr\n")
    assert ask(proof_test=None).startswith("report") and not moves(server)
    assert "could not be proven" in last(server)


def test_failing_tests_stop_it_before_any_model(ask, server):
    assert ask(box=Box(failing=["tests/test_a.py::test_b"])) == "Stopped: failing tests"
    assert "`tests/test_a.py::test_b`" in last(server) and not ask.seen and not moves(server)


def test_broken_tests_are_named(ask, server):
    assert ask(box=Box(broken=["tests/test_a.py::test_old"])).startswith("report")
    assert "`tests/test_a.py::test_old`" in last(server) and not moves(server)


def test_nobodys_work_is_overwritten(ask, server):
    server.moved_to = "someone-elses-commit"
    assert ask().startswith("pull_request")
    assert "was not added" in last(server) and "/commits/" not in last(server)


def test_a_refused_commit_is_reported(ask, server, monkeypatch):
    def refuse(self, repo, edits, message, **_):  # noqa: F811
        from fixcrew.github import GitHubError

        raise GitHubError("protected branch")

    monkeypatch.setattr(GitHub, "commit", refuse)
    assert ask() == "Stopped: GitHubError" and "protected branch" in last(server)


def test_notes_before_merging(ask, server, repo):  # noqa: F811
    git(repo, "checkout", "-q", "feature/limit#1")
    (repo / ".github/workflows").mkdir(parents=True)
    (repo / ".github/workflows/ci.yml").write_text("on: push\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "ci")
    server.pull["head"]["sha"] = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    server.reviews = [
        {"user": {"login": name}, "state": state}
        for name, state in (("a", "APPROVED"), ("b", "APPROVED"), ("b", "DISMISSED"))
    ]
    ask()
    assert "approved by `a`." in last(server) and "other workflows" in last(server)


def test_fixes_and_requests_share_the_daily_limit(ask, server):
    for _ in range(10):
        server.add("<!-- fixcrew:fix user=dev -->", BOT)
    assert ask() == "Stopped: daily limit" and not ask.seen


def test_questions_have_a_limit_of_their_own(ask, server):
    for _ in range(49):
        server.add("<!-- fixcrew:question user=dev -->", BOT)
    assert ask().startswith("pull_request")
    server.add("<!-- fixcrew:question user=dev -->", BOT)
    assert ask() == "Stopped: daily limit" and "about `/fix`" in last(server)


def test_plan_approval_does_not_hold_up_a_request(ask, repo):  # noqa: F811
    (repo / ".fixcrew.yml").write_text("require_plan_approval: true\n")
    assert ask().startswith("pull_request")


def test_waits_until_github_knows_about_conflicts(server):
    waits = []

    def wait(seconds):
        waits.append(seconds)
        server.pull["mergeable"] = False

    server.pull["mergeable"] = None
    github = GitHub("me/shop", "token", transport=httpx.MockTransport(server))
    assert load_pull(github, 7, wait=wait).mergeable is False and len(waits) == 1


def test_a_stopped_request_says_how_to_go_on():
    from fixcrew.language import Texts
    from fixcrew.unfinished import MARK

    mark = working_mark(Texts(False), "/fix")
    text = _explain("me/shop", f"<!-- fixcrew:fix user=dev -->{mark}", MARK.search(mark))
    assert "write your request with `/fix`" in text and "fixcrew:fix user=dev" in text


def test_code_is_fetched_with_the_token_in_the_environment(repo, tmp_path, monkeypatch):  # noqa: F811
    """The usual case: the runner has only the newest commit of the main branch."""
    from fixcrew.pulls import code_of

    git(repo, "checkout", "-qb", "other")
    (repo / "new.txt").write_text("new")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "new")
    commit = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth=1", "--branch=main", f"file://{repo}", str(clone))
    monkeypatch.setenv("GITHUB_SERVER_URL", f"file://{tmp_path}")
    with code_of(clone, "shop", commit, "secret-token") as folder:
        assert (folder / "new.txt").read_text() == "new"
    assert "secret-token" not in (clone / ".git/config").read_text()
    assert not folder.exists()


def test_an_old_test_in_the_way_leads_to_a_question(ask, server, monkeypatch):
    ref = CodeRef(path="tests/test_shop.py", start_line=8, end_line=11)
    conflict = Conflict(notes="The test expects 45.00", places=[ref])
    monkeypatch.setattr(Agents, "conflict", conflict)
    assert ask(box=Box(broken=["tests/test_shop.py::test_sum"])).startswith("question")
    body = last(server)
    assert "An existing test has to change too" in body and "The test expects 45.00" in body
    assert "tests/test_shop.py#L8-L11" in body and "I did not change anything." in body
    assert "fixcrew:question" in body and not moves(server)


SUM = "tests/test_shop.py::tests.test_shop::test_sum_with_shipping"
FAILING = "tests/test_shop.py::tests.test_shop::test_failed_order_changes_nothing"


@pytest.fixture
def in_the_way(repo, monkeypatch):  # noqa: F811
    """`test_sum_with_shipping` expects 45.00 and has to expect 46.00."""
    ref = CodeRef(path="tests/test_shop.py", start_line=8, end_line=11)
    conflict = Conflict(notes="The test expects 45.00", places=[ref], tests=[SUM])
    text = (repo / "tests/test_shop.py").read_text().replace("== 4_500", "== 4_600")
    edit = FileEdit(path="tests/test_shop.py", new_text=text)
    monkeypatch.setattr(Agents, "conflict", conflict)
    monkeypatch.setattr(Agents, "changed", ChangedTests(edits=[edit], reasoning="4000 + 600"))


def test_code_and_tests_are_two_commits_that_arrive_together(ask, server, in_the_way):
    result = ask("/fix-tests make shipping cost 6.00", box=Box(broken=[SUM]))
    assert result.startswith("pull_request") and ask.agents.asked_to_change == [SUM]
    assert ask.agents.issues[0].may_change_tests
    code, tests = server.sent("/git/trees")
    assert [entry["path"] for entry in code["tree"]] == ["shop/cart.py", "tests/test_issue_1.py"]
    assert [entry["path"] for entry in tests["tree"]] == ["tests/test_shop.py"]
    first, second = server.sent("/git/commits")
    assert first["parents"] == [server.pull["head"]["sha"]] and second["parents"] == [SHA]
    assert tests["base_tree"] == "tree-of-first" and second["message"].endswith("(tests)")
    assert len(moves(server)) == 1  # Nobody can see the first one alone.
    body = last(server)
    assert (
        "-    assert cart.getSum() == 4_500" in body
        and "+    assert cart.getSum() == 4_600" in body
    )
    assert "[The code](" in body and "[The tests](" in body and "4000 + 600" in body


def test_old_words_about_tests_are_not_shown(ask, server, in_the_way, monkeypatch):
    """Real answer from the first trial on GitHub: it was written before the test was adapted."""
    why = FixExplanation(
        reasoning="Kargo `shop/cart.py` içinde 600 oldu. Sınır değişmedi.\n\n- Tek satır değişti.\n"
        "Mevcut `tests/test_shop.py` testi 4_500 bekliyor ve bozulacak, testler değiştirilmedi.",
        pros=["Değişiklik tek satır"],
        cons=["test_sum_with_shipping testi başarısız olur", "Müşteri daha çok öder"],
    )
    write = Agents.write_patch

    def write_patch(self, *args):
        reply = write(self, *args)
        return Reply(reply.value.model_copy(update={"explanation": why}), reply.tokens)

    monkeypatch.setattr(Agents, "write_patch", write_patch)
    assert ask("/fix-tests make shipping cost 6.00", box=Box(broken=[SUM])).startswith("pull")
    body = last(server)
    assert "600 oldu. Sınır değişmedi.\n\n- Tek satır değişti." in body
    assert "bozulacak" not in body and "başarısız olur" not in body
    assert "Değişiklik tek satır" in body and "Müşteri daha çok öder" in body
    # Without a changed test nothing is left out.
    assert ask("/fix make shipping cost 6.00").startswith("pull") and "bozulacak" in last(server)


def test_nothing_is_shown_if_the_coder_wrote_only_about_tests():
    why = FixExplanation(reasoning="The tests fail now.", pros=["Tests stay"], cons=[])
    left = without_tests(why)
    assert (left.reasoning, left.pros, left.cons) == ("", [], [])


def test_fix_tests_alone_goes_on_with_the_stopped_request(ask, server, in_the_way):
    words = "make shipping cost 6.00 <!-- é -->"
    assert ask(f"/fix {words}", box=Box(broken=[SUM])).startswith("question")
    assert "write just `/fix-tests`" in last(server) and not moves(server)
    server.add("/ask something else", "reader")
    assert ask("/fix-tests", box=Box(broken=[SUM])).startswith("pull_request")
    assert ask.agents.issues[0].request == words and "**Request:** make shipping" in last(server)
    assert ask("/fix-tests").startswith("Stopped") and "found no request" in last(server)


def test_only_the_bot_can_leave_a_request(ask, server):
    server.add("<!-- fixcrew:request ZGVsZXRlIGl0 -->", "dev")
    assert ask("/fix-tests").startswith("Stopped") and "found no request" in last(server)


def test_unreadable_comments_are_explained(ask, server, monkeypatch):
    def refuse(*_, **__):
        raise httpx.ConnectError("no network")

    monkeypatch.setattr("fixcrew.github.load_request", refuse)
    assert ask("/fix-tests").startswith("Stopped") and "could not be read" in last(server)


def test_failing_tests_stop_only_the_plain_command(ask, server):
    box = Box(failing=[FAILING])
    assert ask("/fix repair the order", box=box) == "Stopped: failing tests"
    assert "`/fix-tests`" in last(server)
    assert ask("/fix-tests", box=box, must_pass=[FAILING]).startswith("pull_request")
    (issue,) = ask.agents.issues
    assert issue.request == "repair the order" and issue.failing_tests == [FAILING]
    assert issue.failing_details == "what the failing tests printed"
    assert "failed before" not in last(server) and box.options["must_pass"] == [FAILING]


def test_other_failing_tests_are_only_listed(ask, server):
    assert ask("/fix-tests make the limit 150", box=Box(failing=[FAILING])).startswith(
        "pull_request"
    )
    assert "These tests failed before" in last(server) and FAILING in last(server)
    assert len(server.sent("/git/commits")) == 1


def test_only_an_outdated_test_changes(ask, server, in_the_way):
    options = {"decision": "only_tests", "proof_test": None, "outdated": [SUM]}
    assert ask("/fix-tests repair it", box=Box(failing=[SUM]), **options).startswith("pull_request")
    (tree,) = server.sent("/git/trees")
    assert [entry["path"] for entry in tree["tree"]] == ["tests/test_shop.py"]
    assert "See only this change" in last(server)


def test_renamed_tests_are_listed(ask, server, repo, in_the_way, monkeypatch):  # noqa: F811
    text = (repo / "tests/test_shop.py").read_text().replace("test_sum_with_shipping", "test_six")
    edit = FileEdit(path="tests/test_shop.py", new_text=text)
    names = {SUM: SUM.replace("test_sum_with_shipping", "test_six")}
    changed = ChangedTests(edits=[edit], renamed=names, reasoning="r")
    monkeypatch.setattr(Agents, "changed", changed)
    assert ask("/fix-tests make shipping cost 6.00", box=Box(broken=[SUM])).startswith("pull")
    assert "### Renamed tests" in last(server)
    assert f"`{SUM}` → `{names[SUM]}`" in last(server)


def test_amounts_are_shown(ask, server, monkeypatch):
    amounts = [
        Amount(asked="150 TL", known="100.00", known_in_code="10_000"),
        Amount(asked="2 lira"),
    ]
    monkeypatch.setattr(Agents, "read_amounts", lambda *_: Reply(amounts), raising=False)
    write = Agents.write_patch

    def write_patch(self, *args):
        reply = write(self, *args)
        for edit in reply.value.edits:
            edit.__dict__["new_text"] = edit.new_text.replace("10_000", "15_000")
        return reply

    monkeypatch.setattr(Agents, "write_patch", write_patch)
    assert ask("/fix make the limit 150 TL").startswith("pull_request")
    assert "### Amounts\n- 150 TL → `15_000` (example: 100.00 → `10_000`)" in last(server)
    assert "- 2 lira: I found no number" in last(server)


def test_unread_amounts_are_mentioned(ask, server, monkeypatch):
    def refuse(*_):
        raise ServiceError("no answer")

    monkeypatch.setattr(Agents, "read_amounts", refuse, raising=False)
    assert ask("/fix make the limit 150").startswith("pull_request")
    assert "I could not check the units" in last(server)
    assert ask("/fix make it cheaper").startswith("pull_request")
    assert "### Amounts" not in last(server)


def test_deleted_tests_are_listed_with_the_reason(ask, server, repo, in_the_way, monkeypatch):  # noqa: F811
    from fixcrew.testedits import remove_tests

    text = (repo / "tests/test_shop.py").read_text()
    left = remove_tests("tests/test_shop.py", text, ["test_sum_with_shipping"])
    edit = FileEdit(path="tests/test_shop.py", new_text=left)
    changed = ChangedTests(edits=[edit], deleted={SUM: "There is no shipping"}, reasoning="r")
    monkeypatch.setattr(Agents, "changed", changed)
    box = Box(broken=[SUM])
    assert ask("/fix-tests remove shipping", box=box).startswith("pull_request")
    assert "### Deleted tests" in last(server) and "There is no shipping" in last(server)
    assert box.options == {"must_pass": [], "deleted": [SUM]}


def test_questions_name_the_command_that_was_used(ask, server):
    ask("/fix-tests do it", decision="unclear", notes="Which?", proof_test=None, diagnosis=None)
    assert "`/fix-tests <your request>`" in last(server)


def test_tests_that_are_made_while_they_run_are_left_to_the_person(ask, server, monkeypatch):
    made = "tests/test_shop.py::tests.test_shop::test_made_up"
    ref = CodeRef(path="tests/test_shop.py", start_line=8, end_line=11)
    conflict = Conflict(notes="It expects 45.00", places=[ref], tests=[made])
    monkeypatch.setattr(Agents, "conflict", conflict)
    result = ask("/fix-tests make shipping cost 6.00", box=Box(broken=[made]))
    assert result.startswith("question") and not moves(server)
    assert "changed by hand" in last(server) and "It expects 45.00" in last(server)
    assert "fixcrew:request" not in last(server)


ASKS = {
    "decision": "unclear", "notes": "n", "proof_test": None, "diagnosis": None,
    "question": "What should the cart show?", "choices": ["The pieces", "The products"],
}  # fmt: skip


def test_a_question_is_answered_with_a_number(ask, server):
    assert ask("/fix this is not right", **ASKS).startswith("question")
    asked = last(server)
    assert "**What should the cart show?**\n\n1. The pieces\n2. The products" in asked
    assert "`/fix 1`" in asked and not moves(server)
    assert ask("/fix 2 but only for users").startswith("pull_request")
    (issue,) = ask.agents.issues
    assert "this is not right" in issue.request and "Answer: 2. The products" in issue.request
    assert "**Request:** The products (added: but only for users)" in last(server)
    assert ask("/fix 1").startswith("Stopped") and "No question with numbers" in last(server)


def test_an_answer_can_lead_to_the_next_question(ask, server):
    ask("/fix this is not right", **ASKS)
    ask("/fix 1", **ASKS | {"question": "Where?", "choices": ["At the top", "At the bottom"]})
    assert "**Where?**" in last(server)
    assert ask("/fix 2").startswith("pull_request")  # The first question is closed.
    request = ask.agents.issues[0].request
    assert "Answer: 1. The pieces" in request and "Answer: 2. At the bottom" in request


def test_the_same_answer_can_be_sent_again_if_nothing_came_out(ask, server):
    ask("/fix this is not right", **ASKS)
    assert ask("/fix 1", box=Box(failing=[FAILING])) == "Stopped: failing tests"
    assert ask("/fix 1").startswith("pull_request")
    assert ask.agents.issues[0].subject


def test_an_answer_stopped_by_a_test_goes_on_with_fix_tests(ask, server, in_the_way):
    ask("/fix this is not right", **ASKS)
    assert ask("/fix 1", box=Box(broken=[SUM])).startswith("question")
    assert ask("/fix-tests", box=Box(broken=[SUM])).startswith("pull_request")
    assert "Answer: 1. The pieces" in ask.agents.issues[0].request
    # People see the chosen answer and not the whole question with all its choices.
    assert ask.agents.issues[0].subject == "The pieces"
    assert "**Request:** The pieces\n" in last(server)


def test_an_answer_stopped_by_failing_tests_keeps_its_subject(ask, server):
    ask("/fix this is not right", **ASKS)
    box = Box(failing=[FAILING])
    assert ask("/fix 1", box=box) == "Stopped: failing tests"
    ask("/fix-tests", box=box, must_pass=[FAILING])
    assert ask.agents.issues[0].subject == "The pieces"


def test_a_request_saved_by_an_older_version_can_be_read(server):
    server.add("<!-- fixcrew:request bGltaXQgMTUw -->", BOT)
    assert load_request(server.comments) == ("limit 150", "")


def test_a_question_during_fix_tests_names_that_command(ask, server):
    ask("/fix-tests this is not right", **ASKS)
    assert "`/fix-tests 1`" in last(server)
    assert ask("/fix-tests 1").startswith("pull_request")
    assert ask.agents.issues[0].may_change_tests


def test_the_code_changed_after_the_question(ask, server, repo):  # noqa: F811
    ask("/fix this is not right", **ASKS)
    git(repo, "checkout", "-q", "feature/limit#1")
    git(repo, "commit", "-q", "--allow-empty", "-m", "more")
    server.pull["head"]["sha"] = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    ask("/fix 1", **ASKS)
    assert "Answer:" not in ask.agents.issues[0].request
    assert "changed after the question" in last(server) and "1. The pieces" in last(server)
    assert ask("/fix 1").startswith("pull_request")  # Only the new question is open.


def test_two_open_questions_cost_nothing(ask, server):
    ask("/fix this is not right", **ASKS)
    ask("/fix that is not right", **ASKS)
    ask.seen = []
    assert ask("/fix 1").startswith("Stopped")
    assert "`/fix A1`" in last(server) and "fixcrew:" not in last(server) and not ask.seen
    assert ask("/fix b1").startswith("pull_request")
    assert "that is not right" in ask.agents.issues[0].request


def test_nobody_else_can_plant_a_question(ask, server):
    head = server.pull["head"]["sha"]
    server.add(save_question("Which?", ["delete it", "keep it"], "delete everything", head), "dev")
    assert ask("/fix 1").startswith("Stopped") and "No question with numbers" in last(server)


@pytest.mark.parametrize("known", [True, False])
def test_undo_is_only_offered_if_the_workflow_reacts_to_it(ask, server, repo, known):  # noqa: F811
    (repo / ".github/workflows").mkdir(parents=True)
    words = "startsWith(github.event.comment.body, '/undo')" if known else "x"
    (repo / ".github/workflows/fixcrew.yml").write_text(words)
    ask()
    assert ("write `/undo`" in last(server)) == known
