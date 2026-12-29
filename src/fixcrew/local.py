"""Everything the command line and the web dashboard can do with one repo on this computer."""

import difflib
import hashlib
import json
import re
import secrets
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from fixcrew.chat import ChatAnswer, Progress, RepoChat
from fixcrew.config import Settings, load_settings
from fixcrew.index import RepoIndex, cache_folder
from fixcrew.llm import ModelClient, load_keys
from fixcrew.models import FileEdit, Investigation, Issue, Patch, Plan
from fixcrew.patching import PatchError, apply_edits, describe_edits
from fixcrew.ports import Agents, Sandbox, ServiceError
from fixcrew.reader import RepoReader
from fixcrew.rules import check_patch
from fixcrew.runners import choose_runner

Action = Literal["apply", "undo"]
CONFIRM_SECONDS = 300
MAX_ACTIVITY = 300
ID = re.compile(r"[0-9a-f]{12}")


class NotAllowed(Exception):
    """The request cannot be carried out. The message is meant for the user."""


class ConsentNeeded(NotAllowed):
    """The user has not agreed yet that parts of the code go to the model providers."""


class Run(BaseModel):
    id: str
    issue: Issue
    started_at: float
    finished_at: float | None = None
    status: Literal["running", "done", "stopped"] = "running"
    demo: bool = False
    may_edit_tests: bool = False
    active: str = ""
    steps: list[dict[str, Any]] = []
    activity: list[dict[str, str]] = []
    outcome: str = ""
    reason: str = ""
    investigation: Investigation | None = None
    proven: bool = False
    plan: Plan | None = None
    patch: Patch | None = None
    failures: list[str] = []
    review: str = ""
    diff: str = ""
    before: dict[str, str | None] = {}
    tokens: int = 0
    attempts: int = 0
    fallbacks: list[str] = []
    commit: str = ""
    undone_by: str = ""


class Turn(BaseModel):
    question: str
    asked_at: float
    answer: dict[str, Any]


class Conversation(BaseModel):
    id: str
    title: str
    updated_at: float
    turns: list[Turn] = []


def _digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def make_diff(repo: Path, edits: list[FileEdit]) -> str:
    parts = []
    for edit in edits:
        target = repo / edit.path
        old = target.read_bytes().decode("utf-8", "replace") if target.is_file() else ""
        parts += difflib.unified_diff(
            old.splitlines(),
            (edit.new_text or "").splitlines(),
            f"a/{edit.path}" if old else "/dev/null",
            f"b/{edit.path}" if edit.new_text is not None else "/dev/null",
            lineterm="",
        )
    return "\n".join(parts)


def run_edits(run: Run) -> list[FileEdit]:
    """The fix together with the test that proves it."""
    edits = list(run.patch.edits) if run.patch else []
    if edits and run.investigation and run.investigation.proof_test:
        edits.append(run.investigation.proof_test)
    return edits


