"""Run FixCrew inside GitHub Actions: labels, `/ask`, `/review`, a live comment and pull requests.

There is no code here that merges or approves anything.
"""

import base64
import difflib
import json
import os
import re
import sqlite3
import subprocess
import time
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx

from fixcrew.agents import ModelAgents
from fixcrew.chat import RepoChat
from fixcrew.citations import outside_code, tidy
from fixcrew.config import ConfigError, Settings, load_settings
from fixcrew.crew import ApprovedPlan, CrewState, run_crew
from fixcrew.index import RepoIndex, cache_folder
from fixcrew.language import Texts, is_turkish
from fixcrew.live import LiveComment
from fixcrew.llm import ModelClient, load_keys
from fixcrew.loop import Tool
from fixcrew.models import ChangedTests, FileEdit, FixExplanation, Investigation, Issue, Plan
from fixcrew.ports import ServiceError
from fixcrew.pulls import (
    GitError,
    Pull,
    approved_by,
    as_issue,
    branch_path,
    code_of,
    fix_request,
    load_pull,
    open_fix_of,
    why_not,
)
from fixcrew.questions import (
    Answer,
    close_question,
    looks_like_answer,
    read_answer,
    save_question,
)
from fixcrew.reader import RepoReader
from fixcrew.review import review_changes
from fixcrew.runners import choose_runner
from fixcrew.sandbox import DockerSandbox
from fixcrew.testedits import locate
from fixcrew.unfinished import close_unfinished, working_mark

FIX_LABEL = "ai-fix"
ISSUE_ITSELF = 0  # Marks a question that is the issue and not one of its comments.
APPROVED_LABEL = "ai-fix-approved"
BOT = "github-actions[bot]"
MARK = re.compile(
    r"<!-- fixcrew:(fix|ask|review|question) user=([\w\[\]-]+)(?: question=(\d+))? -->"
)
SAVED_REQUEST = re.compile(r"<!-- fixcrew:request ([\w+/=]*)(?: ([\w+/=]+))? -->")
ABOUT_TESTS = re.compile(r"\btest", re.I)
SAVED_PLAN = re.compile(r"<!-- fixcrew:plan ([\w+/=]+) -->")
MAX_COMMENT = 60_000
# More new pieces than this would use up the quota that the question itself needs.
MAX_NEW_PIECES = 60
INDEX_SECONDS = 25 * 60  # The job in the workflow file may take 40 minutes.
END_OF_ANSWER = "<!-- fixcrew:end -->"  # What follows was added by us and not by the model.
ONLY_READ = ("*Kod okunarak çıkarıldı, çalıştırılmadı.*", "*Worked out by reading, not run.*")


class GitHubError(Exception):
    """GitHub refused a request."""


class Moved(Exception):
    """The branch got another commit, or the pull request was closed, while FixCrew worked."""


class GitHub:
    def __init__(
        self, repo: str, token: str, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.repo = repo
        self.token = token
        self._http = httpx.Client(
            base_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "fixcrew",
            },
            timeout=30,
            transport=transport or httpx.HTTPTransport(retries=2),
        )

    def call(self, method: str, path: str, **options: Any) -> Any:
        response = self._http.request(method, f"/repos/{self.repo}{path}", **options)
        if response.status_code >= 400:
            try:
                message = response.json().get("message", "")
            except ValueError:
                message = ""
            raise GitHubError(
                f"GitHub answered {response.status_code} to {method} {path} {message}"
            )
        return response.json() if response.content else None

    def pages(self, path: str, limit: int = 1000, **parameters: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, limit // 100 + 1):
            found = self.call("GET", path, params={**parameters, "per_page": 100, "page": page})
            items += found
            if len(found) < 100:
                break
        return items

    def permission(self, user: str) -> Literal["write", "read", "none"]:
        """The real permission. Being able to add a label is not proof: triage users can too."""
        level = self.call("GET", f"/collaborators/{user}/permission")["permission"]
        return {"admin": "write", "write": "write", "read": "read"}.get(level, "none")

    def comment(self, issue: int, body: str) -> int:
        data = {"body": body[:MAX_COMMENT]}
        return self.call("POST", f"/issues/{issue}/comments", json=data)["id"]

    def edit_comment(self, comment: int, body: str) -> None:
        data = {"body": body[:MAX_COMMENT]}
        self.call("PATCH", f"/issues/comments/{comment}", json=data)

    def remove_label(self, issue: int, label: str) -> None:
        try:
            self.call("DELETE", f"/issues/{issue}/labels/{label}")
        except GitHubError:
            pass  # Somebody was faster.

    def commit(
        self, repo: Path, edits: list[FileEdit], message: str, *, after: str | None = None
    ) -> str:
        """Commit through the API, so nothing in the repo (such as a hook) can run here.

        `after` is a commit made here before. Without it, the new one follows the code in `repo`.
        """
        if after:
            parent, base = after, self.call("GET", f"/git/commits/{after}")["tree"]["sha"]
        else:
            parent, base = (_git(repo, "rev-parse", name) for name in ("HEAD", "HEAD^{tree}"))
        entries = []
        for edit in edits:
            listed = _git(repo, "ls-files", "-s", "--", edit.path)
            entry: dict[str, Any] = {
                "path": edit.path,
                "mode": listed.split()[0] if listed else "100644",
                "type": "blob",
            }
            entry |= {"sha": None} if edit.new_text is None else {"content": edit.new_text}
            entries.append(entry)
        tree = self.call(
            "POST",
            "/git/trees",
            json={"base_tree": base, "tree": entries},
        )["sha"]
        data = {"message": message, "tree": tree, "parents": [parent]}
        return self.call("POST", "/git/commits", json=data)["sha"]

    def add_commits(
        self, repo: Path, pull: Pull, steps: list[tuple[list[FileEdit], str]]
    ) -> list[str]:
        """Add all these commits to the branch of a pull request, or raise Moved and add none."""
        now = load_pull(self, pull.number, tries=1)
        if not now.is_open or now.head != pull.head:
            raise Moved
        commits: list[str] = []
        for edits, message in steps:
            after = commits[-1] if commits else None
            commits.append(self.commit(repo, edits, message, after=after))
        try:
            # Without force, GitHub refuses it if somebody was faster.
            data = {"sha": commits[-1], "force": False}
            self.call("PATCH", branch_path(pull.branch), json=data)
        except GitHubError as error:
            if load_pull(self, pull.number, tries=1).head != pull.head:
                raise Moved from error
            raise
        return commits

    def open_pull_request(
        self, repo: Path, issue: Issue, edits: list[FileEdit], body: str, *, draft: bool, base: str
    ) -> str:
        title = f"[fixcrew] fix: {' '.join(issue.title.split())[:80]}"
        commit = self.commit(repo, edits, title)
        branch = f"fixcrew/issue-{issue.number}-{commit[:7]}"
        self.call("POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": commit})
        try:
            return self.call(
                "POST",
                "/pulls",
                json={
                    "title": title, "head": branch, "base": base, "body": body[:MAX_COMMENT],
                    "draft": draft,
                },
            )["html_url"]  # fmt: skip
        except GitHubError as error:
            raise GitHubError(
                f"The fix is on the branch `{branch}`, but the pull request could not be opened. "
                "Allow it under Settings > Actions > General > 'Allow GitHub Actions to create "
                f"and approve pull requests'. ({error})"
            ) from error


