"""What `/fix` needs to know about a pull request, and its code in a folder of its own."""

import base64
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from fixcrew.language import Texts
from fixcrew.models import Issue
from fixcrew.rules import SECRET_FILES, matches

FIX = re.compile(r"\s*/fix(-tests)?(?!\S)\s*(.*)", re.S)
HIDDEN = re.compile(r"<!--.*?-->", re.S)
MAX_DIFF = 30_000
MAX_TALK = 12_000


class GitError(Exception):
    """Git could not fetch or show the code."""


class Api(Protocol):
    repo: str

    def call(self, method: str, path: str, **options: Any) -> Any: ...
    def pages(self, path: str, limit: int = 1000, **parameters: Any) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class Pull:
    number: int
    title: str
    body: str
    branch: str
    base: str
    head: str  # The commit that this run starts from.
    is_open: bool
    merged: bool
    from_here: bool  # The branch is in this repo and not in a fork.
    mergeable: bool | None  # None: GitHub does not know it yet.


def fix_request(text: str | None) -> tuple[str, bool] | None:
    """The words after `/fix` and whether it was `/fix-tests`. None if it is another comment."""
    found = FIX.match(text or "")
    return (found[2].strip(), bool(found[1])) if found else None


def load_pull(
    github: Api, number: int, *, wait: Callable[[float], None] = time.sleep, tries: int = 4
) -> Pull:
    data = github.call("GET", f"/pulls/{number}")
    while data["state"] == "open" and data.get("mergeable") is None and tries > 1:
        tries -= 1
        wait(3)  # GitHub works out in the background whether there are conflicts.
        data = github.call("GET", f"/pulls/{number}")
    home = (data["head"].get("repo") or {}).get("full_name", "")  # None: the fork was deleted.
    return Pull(
        number=number,
        title=data["title"],
        body=data["body"] or "",
        branch=data["head"]["ref"],
        base=data["base"]["ref"],
        head=data["head"]["sha"],
        is_open=data["state"] == "open",
        merged=bool(data.get("merged")),
        from_here=home.lower() == github.repo.lower(),
        mergeable=data.get("mergeable"),
    )


def why_not(t: Texts, pull: Pull, default_branch: str, *, undo: bool = False) -> str:
    """Why this pull request cannot be changed and what to do, or an empty string."""
    command = "/undo" if undo else "/fix"
    if pull.merged and undo:
        return t(
            "Bu PR zaten birleştirilmiş. Tamamını geri almak için PR'ın altındaki **Revert** "
            "düğmesini kullanabilirsin.",
            "This pull request is already merged. To take all of it back, you can use the button "
            "**Revert** in the pull request.",
        )
    if pull.merged:
        return t(
            "Bu PR zaten birleştirilmiş. Yeni bir değişiklik için bir issue aç ve `ai-fix` "
            "etiketini ekle.",
            "This pull request is already merged. For another change, open an issue and add the "
            "label `ai-fix`.",
        )
    if not pull.is_open:
        return t(
            f"Bu PR kapalı. Önce yeniden aç, sonra `{command}` yorumunu tekrar yaz.",
            f"This pull request is closed. Open it again, then write your `{command}` once more.",
        )
    if not pull.from_here:
        return t(
            "Bu PR bir fork'tan geliyor. FixCrew'un izni yalnızca bu repodaki branch'lere yazmaya "
            "yeter. Değişikliği PR'ın sahibi yapabilir.",
            "This pull request comes from a fork. FixCrew may only write to branches of this "
            "repo. The author of the pull request can make the change.",
        )
    if pull.branch == default_branch:
        return t(
            f"Bu PR'ın branch'i `{default_branch}`, yani repodaki ana branch. FixCrew oraya "
            "doğrudan yazmaz. Değişikliği ayrı bir branch'ten açılan bir PR'da iste.",
            f"The branch of this pull request is `{default_branch}`, the main branch of the repo. "
            "FixCrew never writes there. Ask in a pull request from another branch.",
        )
    if pull.mergeable is False and not undo:  # Taking a change back may even end the conflict.
        return t(
            f"Bu PR `{pull.base}` ile çakışıyor: ikisi de aynı satırları değiştirmiş. Önce PR'ın "
            "altındaki **Resolve conflicts** düğmesiyle çakışmayı çöz, sonra `/fix` isteğini "
            "tekrar yaz.",
            f"This pull request conflicts with `{pull.base}`: both changed the same lines. First "
            "resolve it with the button **Resolve conflicts** in the pull request, then write "
            "your `/fix` once more.",
        )
    return ""