class Workspace:
    def __init__(
        self,
        repo: Path,
        *,
        client: ModelClient | None = None,
        make_agents: Callable[[Callable[[str, str, str], None], Settings], Agents] | None = None,
        make_sandbox: Callable[[], AbstractContextManager[Sandbox]] | None = None,
    ) -> None:
        self.repo = repo.resolve()
        name = hashlib.sha256(str(self.repo).encode()).hexdigest()[:16]
        self.folder = cache_folder() / name
        for kind in ("runs", "chats"):
            (self.folder / kind).mkdir(parents=True, exist_ok=True)
        self.client = client or ModelClient(
            {**load_keys(self.repo), **load_keys()},
            chains=load_settings(self.repo).models,
            health_file=cache_folder() / "models.json",
        )
        self.index = RepoIndex(RepoReader(self.repo), database=self.folder / "index.sqlite")
        self.chat = RepoChat(self.index, self.client)
        self._make_agents = make_agents or self._model_agents
        self._make_sandbox = make_sandbox or self._docker_sandbox
        self._busy = threading.Lock()  # One crew run at a time.
        self._git_lock = threading.Lock()
        self._live: dict[str, Run] = {}
        self._confirmations: dict[str, tuple[float, Action, str, str]] = {}
        for run in self.runs():
            if run.status == "running":  # The program was closed during this run.
                run.status, run.active = "stopped", ""
                run.reason = "FixCrew was closed before this run ended"
                self._save("runs", run)

    # Consent

    @property
    def consent(self) -> bool:
        return (self.folder / "consent").exists() or load_settings(self.repo).allow_private

    def give_consent(self) -> None:
        (self.folder / "consent").write_text(str(time.time()))

    def _require_consent(self) -> None:
        if not self.consent:
            raise ConsentNeeded(
                "Parts of this repo's code are sent to NVIDIA and Google to answer. Agree first."
            )

    # Storage

    def _save(self, kind: str, item: Run | Conversation) -> None:
        target = self.folder / kind / f"{item.id}.json"
        temporary = target.with_suffix(f".{secrets.token_hex(4)}.tmp")
        temporary.write_text(item.model_dump_json(), "utf-8")
        temporary.replace(target)

    def _load[T: BaseModel](self, kind: str, item_id: str, model: type[T]) -> T:
        path = self.folder / kind / f"{item_id}.json"
        if not ID.fullmatch(item_id) or not path.is_file():
            raise KeyError(item_id)
        return model.model_validate_json(path.read_text("utf-8"))

    def _load_all[T: BaseModel](self, kind: str, model: type[T]) -> list[T]:
        items = []
        for path in (self.folder / kind).glob("*.json"):
            try:
                items.append(model.model_validate_json(path.read_text("utf-8")))
            except ValueError:
                continue  # Written by another version of FixCrew.
        return items

    # Chat

    def prepare_index(self) -> None:
        self.index.update()
        if self.consent:
            self.index.embed(self.client)

    def conversations(self) -> list[Conversation]:
        return sorted(self._load_all("chats", Conversation), key=lambda item: -item.updated_at)

    def conversation(self, chat_id: str) -> Conversation:
        return self._load("chats", chat_id, Conversation)

    def delete_conversation(self, chat_id: str) -> None:
        self.conversation(chat_id)
        (self.folder / "chats" / f"{chat_id}.json").unlink()

    def ask(
        self, question: str, chat_id: str | None = None, on_progress: Progress = lambda k, d: None
    ) -> tuple[Conversation, ChatAnswer]:
        self._require_consent()
        question = question.strip()
        if not question:
            raise NotAllowed("The question is empty")
        chat = (
            self.conversation(chat_id)
            if chat_id
            else Conversation(id=secrets.token_hex(6), title=question[:80], updated_at=time.time())
        )
        self.prepare_index()
        turns = [(turn.question, turn.answer["text"]) for turn in chat.turns]
        answer = self.chat.ask(question, turns, on_progress)
        saved = {**asdict(answer), "sources": [item.model_dump() for item in answer.sources]}
        chat.turns.append(Turn(question=question, asked_at=time.time(), answer=saved))
        chat.updated_at = time.time()
        self._save("chats", chat)
        return chat, answer

    # Crew runs

    def _model_agents(self, on_use: Callable[[str, str, str], None], settings: Settings) -> Agents:
        from fixcrew.agents import ModelAgents

        self.prepare_index()
        runner = choose_runner(self.repo, settings)
        return ModelAgents(self.index, self.client, settings, runner=runner, on_use=on_use)

    def _docker_sandbox(self) -> AbstractContextManager[Sandbox]:
        from fixcrew.sandbox import DockerSandbox

        return DockerSandbox(self.repo, runner=choose_runner(self.repo, load_settings(self.repo)))

    def runs(self) -> list[Run]:
        saved = {run.id: run for run in self._load_all("runs", Run)} | dict(self._live)
        return sorted(saved.values(), key=lambda run: -run.started_at)

    def run(self, run_id: str) -> Run:
        return self._live.get(run_id) or self._load("runs", run_id, Run)

    def start_run(
        self,
        title: str,
        body: str = "",
        *,
        number: int | None = None,
        demo: bool = False,
        may_edit_tests: bool = False,
        wait: bool = False,
        on_event: Callable[[Run], None] = lambda run: None,
    ) -> Run:
        if not demo:
            self._require_consent()
        if not title.strip():
            raise NotAllowed("Describe the bug first")
        number = number or 1 + max((run.issue.number for run in self.runs()), default=0)
        run = Run(
            id=secrets.token_hex(6),
            issue=Issue(number=number, title=title.strip(), body=body),
            started_at=time.time(),
            demo=demo,
            may_edit_tests=may_edit_tests,
        )
        self._launch(run, None, wait, on_event)
        return run

    def approve_plan(self, run_id: str) -> Run:
        """Continue a run that stopped to let a person read the plan."""
        old = self.run(run_id)
        if old.outcome != "awaiting_plan_approval" or not (old.plan and old.investigation):
            raise NotAllowed("This run has no plan that waits for approval")
        run = old.model_copy(deep=True)
        run.status, run.outcome, run.reason, run.finished_at = "running", "", "", None
        self._launch(run, (old.investigation, old.proven, old.plan), False, lambda run: None)
        return run

    def _launch(
        self,
        run: Run,
        approved: tuple[Investigation, bool, Plan] | None,
        wait: bool,
        on_event: Callable[[Run], None],
    ) -> None:
        if not self._busy.acquire(blocking=False):
            raise NotAllowed("The crew is already working on another bug")
        self._live[run.id] = run

        def work() -> None:
            try:
                self._work(run, approved, on_event)
            except Exception as error:  # A run must always end with a readable reason.
                known = isinstance(error, (ServiceError, PatchError, NotAllowed))
                run.outcome = "report"
                run.reason = str(error) if known else f"Unexpected {type(error).__name__}: {error}"
            finally:
                run.status, run.active, run.finished_at = "done", "", time.time()
                self._save("runs", run)
                self._live.pop(run.id, None)
                self._busy.release()
                on_event(run)

        try:
            self._save("runs", run)
        except BaseException:
            self._live.pop(run.id, None)
            self._busy.release()
            raise
        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def _work(
        self,
        run: Run,
        approved: tuple[Investigation, bool, Plan] | None,
        on_event: Callable[[Run], None],
    ) -> None:
        # Imported here so that chat and history start without loading LangGraph.
        from fixcrew.crew import ApprovedPlan, Step, run_crew

        def on_start(agent: str) -> None:
            run.active = agent
            on_event(run)

        def on_step(step: Step) -> None:
            run.steps = [*run.steps, asdict(step)]
            run.tokens += step.tokens
            run.active = ""
            self._save("runs", run)
            on_event(run)

        def on_use(agent: str, tool: str, detail: str) -> None:
            entry = {"agent": agent, "tool": tool, "detail": detail}
            run.activity = [*run.activity[-MAX_ACTIVITY:], entry]
            on_event(run)

        if run.demo:
            self._demo(run, on_start, on_step)
            return
        settings = load_settings(self.repo)
        agents = self._make_agents(on_use, settings)
        agents.may_edit_tests = run.may_edit_tests
        with self._make_sandbox() as sandbox:
            agents.sandbox = sandbox
            state = run_crew(
                run.issue,
                self.repo,
                agents,
                sandbox,
                settings,
                approved=ApprovedPlan(*approved) if approved else None,
                may_edit_tests=run.may_edit_tests,
                on_start=on_start,
                on_step=on_step,
            )
        self._finish(run, state)
        run.fallbacks = getattr(agents, "fallbacks", list)()
        run.before = {
            edit.path: _digest(self.repo / edit.path)
            for edit in run_edits(run)
            if not Path(edit.path).is_absolute()
        }

    def _finish(self, run: Run, state: Any, repo: Path | None = None) -> None:
        run.investigation = state.get("investigation", run.investigation)
        run.proven = state.get("proven", run.proven)
        run.plan = state.get("plan", run.plan)
        run.attempts = state.get("attempts", 0)
        run.failures = [failure.summary() for failure in state.get("failures", [])]
        run.outcome, run.reason = state["outcome"], state["reason"]
        if run.outcome in ("pull_request", "draft_pull_request"):
            # Only an approved patch is kept. A failed one must never be applied.
            run.patch = state["patch"]
            run.diff = make_diff(repo or self.repo, run_edits(run))

    def _demo(self, run: Run, on_start: Callable, on_step: Callable) -> None:
        import tempfile

        from fixcrew.crew import run_crew
        from fixcrew.demo import DEMO_ISSUE, DemoAgents, DemoSandbox, create_demo_repo

        run.issue = DEMO_ISSUE

        def slowly(agent: str) -> None:
            on_start(agent)
            time.sleep(1.5)  # Otherwise the demo is over before anybody sees it.

        with tempfile.TemporaryDirectory() as folder:
            repo = create_demo_repo(Path(folder))
            state = run_crew(
                DEMO_ISSUE, repo, DemoAgents(), DemoSandbox(), Settings(),
                on_start=slowly, on_step=on_step,
            )  # fmt: skip
            self._finish(run, state, repo)

    # Changing the repo: always two steps, and nothing can switch that off.

    def _git(self, *arguments: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(self.repo), *arguments], capture_output=True, text=True, timeout=120
        )
        if done.returncode:
            raise NotAllowed((done.stderr or done.stdout).strip()[:500] or "git failed")
        return done.stdout.strip()

    def branch(self) -> str:
        try:
            return self._git("branch", "--show-current") or "detached HEAD"
        except (NotAllowed, OSError):
            return ""

    def _check_action(self, action: Action, run: Run) -> str:
        """Return a fingerprint of the current situation, or explain why it is not possible."""
        if run.demo:
            raise NotAllowed("A demo run has no real change")
        if not self.branch():
            raise NotAllowed("This folder is not a Git repo, so a change could not be undone")
        unfinished = (
            "MERGE_HEAD", "REVERT_HEAD", "CHERRY_PICK_HEAD", "rebase-merge", "rebase-apply"
        )  # fmt: skip
        if any((self.repo / self._git("rev-parse", "--git-path", n)).exists() for n in unfinished):
            raise NotAllowed("Finish the merge, rebase or revert that is in progress first")
        paths = [edit.path for edit in run_edits(run)]
        if not paths or run.outcome not in ("pull_request", "draft_pull_request"):
            raise NotAllowed("This run has no approved fix")
        if action == "apply":
            if run.commit and not run.undone_by:
                raise NotAllowed("This fix has already been applied")
            for path in paths:
                if _digest(self.repo / path) != run.before.get(path):
                    raise NotAllowed(f"{path} has changed since this run. Start a new run.")
            problems = check_patch(
                describe_edits(self.repo, run_edits(run)),
                load_settings(self.repo),
                may_edit_tests=run.may_edit_tests,
            )
            if problems:
                raise NotAllowed("; ".join(problems))
        elif not run.commit or run.undone_by:
            raise NotAllowed("There is no applied fix to undo")
        if self._git("status", "--porcelain", "--untracked-files=all", "--", *paths):
            raise NotAllowed("These files have changes that are not committed. Commit them first.")
        return f"{self.branch()} {self._git('rev-parse', 'HEAD')}"

    def prepare(self, action: Action, run_id: str) -> dict[str, Any]:
        """Step 1: say exactly what would happen and hand out a code that works once."""
        run = self.run(run_id)
        with self._git_lock:
            fingerprint = self._check_action(action, run)
            now = time.time()
            self._confirmations = {
                key: value for key, value in self._confirmations.items() if value[0] > now
            }
            token = secrets.token_urlsafe(24)
            self._confirmations[token] = (now + CONFIRM_SECONDS, action, run_id, fingerprint)
        return {
            "token": token,
            "action": action,
            "branch": self.branch(),
            "files": [edit.path for edit in run_edits(run)],
            "message": self._message(run) if action == "apply" else f"Revert {run.commit[:10]}",
            "seconds": CONFIRM_SECONDS,
        }

    @staticmethod
    def _message(run: Run) -> str:
        return f"[fixcrew] fix: {' '.join(run.issue.title.split())[:80]}"

    def confirm(self, token: str) -> Run:
        """Step 2: carry it out, if nothing has changed since step 1."""
        with self._git_lock:
            expires, action, run_id, fingerprint = self._confirmations.pop(
                token, (0.0, "apply", "", "")
            )
            if expires < time.time():
                raise NotAllowed("The confirmation has expired. Start again.")
            run = self.run(run_id)
            if self._check_action(action, run) != fingerprint:
                raise NotAllowed("The repo has changed in the meantime. Start again.")
            if action == "apply":
                run.commit, run.undone_by = self._apply(run), ""
            else:
                run.undone_by = self._undo(run)
            self._save("runs", run)
        self.index.update()
        return run

    def _apply(self, run: Run) -> str:
        edits = run_edits(run)
        paths = [edit.path for edit in edits]
        old = {p: (self.repo / p).read_bytes() for p in paths if (self.repo / p).is_file()}
        try:
            apply_edits(self.repo, edits)
            self._git("add", "--", *paths)
            # `--only` leaves files alone that the user has staged for another commit.
            self._git("commit", "-m", self._message(run), "--only", "--", *paths)
        except (NotAllowed, PatchError, OSError, subprocess.TimeoutExpired):
            for path in paths:
                if path in old:
                    (self.repo / path).write_bytes(old[path])
                else:
                    (self.repo / path).unlink(missing_ok=True)
            subprocess.run(
                ["git", "-C", str(self.repo), "reset", "-q", "--", *paths], capture_output=True
            )
            raise
        return self._git("rev-parse", "HEAD")

    def _undo(self, run: Run) -> str:
        try:
            self._git("revert", "--no-edit", run.commit)
        except NotAllowed as error:
            subprocess.run(["git", "-C", str(self.repo), "revert", "--abort"], capture_output=True)
            raise NotAllowed(f"The fix could not be undone automatically: {error}") from error
        return self._git("rev-parse", "HEAD")

    # Overview

    def status(self) -> dict[str, Any]:
        settings = load_settings(self.repo)
        resting = self.client.health()
        return {
            "repo": self.repo.name,
            "branch": self.branch(),
            "consent": self.consent,
            "keys": {name: name in self.client.keys for name in ("nvidia", "gemini")},
            "settings": json.loads(settings.model_dump_json()),
            "semantic": self.index.semantic_note,
            "models": {
                role: [
                    {"name": name, "problem": resting.get(name, "")}
                    for name in self.client.available(role)
                ]
                for role in self.client.chains
            },
            "languages": [
                {"name": name, "files": files, "lines": lines}
                for name, files, lines in self.index.reader.languages()
            ],
        }