def _git(repo: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *arguments], capture_output=True, text=True, timeout=60
    )
    if done.returncode:
        raise GitHubError(f"git {arguments[0]} failed: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


PING_OR_ADDRESS = re.compile(
    r"(?P<url>(?<![^\s(*_~])https?://[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?:[/?#][^\s<>()\[\]`]*)?)"
    r"|[@#](?=\w)"
)


def safe(text: str) -> str:
    """Model text must not ping people, close other issues or imitate our hidden marks."""
    text = text.replace("<!--", "&lt;!--")
    # Code is left as it is: GitHub does not ping from there, and people may copy it.
    # The same goes for web addresses. Only what GitHub surely shows as a link is trusted here.
    return outside_code(
        text,
        lambda part: PING_OR_ADDRESS.sub(lambda m: m[0] if m["url"] else f"{m[0]}\u200b", part),
    )


def with_links(text: str, repo: str, commit: str) -> str:
    def link(match: re.Match[str]) -> str:
        path, start, end = match.groups()
        lines = f"#L{start}" + (f"-L{end}" if end else "")
        name = f"{path}:{start}" + (f"-{end}" if end else "")
        return f"[`{name}`](https://github.com/{repo}/blob/{commit}/{path}{lines})"

    place = re.compile(r"\[([\w@./()-]+\.\w+):(\d+)(?:-(\d+))?\](?!\()")
    return outside_code(text, lambda part: place.sub(link, part))


def _list(items: list[str]) -> str:
    return "\n".join(f"- {safe(item)}" for item in items)


def without_tests(why: FixExplanation) -> FixExplanation:
    """The Coder wrote this before the existing tests were adapted, so what it says about tests is
    no longer true. The program shows the changed tests and the result itself."""

    def others(texts: list[str]) -> list[str]:
        return [text for text in texts if not ABOUT_TESTS.search(text)]

    lines = why.reasoning.splitlines()
    kept = [" ".join(others(re.split(r"(?<=[.!?])\s+", line))) for line in lines]
    left = [new for new, old in zip(kept, lines, strict=True) if new or not old]
    reasoning = "\n".join(left).strip()
    return why.model_copy(
        update={"reasoning": reasoning, "pros": others(why.pros), "cons": others(why.cons)}
    )


def explain(
    t: Texts,
    state: CrewState,
    fallbacks: list[str],
    link: Callable[[str], str],
    *,
    request: bool = False,
) -> str:
    """The explanation for people, used in the pull request and in the report."""
    parts = []
    investigation = state.get("investigation")
    diagnosis = investigation.diagnosis if investigation else None
    if diagnosis:
        places = " ".join(
            link(f"[{ref.path}:{ref.start_line}-{ref.end_line}]") for ref in diagnosis.evidence
        )
        why = t("Neden hata?", "Why is it a bug?")
        when = t("Ne zaman ortaya çıkar?", "When does it appear?")
        if request:
            why = t("İstek nasıl anlaşıldı?", "How was the request understood?")
            when = t("Ne farklı olacak?", "What will be different?")
        parts.append(f"### {why}\n{safe(diagnosis.why_it_is_a_bug)}\n\n{places}")
        if investigation.decision != "keep_behaviour":
            parts.append(f"### {when}\n{_list(diagnosis.trigger_scenarios)}")
    elif investigation:
        parts.append(f"### {t('Bulgular', 'Findings')}\n{safe(investigation.notes)}")
    if state["outcome"] in ("pull_request", "draft_pull_request"):
        why = state["patch"].explanation
        if state.get("changed_tests") and state["patch"].edits:
            why = without_tests(why)
        title = t("Ne değişti?", "What changed?") if request else t("Düzeltme", "The fix")
        if why.reasoning or why.pros or why.cons:
            parts.append(f"### {title}\n{safe(why.reasoning)}".strip())
        if why.pros:
            parts.append(f"**{t('Artıları', 'Pros')}**\n{_list(why.pros)}")
        if why.cons:
            parts.append(f"**{t('Eksileri', 'Cons')}**\n{_list(why.cons)}")
        tests = state["tests"].details.strip()
        parts.append(
            f"### {t('Testler', 'Tests')}\n"
            + t("Testler internetsiz Docker kutusunda geçti.", "Passed in Docker without network.")
            + (
                t(
                    f"\n\nEleştirmen'in yazdığı {kept} ek test hem eski hem yeni kodda geçti.",
                    f"\n\n{kept} extra tests by the Critic pass on the old and on the new code.",
                )
                if (kept := state.get("kept", 0))
                else ""
            )
            + (f"\n\n{safe(tests[-1500:])}" if tests else "")
        )
    elif state.get("plan"):
        plan = state["plan"]
        files = _list([f"`{path}`" for path in plan.files])
        parts.append(f"### Plan\n{safe(plan.approach)}\n\n{files}")
        if plan.risks:
            parts.append(f"**{t('Riskler', 'Risks')}**\n{_list(plan.risks)}")
    failures = state.get("failures", [])
    if failures:
        title = t("Tutmayan denemeler", "Failed attempts")
        parts.append(f"### {title}\n{_list([failure.summary() for failure in failures])}")
        if state["outcome"] == "report":
            details = failures[-1].details[-3000:].replace("```", "'''").replace("<!--", "")
            parts.append(f"```\n{details}\n```")
    if fallbacks:
        title = t("Yedek model kullanıldı", "Fallback models were used")
        parts.append(f"**{title}**\n{_list(fallbacks)}")
    seconds = sum(step.seconds for step in state["steps"])
    parts.append(
        f"<sub>{t('Deneme', 'Attempts')}: {state.get('attempts', 0)} · "
        f"Token: {state.get('tokens', 0)} · {t('Süre', 'Time')}: {seconds:.0f} s</sub>"
    )
    return "\n\n".join(parts)


def save_plan(state: CrewState) -> str:
    data = {
        "investigation": state["investigation"].model_dump(),
        "proven": state["proven"],
        "plan": state["plan"].model_dump(),
    }
    packed = base64.b64encode(zlib.compress(json.dumps(data).encode())).decode()
    return f"<!-- fixcrew:plan {packed} -->"


def save_request(request: str, subject: str = "") -> str:
    """Hidden in the comment, so that `/fix-tests` alone can go on with it.

    An empty request means that the last one is done. `subject` is the chosen answer after
    `/fix 1`: then the request holds the whole question and is too long to show to people.
    """
    parts = [base64.b64encode(text.encode()).decode() for text in (request, subject)]
    return f"<!-- fixcrew:request {' '.join(parts).rstrip()} -->"


def load_request(comments: list[dict[str, Any]]) -> tuple[str, str]:
    """The last request that a test stopped, and its subject. Only the bot's comments count."""
    for comment in reversed(comments):
        found = SAVED_REQUEST.search(comment["body"] or "")
        if found and comment["user"]["login"] == BOT:
            request, subject = (
                base64.b64decode(part or "").decode("utf-8", "replace") for part in found.groups()
            )
            return request, subject
    return "", ""


def amounts_text(t: Texts, state: CrewState) -> str:
    """Every amount of the request and the number for it in the code."""
    checked = state.get("amounts", [])
    unread = state["investigation"].amounts is None
    if not checked and not unread:
        return ""
    lines = []
    for item in checked:
        asked, known = (" ".join(text.split()) for text in (item.amount.asked, item.amount.known))
        if item.result == "right":
            example = f"{known} → `{item.amount.known_in_code}`"
            lines.append(f"{asked} → `{item.written}` ({t('örnek', 'example')}: {example})")
        else:
            lines.append(
                f"{asked}: "
                + t(
                    "kodda doğrudan karşılığını bulamadım, bunu sen kontrol et",
                    "I found no number in the code that clearly stands for it, please check it",
                )
            )
    if unread:
        lines.append(
            t(
                "Tutarların birimini kontrol edemedim, merge etmeden önce sen bak",
                "I could not check the units of the amounts, please do so before you merge",
            )
        )
    return f"### {t('Tutarlar', 'Amounts')}\n{_list(lines)}"


def changed_tests_text(t: Texts, repo: Path, changed: ChangedTests) -> str:
    """Every changed test before and after, and the deleted ones with the reason."""
    parts = []
    diffs = []
    for edit in changed.edits:
        before = (repo / edit.path).read_bytes().decode("utf-8").splitlines()
        after = (edit.new_text or "").splitlines()
        if edit.new_text is not None:
            lines = list(difflib.unified_diff(before, after, n=3, lineterm=""))[2:]
            text = "\n".join(lines).replace("```", "'''")
            text = text if len(text) <= 6000 else f"{text[:6000]}\n…"
            diffs.append(f"`{edit.path}`\n```diff\n{text}\n```")
    if diffs:
        title = t("Değişen testler", "Changed tests")
        parts.append(f"### {title}\n{safe(changed.reasoning)}\n\n" + "\n\n".join(diffs))
    if changed.renamed:
        title = t("Adı değişen testler", "Renamed tests")
        listed = _list([f"`{old}` → `{new}`" for old, new in changed.renamed.items()])
        parts.append(f"### {title}\n{listed}")
    if changed.deleted:
        title = t("Silinen testler", "Deleted tests")
        listed = _list([f"`{name}`: {reason}" for name, reason in changed.deleted.items()])
        parts.append(f"### {title}\n{listed}")
    return "\n\n".join(parts)


def load_plan(comments: list[dict[str, Any]]) -> ApprovedPlan | None:
    """The newest plan written by the bot. A plan in anybody else's comment does not count."""
    for comment in reversed(comments):
        found = SAVED_PLAN.search(comment["body"] or "")
        if found and comment["user"]["login"] == BOT:
            unpack = zlib.decompressobj()
            data = json.loads(unpack.decompress(base64.b64decode(found[1]), 2_000_000))
            return ApprovedPlan(
                Investigation.model_validate(data["investigation"]),
                data["proven"],
                Plan.model_validate(data["plan"]),
            )
    return None


def asked_in(text: str | None) -> str:
    """The question after `/ask`, or an empty string."""
    found = re.match(r"\s*/ask\b\s*(.*)", text or "", re.S)
    return found[1].strip() if found else ""


def asked_in_issue(issue: dict[str, Any]) -> str:
    """An issue can be a question itself, if its title or its text starts with `/ask`."""
    title, body = issue.get("title") or "", (issue.get("body") or "").strip()
    if question := asked_in(title):
        details = asked_in(body) or ("" if body == "/ask" else body)
        return f"{question}\n\n{details}".strip()
    if title.strip() == "/ask":
        return asked_in(body) or ("" if body == "/ask" else body)
    return asked_in(body) or (title.strip() if body == "/ask" else "")


def _own_words(body: str) -> str:
    """What the model wrote in an earlier answer, or nothing if there was no answer."""
    text = MARK.sub("", body)
    if END_OF_ANSWER in text:
        text = text.split(END_OF_ANSWER)[0]
    elif "\n<sub>" in text or "<details>" in text:  # Written before the end was marked.
        text = re.split(r"<details>|\n\n<sub>", text)[0]
        for note in ONLY_READ:
            text = text.replace(note, "")
    else:
        return ""
    # Our links would teach the model to write links to an old commit.
    text, _ = tidy(text.replace("\u200b", ""), lambda path, start, end: path)
    return text.strip()


def open_index(repo: Path, file: Path | None = None) -> RepoIndex:
    """The index that an earlier run has stored, brought up to date, or a new one."""
    file = file or cache_folder() / "action.sqlite"
    try:
        index = RepoIndex(RepoReader(repo), database=file)
        index.update()
    except sqlite3.DatabaseError:  # The stored file is damaged. It can always be built again.
        file.unlink(missing_ok=True)
        index = RepoIndex(RepoReader(repo), database=file)
        index.update()
    return index


def build_index(
    event: dict[str, Any],
    repo: Path,
    *,
    client: ModelClient | None = None,
    file: Path | None = None,
    **waiting: Any,
) -> tuple[str, bool]:
    """After a push: prepare the index for later questions. Returns a line and "is it new?".

    Questions cannot store it themselves. GitHub lets only trusted events write to the cache.
    """
    try:
        settings = load_settings(repo)
    except ConfigError as error:
        return f"Stopped: {error}", False
    if event["repository"]["private"] and not settings.allow_private:
        return "Stopped: private repo, see allow_private in the settings", False
    if client is None:
        keys = load_keys()
        if not keys:
            return "Stopped: no API key", False
        client = ModelClient(keys)
    index = open_index(repo, file)
    before = index.fingerprint()
    index.compact()
    missing = index.embed_patiently(client, seconds=INDEX_SECONDS, say=print, **waiting)
    changed = index.fingerprint() != before or index.updated
    index.close()
    if missing:
        return f"Index: {missing} pieces are left for the next push. {index.semantic_note}", changed
    return "Index: complete", changed


class TestsFail(Exception):
    """Tests of the pull request fail before FixCrew changes anything."""

    __test__ = False  # The name must not make pytest look for tests in it.

    def __init__(self, names: list[str]) -> None:
        super().__init__(f"{len(names)} tests fail")
        self.names = names


def _word_to_the_person(t: Texts, decision: str, command: str = "/fix") -> tuple[str, str]:
    """The title and the next step, if a request ended without a change."""
    nothing = t("Hiçbir şey değiştirmedim.", "I did not change anything.")
    once_more = t(
        f"Cevabını isteğinle birlikte yaz: `{command} <isteğin>`",
        f"Write your answer together with your request: `{command} <your request>`",
    )
    smaller = t(
        f"Daha küçük bir istekle yeniden yazabilirsin: `{command} <isteğin>`",
        f"You can ask for a smaller change: `{command} <your request>`",
    )
    tests = t(
        "`/fix` mevcut testleri değiştirmez. İzin veriyorsan yalnızca `/fix-tests` yaz: aynı "
        "isteği yaparım ve engel olan testleri de uyarlarım.",
        "`/fix` does not change existing tests. If you allow it, write just `/fix-tests`: I will "
        "do the same request and adapt the tests that are in the way.",
    )
    if command == "/fix-tests":
        tests = t(
            "Bu testler çalışırken üretildiği için hangi satırların onlara ait olduğunu güvenle "
            "bulamıyorum. Bu testleri elle değiştirmen gerekir.",
            "These tests are made while they run, so I cannot safely tell which lines belong to "
            "them. They have to be changed by hand.",
        )
    title, how = {
        "tests_must_change": (
            t("Mevcut bir testin de değişmesi gerekiyor", "An existing test has to change too"),
            tests,
        ),
        "unclear": (t("İsteğini netleştirmem gerekiyor", "I need to ask you something"), once_more),
        "too_big": (t("Bu istek tek seferde yapılamaz", "This is too big for one step"), smaller),
        "already_done": (t("Kod bunu zaten yapıyor", "The code already does this"), ""),
        "not_allowed": (
            t("Buna izin verilmiyor", "This is not allowed"),
            t(
                "FixCrew `.github/` klasörünü, gizli dosyaları ve test ayarlarını değiştirmez. Bu "
                "değişikliği elle yapman gerekir.",
                "FixCrew does not change the folder `.github/`, secret files or test settings. "
                "This has to be changed by hand.",
            ),
        ),
    }[decision]
    return title, f"{nothing} {how}".strip()


class ActionRun:
    """Handle one GitHub event."""

    def __init__(
        self,
        event_name: str,
        event: dict[str, Any],
        repo: Path,
        github: GitHub,
        *,
        client: ModelClient | None = None,
        make_agents: Callable[..., Any] = ModelAgents,
        make_sandbox: Callable[..., Any] = DockerSandbox,
        index_file: Path | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.name = event_name
        self.event = event
        self.repo = repo
        self.github = github
        self._client = client
        self.make_agents = make_agents
        self.make_sandbox = make_sandbox
        self.index_file = index_file
        self.now = now
        # A pull request is also an issue: it has a number, a title, a body and comments.
        self.item: dict[str, Any] = event.get("issue") or {}
        self.issue_number: int = self.item.get("number", 0)

    def handle(self) -> str:
        """Return one line for the log."""
        user = self.event.get("sender", {}).get("login", "")
        if self.event.get("sender", {}).get("type") == "Bot":
            return "Ignored: started by a bot"
        action = self.event.get("action")
        if self.name == "issues" and action == "labeled":
            label = self.event["label"]["name"]
            if label in (FIX_LABEL, APPROVED_LABEL):
                return self._guard(user, lambda s: self._fix(user, label, s), label=label)
        if self.name == "issues" and action == "opened" and (question := asked_in_issue(self.item)):
            # Only when it is opened: an edit would use up another question of the day.
            return self._guard(
                user, lambda s: self._ask(user, question, ISSUE_ITSELF, s), asks=True
            )
        if self.name == "issue_comment" and action == "created":
            body = self.event["comment"]["body"] or ""
            if question := asked_in(body):
                asked = self.event["comment"]["id"]
                return self._guard(user, lambda s: self._ask(user, question, asked, s), asks=True)
            if asked_fix := fix_request(body):
                return self._guard(user, lambda s: self._change(user, *asked_fix, s))
            if re.match(r"\s*/review(?!\S)", body):
                return self._guard(user, lambda s: self._review(user, s))
        return "Nothing to do"

    def _guard(
        self,
        user: str,
        action: Callable[[Settings], str],
        *,
        label: str | None = None,
        asks: bool = False,
    ) -> str:
        """Check permission, privacy and keys before any model is called."""
        t = Texts(is_turkish(f"{self.item['title']} {self.item['body'] or ''}"))
        try:
            permission = self.github.permission(user)
        except (GitHubError, httpx.HTTPError):
            return "Stopped: the user's permission could not be checked"
        try:
            settings = load_settings(self.repo)
        except ConfigError as error:
            if permission == "write":
                self.github.comment(self.issue_number, f"**FixCrew**: {safe(str(error))}")
            return f"Stopped: {error}"
        needed = settings.ask_permission if asks else "write"
        if permission != "write" and permission != needed:
            return f"Stopped: {user} needs {needed} permission"
        try:
            close_unfinished(self.github, self.issue_number, BOT, now=self.now())
        except (GitHubError, httpx.HTTPError):
            pass  # Tidying up must not stop the work.
        try:
            if self.event["repository"]["private"] and not settings.allow_private:
                self.github.comment(
                    self.issue_number,
                    t(
                        "**FixCrew bu private repoda kapalı.** Açarsan ilgili kod parçaları NVIDIA "
                        "ve Google'a gönderilir; ücretsiz planlarda içerik kaydedilip ürün "
                        "geliştirmede kullanılabilir. Kabul ediyorsan varsayılan daldaki "
                        "`.fixcrew.yml` dosyasına `allow_private: true` yaz.",
                        "**FixCrew is off in this private repo.** If you turn it on, relevant code "
                        "is sent to NVIDIA and Google, and on free plans it may be stored and used "
                        "to improve their products. If you accept this, add `allow_private: true` "
                        "to `.fixcrew.yml` on the default branch.",
                    ),
                )
                return "Stopped: private repo"
            if self._client is None:
                keys = load_keys()
                if "nvidia" not in keys:
                    self.github.comment(
                        self.issue_number,
                        t(
                            "**FixCrew**: `NVIDIA_API_KEY` secret'ı tanımlı değil. Anahtarı "
                            "build.nvidia.com'dan alıp repo secret'ı olarak ekle.",
                            "**FixCrew**: the secret `NVIDIA_API_KEY` is missing. Get a key at "
                            "build.nvidia.com and add it as a repo secret.",
                        ),
                    )
                    return "Stopped: no NVIDIA key"
                self._client = ModelClient(
                    keys, chains=settings.models, health_file=cache_folder() / "models.json"
                )
            return action(settings)
        finally:
            if label:
                self.github.remove_label(self.issue_number, label)

    def _rank_today(self, comment: int, kind: str, user: str | None = None) -> int:
        """The how-manieth run of today this is. Works too when two start at the same time."""
        midnight = self.now().replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight.strftime("%Y-%m-%dT%H:%M:%SZ")
        rank = 0
        for item in self.github.pages("/issues/comments", since=start):
            mark = MARK.search(item["body"] or "")
            if (
                mark
                and mark[1] == kind
                and item["user"]["login"] == BOT
                and item["created_at"] >= start
                and item["id"] <= comment
                and user in (None, mark[2])
            ):
                rank += 1
        return rank

    def _open_index(self, repo: Path | None = None) -> RepoIndex:
        assert self._client is not None
        index = open_index(repo or self.repo, self.index_file)
        index.embed(self._client, at_most=MAX_NEW_PIECES)
        return index

    def _fix(self, user: str, label: str, settings: Settings) -> str:
        data = self.event["issue"]
        issue = Issue(number=data["number"], title=data["title"], body=data["body"] or "")
        t = Texts(is_turkish(f"{issue.title} {issue.body}"))
        if "pull_request" in data:
            return "Nothing to do: this is a pull request"
        try:
            url = open_fix_of(self.github, issue.number)
        except (GitHubError, httpx.HTTPError):
            url = ""  # A second pull request is better than no fix.
        if url:
            text = t(
                f"Bu issue için zaten açık bir düzeltme var: {url}\n\nBir şeyin değişmesini "
                "istiyorsan o PR'a `/fix <isteğin>` yaz. Baştan denemek istiyorsan önce o PR'ı "
                "kapat, sonra etiketi yeniden ekle.",
                f"There is already an open fix for this issue: {url}\n\nTo change something, "
                "write `/fix <your request>` in that pull request. To start over, close it first "
                "and then add the label again.",
            )
            self.github.comment(issue.number, f"**FixCrew**: {text}")
            return "Stopped: there is an open pull request"
        approved = None
        if label == APPROVED_LABEL:
            approved = load_plan(self.github.pages(f"/issues/{issue.number}/comments"))
            if approved is None:
                text = t("Onaylanacak bir plan bulamadım.", "There is no plan to approve.")
                self.github.comment(issue.number, f"**FixCrew**: {text}")
                return "Stopped: no plan"

        def work(live: LiveComment) -> tuple[str, str]:
            state, fallbacks = self._run_crew(issue, self.repo, settings, live, approved=approved)
            line = f"{state['outcome']}: {state['reason']}"
            return mark + self._finish_fix(t, issue, state, fallbacks), line

        mark = f"<!-- fixcrew:fix user={user} -->\n"
        return self._with_live_comment(t, user, label, settings, work)

    def _run_crew(
        self, issue: Issue, repo: Path, settings: Settings, live: LiveComment, **options: Any
    ) -> tuple[CrewState, list[str]]:
        runner = choose_runner(repo, settings)
        with self.make_sandbox(repo, runner=runner) as sandbox:
            with ThreadPoolExecutor(1) as pool:
                tests = pool.submit(sandbox.failing_tests) if issue.request else None
                index = self._open_index(repo)  # Meanwhile, Docker installs and runs the tests.
                if tests and (failing := tests.result()):
                    if not issue.may_change_tests:
                        raise TestsFail(failing)
                    details = sandbox.failing_details()
                    known = {"failing_tests": failing, "failing_details": details}
                    issue = issue.model_copy(update=known)
            agents = self.make_agents(
                index, self._client, settings, runner=runner,
                on_use=live.on_use,
            )  # fmt: skip
            state = run_crew(
                issue, repo, agents, sandbox, settings,
                on_start=live.on_start, on_step=live.on_step, on_stage=live.on_stage, **options,
            )  # fmt: skip
        return state, agents.fallbacks()

    def _with_live_comment(
        self,
        t: Texts,
        user: str,
        again: str,
        settings: Settings,
        work: Callable[[LiveComment], tuple[str, str]],
    ) -> str:
        """Run the crew behind one comment. `work` returns its final text and a line to log."""
        working = working_mark(t, again)

        def edit(text: str) -> None:
            self.github.edit_comment(status, text)

        def refresh(text: str) -> None:
            edit(text if live.over else f"{text}\n{working}")

        live = LiveComment(t, user, refresh, ignore=(GitHubError, httpx.HTTPError))
        status = self.github.comment(self.issue_number, f"{live.text()}\n{working}")
        if self._rank_today(status, "fix") > settings.max_fixes_per_day:
            text = t("Bugünkü düzeltme sınırı doldu.", "The limit of fixes for today is reached.")
            self.github.edit_comment(status, f"**FixCrew**: {text}")
            return "Stopped: daily limit"
        questions = self._rank_today(status, "question") if again in ("/fix", "/fix-tests") else 0
        if questions >= settings.max_fix_questions_per_day:
            text = t(
                "Bugün `/fix` için sorulabilecek soruların sınırı doldu. Yarın yeniden dene.",
                "The limit of questions about `/fix` is reached for today. Try again tomorrow.",
            )
            self.github.edit_comment(status, f"**FixCrew**: {text}")
            return "Stopped: daily limit"

        mark = f"<!-- fixcrew:fix user={user} -->\n"
        with live:
            try:
                body, line = work(live)
            except (ServiceError, GitHubError, GitError, httpx.HTTPError) as error:
                title = t("FixCrew durdu", "FixCrew stopped")
                live.finish(f"{mark}### {title}\n{safe(str(error))}")
                return f"Stopped: {type(error).__name__}"
            except Exception as error:
                text = t("FixCrew beklenmedik bir hatayla durdu", "FixCrew stopped unexpectedly")
                live.finish(f"{mark}### {text}\n{type(error).__name__}")
                raise
            live.finish(body)
        return line

    def _change(self, user: str, request: str, tests_too: bool, settings: Settings) -> str:
        """`/fix <request>`: add a tested change to the branch of this pull request.

        `tests_too` means `/fix-tests`: tests that are in the way may change as well. Without a
        request it goes on with the last one that such a test has stopped.
        """
        command, unread = ("/fix-tests" if tests_too else "/fix"), ""
        understood = closes = ""  # Shown above the result, and a hidden mark for an answer.
        subject = ""
        if tests_too and not request and "pull_request" in self.item:
            try:
                comments = self.github.pages(f"/issues/{self.issue_number}/comments")
                request, subject = load_request(comments)
            except (GitHubError, httpx.HTTPError) as error:
                unread = safe(str(error))
            understood = subject or " ".join(request.split())[:500]
        t = Texts(is_turkish(f"{request} {self.item['title']} {self.item['body'] or ''}"))
        default = self.event["repository"]["default_branch"]
        pull = None
        if "pull_request" not in self.item:
            problem = t(
                "`/fix` yalnızca bir PR'ın altında çalışır. Bu issue'yu düzeltmem için `ai-fix` "
                "etiketini ekle.",
                "`/fix` only works in a pull request. To let me fix this issue, add the label "
                "`ai-fix`.",
            )
        elif unread:
            problem = t("Yorumlar okunamadı: ", "The comments could not be read: ") + unread
        elif tests_too and not request:
            problem = t(
                "Bu PR'da bir testin durdurduğu bir istek bulamadım. İsteğini aynı yoruma yaz, "
                "örneğin: `/fix-tests kargo ücreti 6,00 olsun`",
                "I found no request in this pull request that a test has stopped. Write it in the "
                "same comment, for example: `/fix-tests make shipping cost 6.00`",
            )
        elif not request:
            problem = t(
                "Ne değişsin? İsteğini aynı yoruma yaz, örneğin: `/fix sınır 150 olsun`",
                "What should change? Write it in the same comment, for example: "
                "`/fix make the limit 150`",
            )
        else:
            try:
                pull = load_pull(self.github, self.issue_number)
            except (GitHubError, httpx.HTTPError) as error:
                problem = t("Bu PR okunamadı: ", "This pull request could not be read: ")
                problem += safe(str(error))
            else:
                problem = why_not(t, pull, default)
        if pull and not problem and not understood and looks_like_answer(request):
            try:
                comments = self.github.pages(f"/issues/{self.issue_number}/comments")
            except (GitHubError, httpx.HTTPError) as error:
                problem = t("Yorumlar okunamadı: ", "The comments could not be read: ")
                problem += safe(str(error))
            else:
                ours = [item for item in comments if item["user"]["login"] == BOT]
                answer = read_answer(request, ours, pull.head, t)
                if isinstance(answer, Answer):
                    request, understood = answer.request, answer.understood
                    subject = answer.subject
                    closes = close_question(answer.question)
                    t = Texts(is_turkish(request))
                elif answer:
                    problem = safe(answer)
        if problem or pull is None:
            self.github.comment(self.issue_number, f"**FixCrew**: {problem}")
            return "Stopped: /fix is not possible here"
        asked = self.event["comment"]["id"]

        def work(live: LiveComment) -> tuple[str, str]:
            issue = as_issue(
                self.github, pull, request, asked, may_change_tests=tests_too, subject=subject
            )
            with code_of(self.repo, self.github.repo, pull.head, self.github.token) as repo:
                try:
                    state, fallbacks = self._run_crew(issue, repo, settings, live)
                except TestsFail as error:
                    return self._tests_fail(t, user, issue, error.names), "Stopped: failing tests"
                body = self._finish_change(t, repo, pull, request, state, fallbacks, closes)
            kind = "question" if state["outcome"] == "question" else "fix"
            line = f"{state['outcome']}: {state['reason']}"
            if understood:
                title = t("İstek", "Request")
                body = f"**{title}:** {safe(understood)}\n\n{body}"
            return f"<!-- fixcrew:{kind} user={user} -->\n{body}", line

        return self._with_live_comment(t, user, command, settings, work)

    @staticmethod
    def _tests_fail(t: Texts, user: str, issue: Issue, names: list[str]) -> str:
        title = t("Değişiklik yapılmadı", "Nothing was changed")
        text = t(
            "Bu PR'da şu testler zaten geçmiyor. Bu durumda yeni değişikliğin bir şeyi bozup "
            "bozmadığı güvenle anlaşılamaz. Bunları düzeltip `/fix` isteğini tekrar yazabilirsin. "
            "Ya da yalnızca `/fix-tests` yaz: isteğinle ilgili olanları ben düzeltirim, "
            "diğerlerini listelerim.",
            "These tests of the pull request fail already, so nobody could tell whether a new "
            "change breaks something. Fix them and write your `/fix` once more. Or write just "
            "`/fix-tests`: I will repair those that your request is about and list the others.",
        )
        listed = _list([f"`{name}`" for name in names[:20]])
        mark = (
            f"<!-- fixcrew:question user={user} -->\n{save_request(issue.request, issue.subject)}"
        )
        return f"{mark}\n### {title}\n{text}\n\n{listed}"

    def _finish_change(
        self,
        t: Texts,
        repo: Path,
        pull: Pull,
        request: str,
        state: CrewState,
        fallbacks: list[str],
        closes: str,
    ) -> str:
        """`closes` marks the question that this request has answered. It stays open if nothing
        came out, so that the same answer can be sent once more."""

        def link(text: str) -> str:
            return with_links(text, self.github.repo, pull.head)

        found = state.get("investigation")
        if state["outcome"] == "question":
            assert found is not None
            command = "/fix-tests" if state["issue"].may_change_tests else "/fix"
            title, how = _word_to_the_person(t, found.decision, command)
            places = " ".join(
                link(f"[{ref.path}:{ref.start_line}-{ref.end_line}]") for ref in found.places
            )
            stopped = found.decision == "tests_must_change" and command == "/fix"
            saved = save_request(request, state["issue"].subject) if stopped else ""
            text = found.notes
            if found.choices:
                saved = save_question(found.question, found.choices, request, pull.head)
                numbered = [f"{number}. {item}" for number, item in enumerate(found.choices, 1)]
                text = f"**{found.question}**\n\n" + "\n".join(numbered)
                how = t(
                    "Hiçbir şey değiştirmedim. Cevap için seçeneğin numarasını yaz: "
                    f"`{command} 1`. Ek yapabilirsin: `{command} 1 ama ...`. Hiçbiri uymuyorsa "
                    f"isteğini yaz: `{command} <isteğin>`.",
                    "I did not change anything. Answer with the number of a choice: "
                    f"`{command} 1`. You can add something: `{command} 1 but ...`. If none fits, "
                    f"write your request: `{command} <your request>`.",
                )
            parts = [closes, saved, f"### {title}\n{link(safe(text))}", places, how]
            return "\n\n".join(part for part in parts if part)
        text = explain(t, state, fallbacks, link, request=True)
        if state["outcome"] != "pull_request":
            title = t("Değişiklik yapılmadı", "Nothing was changed")
            hint = ""
            allowed = state["issue"].may_change_tests
            if (tests := state.get("tests")) and tests.broken and not allowed:
                hint = t(
                    "Aşağıdaki testler değişiklikten sonra geçmedi. Bu testler eski davranışı "
                    "bekliyor olabilir. `/fix` mevcut testleri değiştirmez. İzin veriyorsan "
                    "`/fix-tests` yaz.",
                    "The tests below did not pass after the change. They may expect the old "
                    "behaviour. `/fix` does not change existing tests. To allow it, write "
                    "`/fix-tests`.",
                )
                hint += "\n\n" + _list([f"`{name}`" for name in tests.broken[:20]]) + "\n\n"
                hint += f"{save_request(request, state['issue'].subject)}\n"
            return f"### {title}\n{safe(state['reason'])}\n\n{hint}{text}"
        assert found is not None
        proof = found.proof_test
        changed = state.get("changed_tests")
        edits = [*state["patch"].edits, *([proof] if proof else [])]
        subject = found.diagnosis.title if found.diagnosis else request
        message = f"[fixcrew] {' '.join(subject.split())[:80]}"
        steps = [(edits, message)] if edits else []
        if changed:
            steps.append((changed.edits, f"{message} (tests)"))
        try:
            commits = self.github.add_commits(repo, pull, steps)
        except Moved:
            title = t("Değişiklik eklenmedi", "The change was not added")
            why = t(
                "Ben çalışırken bu PR'a yeni bir commit eklendi ya da PR kapatıldı. Kimsenin işi "
                "kaybolmasın diye hiçbir şey yazmadım. İsteğin hâlâ geçerliyse tekrar yaz.",
                "While I worked, this pull request got a new commit or was closed. I wrote "
                "nothing, so that no work is lost. If you still want the change, write your "
                "request once more.",
            )
            return f"### {title}\n{why}"
        title = t("Değişiklik eklendi", "The change was added")
        names = [t("Yalnızca bu değişikliği gör", "See only this change")]
        if len(commits) == 2:
            names = [t("Kod değişikliği", "The code"), t("Test değişikliği", "The tests")]
        page = f"https://github.com/{self.github.repo}/pull/{pull.number}/commits"
        links = " · ".join(
            f"[{name}]({page}/{commit})" for name, commit in zip(names, commits, strict=True)
        )
        tests_text = f"{changed_tests_text(t, repo, changed)}\n\n" if changed else ""
        done = {locate(name) for name in (*found.must_pass, *found.outdated)}
        others = [name for name in state["issue"].failing_tests if locate(name) not in done]
        if others:
            note = t(
                "Bu testler zaten geçmiyordu. İsteğinle ilgili olmadıkları için dokunmadım",
                "These tests failed before. Your request is not about them, so I left them alone",
            )
            listed = _list([f"`{name}`" for name in others[:20]])
            tests_text += f"**{note}:**\n{listed}\n\n"
        done_mark = f"{save_request('')}\n" if state["issue"].may_change_tests else ""
        done_mark += f"{closes}\n" if closes else ""
        notes = self._notes(t, repo, pull)
        amounts = amounts_text(t, state)
        amounts += "\n\n" if amounts else ""
        return f"{done_mark}### {title}\n{links}\n\n{notes}{amounts}{tests_text}{text}"

    def _notes(self, t: Texts, repo: Path, pull: Pull) -> str:
        """What a person should know before merging."""
        notes = []
        try:
            approved = approved_by(self.github, pull.number)
        except (GitHubError, httpx.HTTPError):
            approved = []  # The commit is already there. This is only an extra.
        if approved:
            names = ", ".join(f"`{name}`" for name in approved)
            notes.append(
                t(
                    f"Bu PR onaylandıktan sonra değişti (onaylayan: {names}). Yeni kısma yeniden "
                    "bakılması iyi olur.",
                    f"This pull request changed after it was approved by {names}. The new part "
                    "should be looked at again.",
                )
            )
        folder = repo / ".github" / "workflows"
        others = [
            file.name
            for file in (folder.iterdir() if folder.is_dir() else ())
            if file.suffix in (".yml", ".yaml") and file.name != "fixcrew.yml"
        ]
        if others:
            notes.append(
                t(
                    "GitHub, FixCrew'un commit'i için diğer workflow'ları başlatmaz. Çalışmaları "
                    "gerekiyorsa PR'ı kapatıp yeniden aç.",
                    "GitHub does not start your other workflows for a commit by FixCrew. If you "
                    "need them, close the pull request and open it again.",
                )
            )
        return "".join(f"> {note}\n\n" for note in notes)

    def _finish_fix(self, t: Texts, issue: Issue, state: CrewState, fallbacks: list[str]) -> str:
        commit = _git(self.repo, "rev-parse", "HEAD")
        text = explain(t, state, fallbacks, lambda s: with_links(s, self.github.repo, commit))
        outcome = state["outcome"]
        if outcome == "awaiting_plan_approval":
            how = t(
                f"Uygunsa yazma yetkili biri `{APPROVED_LABEL}` etiketini koysun.",
                f"If you agree, someone with write access adds the label `{APPROVED_LABEL}`.",
            )
            title = t("Plan onay bekliyor", "The plan needs approval")
            return f"{save_plan(state)}\n### {title}\n{how}\n\n{text}"
        if outcome == "report":
            title = t("Düzeltme yapılmadı", "No fix was made")
            return f"### {title}\n{safe(state['reason'])}\n\n{text}"
        draft = outcome == "draft_pull_request"
        warning = t(
            "> [!WARNING]\n> Bu hata bir testle kanıtlanamadı. Özellikle dikkatli incele.\n\n",
            "> [!WARNING]\n> This bug was not proven with a test. Review it with extra care.\n\n",
        )
        note = t(
            "FixCrew bu PR'ı birleştirmez; karar senin.",
            "FixCrew never merges this. The decision is yours.",
        )
        proof = state["investigation"].proof_test
        url = self.github.open_pull_request(
            self.repo,
            issue,
            [*state["patch"].edits, *([proof] if proof else [])],
            f"Fixes #{issue.number}\n\n{warning if draft else ''}{text}\n\n{note}",
            draft=draft,
            base=self.event["repository"]["default_branch"],
        )
        title = t("Düzeltme hazır", "The fix is ready")
        return f"### {title}\n{url}\n\n{text}"

    def _ask(self, user: str, question: str, asked: int, settings: Settings) -> str:
        """`asked` is the id of the comment with the question, or ISSUE_ITSELF."""
        t = Texts(is_turkish(question))
        mark = f"<!-- fixcrew:ask user={user} question={asked} -->\n"
        working = t("🔄 Rehber koda bakıyor…", "🔄 The Guide is reading the code…")
        working += f"\n{working_mark(t, '/ask')}"
        answer_id = self.github.comment(self.issue_number, mark + working)
        limits = (
            (None, settings.max_questions_per_day),
            (user, settings.max_questions_per_user_per_day),
        )
        for who, limit in limits:
            if self._rank_today(answer_id, "ask", who) > limit:
                text = t(
                    "Bugünkü soru sınırı doldu.", "The limit of questions for today is reached."
                )
                self.github.edit_comment(answer_id, text)
                return "Stopped: daily limit"
        started = time.monotonic()

        def log(kind: str, detail: str = "") -> None:
            # Without the detail: it can contain words from the question or the code.
            print(f"  {time.monotonic() - started:4.0f} s  {kind}", flush=True)

        try:
            index = self._open_index()
            log(f"index ready, search by meaning: {index.semantic_note[:200]}")
            chat = RepoChat(index, self._client, [self._issue_search(asked)])
            answer = chat.ask(question, self._earlier_turns(asked), log)
        except (ServiceError, GitHubError, httpx.HTTPError) as error:
            failed = t("Şu an cevap veremiyorum", "I cannot answer right now")
            self.github.edit_comment(answer_id, f"{mark}**{failed}**: {safe(str(error))}")
            return f"Stopped: {type(error).__name__}"
        except Exception:
            failed = t("Beklenmedik bir hata oldu.", "Something unexpected went wrong.")
            self.github.edit_comment(answer_id, mark + failed)
            raise
        commit = _git(self.repo, "rev-parse", "HEAD")

        def link(text: str) -> str:
            return with_links(text, self.github.repo, commit)

        text = answer.text
        for note in ONLY_READ:  # Models copy it from an earlier answer.
            text = text.replace(note, "")
        parts = [f"{link(safe(text.strip()))}\n{END_OF_ANSWER}"]
        if answer.followed_code:
            parts.append(t(*ONLY_READ))
        if answer.missing:
            parts.append(f"**{t('Eksik kalan', 'Still open')}**: {safe(answer.missing)}")
        if answer.verdict == "no" and answer.searched:
            title = t("Nerelere bakıldı?", "Where was it searched?")
            searched = [f"`{item.replace('`', '')}`" for item in answer.searched]
            parts.append(f"**{title}**\n{_list(searched)}")
        places = [f"[{s.path}:{s.start_line}-{s.end_line}]" for s in answer.sources]
        if places:
            title = f"{t('Kanıtlar', 'Evidence')} ({len(places)})"
            listed = "\n".join(f"- {link(place)}" for place in places)
            parts.append(f"<details><summary>{title}</summary>\n\n{listed}\n</details>")
        seconds = time.monotonic() - started
        models = ", ".join(name.rsplit("/", 1)[-1] for name in answer.models)
        parts.append(
            f"<sub>{t('Süre', 'Time')}: {seconds:.0f} s · Token: {answer.tokens} · "
            f"Model: {models or t('kullanılmadı', 'none')}</sub>"
        )
        self.github.edit_comment(answer_id, mark + "\n\n".join(parts))
        return f"Answered ({answer.way})"

    def _review(self, user: str, settings: Settings) -> str:
        """Comment on a pull request. Its code is only read, never run, and never approved."""
        t = Texts(is_turkish(f"{self.item['title']} {self.item['body'] or ''}"))
        if "pull_request" not in self.item:
            text = t(
                "`/review` yalnızca bir pull request'in altında çalışır.",
                "`/review` only works in a pull request.",
            )
            self.github.comment(self.issue_number, f"**FixCrew**: {text}")
            return "Nothing to do: this is not a pull request"
        mark = f"<!-- fixcrew:review user={user} -->\n"
        working = t("🔄 Eleştirmen PR'ı inceliyor…", "🔄 The Critic is reading this PR…")
        working += f"\n{working_mark(t, '/review')}"
        status = self.github.comment(self.issue_number, mark + working)
        if self._rank_today(status, "review") > settings.max_fixes_per_day:
            text = t("Bugünkü inceleme sınırı doldu.", "The limit of reviews for today is reached.")
            self.github.edit_comment(status, text)
            return "Stopped: daily limit"
        path = f"/pulls/{self.issue_number}"
        try:
            head = self.github.call("GET", path)["head"]["sha"]
            files = self.github.pages(f"{path}/files", limit=300)
            assert self._client is not None
            findings, summary = review_changes(
                self._open_index(), self._client, self.item["title"], self.item["body"] or "", files
            )
            if findings:
                comments = [finding.as_comment(t, safe) for finding in findings]
                data = {"commit_id": head, "event": "COMMENT", "comments": comments}
                self.github.call("POST", f"{path}/reviews", json=data)
        except (ServiceError, GitHubError, httpx.HTTPError) as error:
            failed = t("İnceleme tamamlanamadı", "The review could not be finished")
            self.github.edit_comment(status, f"{mark}**{failed}**: {safe(str(error))}")
            return f"Stopped: {type(error).__name__}"
        except Exception:
            failed = t("Beklenmedik bir hata oldu.", "Something unexpected went wrong.")
            self.github.edit_comment(status, mark + failed)
            raise
        count = t(f"{len(findings)} bulgu", f"{len(findings)} finding{'s' * (len(findings) != 1)}")
        note = t(
            "Kod çalıştırılmadı, yalnızca okundu. Önerileri uygulamak sana kalmış.",
            "The code was read, not run. Applying a suggestion is up to you.",
        )
        body = f"### {t('PR incelemesi', 'PR review')}: {count}\n{safe(summary)}\n\n{note}"
        self.github.edit_comment(status, mark + body)
        return f"Reviewed: {len(findings)} findings"

    def _earlier_turns(self, asked: int) -> list[tuple[str, str]]:
        """Questions and answers of this issue only."""
        comments = self.github.pages(f"/issues/{self.issue_number}/comments")
        texts = {comment["id"]: asked_in(comment["body"]) for comment in comments}
        texts[ISSUE_ITSELF] = asked_in_issue(self.item)
        turns = []
        for comment in comments:
            mark = MARK.search(comment["body"] or "")
            if not mark or mark[1] != "ask" or comment["user"]["login"] != BOT:
                continue
            question = int(mark[3] or 0)
            if question != asked and (text := texts.get(question)):
                if answer := _own_words(comment["body"]):
                    turns.append((text, answer))
        return turns

    def _issue_search(self, asked: int) -> Tool:
        """Issues and pull requests are a source too. They are loaded only when needed."""
        loaded: list[dict[str, Any]] = []

        def search(words: str) -> str:
            if not loaded:
                try:
                    loaded.extend(self.github.pages("/issues", limit=300, state="all"))
                except (GitHubError, httpx.HTTPError):
                    return "Issues cannot be read right now"
            terms = [word.strip().lower() for word in words.split("|") if word.strip()]
            rows = []
            for item in loaded:
                if asked == ISSUE_ITSELF and item["number"] == self.issue_number:
                    continue  # A question is not a source for its own answer.
                text = f"{item['title']}\n{item['body'] or ''}"
                if any(term in text.lower() for term in terms):
                    kind = "PR" if "pull_request" in item else "Issue"
                    rows.append(f"{kind} #{item['number']} ({item['state']}): {text[:600]}")
            return "\n\n".join(rows[:12]) or "No results"

        return Tool(
            "search_issues",
            "Find issues and pull requests that contain a word. Separate alternatives with |. "
            "Say 'issue 12' in the answer; this is not evidence about the code",
            {"words": {"type": "string"}},
            search,
        )


def run_action(*, finish: bool = False) -> int:
    """Entry point of the GitHub Action. With `finish`, only look after a run that was stopped."""
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8"))
        github = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
        repo = Path(os.environ.get("GITHUB_WORKSPACE", "."))
        name = os.environ["GITHUB_EVENT_NAME"]
    except KeyError as error:
        print(f"Error: {error} is not set. This command is for GitHub Actions.")
        return 1
    if finish:
        return _finish(event, github)
    started = time.monotonic()
    if name in ("push", "workflow_dispatch"):
        result, changed = build_index(event, repo)
        if output := os.environ.get("GITHUB_OUTPUT"):
            with open(output, "a", encoding="utf-8") as file:
                file.write(f"index-changed={str(changed).lower()}\n")
        print(f"{result} ({time.monotonic() - started:.0f} s)")
        return 0
    result = ActionRun(name, event, repo, github).handle()
    print(f"{result} ({time.monotonic() - started:.0f} s)")
    return 0


def _finish(event: dict[str, Any], github: GitHub) -> int:
    """Never fails, so that a good run does not look broken."""
    issue = (event.get("issue") or {}).get("number")
    run = os.environ.get("GITHUB_RUN_ID", "")
    if not issue or not run:
        return 0
    try:
        closed = close_unfinished(github, issue, BOT, run=run)
        if closed:
            print("The run was stopped. Its comment now says so.")
            label = (event.get("label") or {}).get("name")
            if label in (FIX_LABEL, APPROVED_LABEL):
                github.remove_label(issue, label)  # Otherwise nobody can add it once more.
    except (GitHubError, httpx.HTTPError) as error:
        print(f"The comment could not be checked: {error}")
    return 0
