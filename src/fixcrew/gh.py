"""Talk to GitHub through the `gh` program, so FixCrew never sees or stores the user's login."""

import json
import re
import subprocess
from pathlib import Path
from typing import Any


class GhError(Exception):
    """`status` is the HTTP status, or 0 if GitHub was not reached."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class NotReady(GhError):
    """`gh` is not installed, or nobody is logged in."""


class Gh:
    def __init__(self, repo: str) -> None:
        self.repo = repo

    def _run(self, arguments: list[str], text: str | None = None) -> str:
        try:
            done = subprocess.run(
                ["gh", *arguments],
                input=text,
                stdin=subprocess.DEVNULL if text is None else None,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
        except FileNotFoundError as error:
            raise NotReady("gh is not installed") from error
        except subprocess.TimeoutExpired as error:
            raise GhError("GitHub did not answer within 60 seconds") from error
        if done.returncode == 0:
            return done.stdout
        problem = done.stderr.strip()
        if "gh auth login" in problem or "HTTP 401" in problem:
            raise NotReady("not logged in")
        status = re.search(r"\(HTTP (\d{3})\)", problem)
        # Other lines, such as hints to update gh, are not the reason.
        lines = [line for line in problem.splitlines() if "HTTP" in line] or problem.splitlines()
        raise GhError((lines or ["gh failed"])[0][:300], int(status[1]) if status else 0)

    def call(self, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
        """`path` starts after the repo, for example `/labels`."""
        arguments = ["api", "--method", method, f"repos/{self.repo}{path}"]
        text = None
        if data is not None:
            arguments += ["--input", "-"]
            text = json.dumps(data)
        answer = self._run(arguments, text)
        return json.loads(answer) if answer.strip() else None

    def scopes(self) -> set[str] | None:
        """What the login may do. None for logins that do not report it."""
        for line in self._run(["api", "--include", "user"]).splitlines():
            name, _, value = line.partition(":")
            if name.lower() == "x-oauth-scopes":
                return {scope.strip() for scope in value.split(",") if scope.strip()}
            if not line.strip():
                break
        return None

    def set_secret(self, name: str, value: str) -> None:
        # Through standard input: other programs can read the arguments of a command.
        self._run(["secret", "set", name, "--repo", self.repo], value)


def find_github_repo(folder: Path) -> str | None:
    """Return owner/name from the git remotes, `origin` first."""
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), "remote", "-v"], capture_output=True, text=True, timeout=20
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = sorted(done.stdout.splitlines(), key=lambda line: not line.startswith("origin\t"))
    for line in lines:
        # The host must be github.com itself, not for example github.com.example.org.
        found = re.search(
            r"(?:@|//)(?:[^@/\s]+@)?github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?\s", line
        )
        if found:
            return f"{found[1]}/{found[2]}"
    return None