def as_issue(
    github: Api,
    pull: Pull,
    request: str,
    comment: int,
    *,
    may_change_tests: bool = False,
    subject: str = "",
) -> Issue:
    """The request together with the changes and the talk in the pull request."""
    return Issue(
        number=pull.number,
        title=pull.title,
        body=HIDDEN.sub("", pull.body)[:4000],
        request=request,
        subject=subject,
        changes=_diff(github, pull),
        comments=_talk(github, pull, comment),
        may_change_tests=may_change_tests,
    )


def _diff(github: Api, pull: Pull) -> str:
    parts, size, left_out = [], 0, []
    for file in github.pages(f"/pulls/{pull.number}/files", limit=300):
        name, patch = file["filename"], file.get("patch")
        if not patch or matches(name, SECRET_FILES) or size + len(patch) > MAX_DIFF:
            left_out.append(name)
            continue
        size += len(patch)
        parts.append(f"### {name} ({file['status']})\n{patch}")
    if left_out:
        parts.append(f"Not shown: {', '.join(left_out[:20])}")
    return "\n".join(parts) or "none"


def _talk(github: Api, pull: Pull, comment: int) -> str:
    """The newest comments, also those on single lines. The request itself is left out."""
    found = [
        (item["created_at"], item["user"]["login"], "", item["body"] or "")
        for item in github.pages(f"/issues/{pull.number}/comments")
        if item["id"] != comment and "fixcrew:working" not in (item["body"] or "")
    ]
    for item in github.pages(f"/pulls/{pull.number}/comments"):
        line = item.get("line") or item.get("original_line")
        place = f" on {item['path']}:{line}" if line else f" on {item['path']}"
        found.append((item["created_at"], item["user"]["login"], place, item["body"] or ""))
    parts: list[str] = []
    size = 0
    for _, user, place, body in sorted(found, reverse=True):
        text = f"{user}{place}:\n{HIDDEN.sub('', body).strip()[:1500]}"
        size += len(text)
        if size > MAX_TALK:
            break
        parts.append(text)
    return "\n\n".join(reversed(parts)) or "none"


def _git(repo: Path, *arguments: str, token: str = "") -> None:
    # The token travels in the environment: arguments can be seen by every program.
    login = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    settings = {
        "core.hooksPath": os.devnull,
        **({"http.extraHeader": f"Authorization: Basic {login}"} if token else {}),
    }
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    environment["GIT_CONFIG_COUNT"] = str(len(settings))
    for number, (key, value) in enumerate(settings.items()):
        environment |= {f"GIT_CONFIG_KEY_{number}": key, f"GIT_CONFIG_VALUE_{number}": value}
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *arguments],
            capture_output=True, text=True, timeout=300, env=environment,
        )  # fmt: skip
    except subprocess.TimeoutExpired as error:
        raise GitError(f"git {arguments[0]} took too long") from error
    if done.returncode:
        raise GitError(f"git {arguments[0]} failed: {done.stderr.strip()[-300:]}")


def fetch(repo: Path, name: str, commits: Iterable[str], token: str) -> None:
    """Get those commits that are not here yet, each without its history."""
    missing = []
    for commit in dict.fromkeys(commits):
        try:
            _git(repo, "cat-file", "-e", f"{commit}^{{commit}}")
        except GitError:
            missing.append(commit)
    if missing:
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        _git(repo, "fetch", "--quiet", "--depth=1", f"{server}/{name}", *missing, token=token)


@contextmanager
def code_of(repo: Path, name: str, commit: str, token: str) -> Iterator[Path]:
    """The files of one commit. `repo` itself, with the settings that count, stays as it is."""
    fetch(repo, name, [commit], token)
    with tempfile.TemporaryDirectory(prefix="fixcrew-") as folder:
        place = Path(folder) / "repo"
        _git(repo, "worktree", "add", "--quiet", "--detach", str(place), commit)
        try:
            yield place
        finally:
            _git(repo, "worktree", "remove", "--force", str(place))


def approved_by(github: Api, number: int) -> list[str]:
    """People whose approval is older than the new commit and still counts."""
    last: dict[str, str] = {}
    for review in github.pages(f"/pulls/{number}/reviews"):
        if review["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED") and review["user"]:
            last[review["user"]["login"]] = review["state"]
    return [user for user, state in last.items() if state == "APPROVED"]


def open_fix_of(github: Api, issue: int) -> str:
    """The address of an open pull request in which FixCrew already fixes this issue."""
    for pull in github.pages("/pulls", state="open"):
        home = (pull["head"].get("repo") or {}).get("full_name", "")
        ours = pull["head"]["ref"].startswith(f"fixcrew/issue-{issue}-")
        if ours and home.lower() == github.repo.lower():
            return pull["html_url"]
    return ""


def branch_path(branch: str) -> str:
    return f"/git/refs/heads/{quote(branch, safe='/')}"
