"""Read-only access to a repo. Agents see files only through this class."""

import fnmatch
import os
import subprocess
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path, PurePosixPath

from fixcrew.models import CodeRef
from fixcrew.rules import SECRET_FILES, is_unsafe_path, matches

SKIPPED_FOLDERS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".tox", ".mypy_cache", ".next",
    ".pytest_cache", ".ruff_cache", "dist", "build", ".idea", ".vscode",
}  # fmt: skip
SKIPPED_FILES = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock")
MAX_FILE_BYTES = 600_000

LANGUAGES = {
    ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".html": "HTML",
    ".htm": "HTML", ".jinja": "HTML", ".vue": "Vue", ".svelte": "Svelte", ".css": "CSS",
    ".scss": "SCSS", ".java": "Java", ".kt": "Kotlin", ".go": "Go", ".rs": "Rust", ".c": "C",
    ".h": "C", ".cpp": "C++", ".hpp": "C++", ".cu": "CUDA", ".cs": "C#", ".rb": "Ruby",
    ".php": "PHP", ".swift": "Swift", ".dart": "Dart", ".sql": "SQL", ".sh": "Shell",
    ".r": "R", ".scala": "Scala", ".lua": "Lua",
}  # fmt: skip


@dataclass(frozen=True)
class Match:
    path: str
    line: int
    text: str


class RepoReader:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    @cached_property
    def files(self) -> list[str]:
        """Readable text files, without secrets, dependencies and ignored files."""
        names = self._git_files()
        if names is None:
            names = []
            for folder, folders, found in os.walk(self.root):
                folders[:] = [name for name in folders if name not in SKIPPED_FOLDERS]
                base = Path(folder).relative_to(self.root)
                names += [(base / name).as_posix() for name in found]
        return sorted(name for name in names if self._is_readable(name))

    def _git_files(self) -> list[str] | None:
        if not (self.root / ".git").exists():
            return None
        try:
            listed = subprocess.run(
                ["git", "-C", str(self.root), "ls-files", "-coz", "--exclude-standard"],
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if listed.returncode:
            return None
        return [name for name in listed.stdout.decode("utf-8", "replace").split("\0") if name]

    def _is_readable(self, path: str) -> bool:
        parts = PurePosixPath(path).parts
        if is_unsafe_path(path) or matches(path, SECRET_FILES) or parts[-1] in SKIPPED_FILES:
            return False
        if any(part in SKIPPED_FOLDERS for part in parts[:-1]) or parts[-1].endswith(".min.js"):
            return False
        current = self.root
        for part in parts:
            current = current / part
            if current.is_symlink():
                return False
        try:
            if not current.is_file() or current.stat().st_size > MAX_FILE_BYTES:
                return False
            with current.open("rb") as file:
                return b"\0" not in file.read(4096)
        except OSError:
            return False

    def refresh(self) -> None:
        self.__dict__.pop("files", None)

    def text(self, path: str) -> str:
        """Raise KeyError for anything that is not in `files`."""
        if path not in self.files:
            raise KeyError(path)
        return (self.root / path).read_bytes().decode("utf-8", "replace")

    def lines(self, path: str) -> list[str]:
        return self.text(path).splitlines()

    def snippet(self, ref: CodeRef, limit: int = 60) -> str:
        lines = self.lines(ref.path)[ref.start_line - 1 : ref.end_line]
        return "\n".join(lines[:limit])

    def valid_ref(self, ref: CodeRef) -> bool:
        try:
            return ref.end_line <= len(self.lines(ref.path))
        except (KeyError, OSError):
            return False

    def glob(self, pattern: str) -> list[str]:
        pattern = pattern.strip().removeprefix("./") or "*"
        if pattern.endswith("/"):
            pattern += "*"
        return [
            path
            for path in self.files
            if fnmatch.fnmatch(path.lower(), pattern.lower())
            or fnmatch.fnmatch(path.rsplit("/", 1)[-1].lower(), pattern.lower())
        ]

    def search(self, words: list[str], pattern: str = "*", limit: int = 80) -> list[Match]:
        """Find lines containing any of the words. Plain text, so no slow patterns."""
        wanted = [word.lower() for word in words if word.strip()]
        found = []
        for path in self.glob(pattern):
            for number, line in enumerate(self.lines(path), 1):
                lowered = line.lower()
                if any(word in lowered for word in wanted):
                    found.append(Match(path, number, line.strip()[:200]))
                    if len(found) >= limit:
                        return found
        return found

    def languages(self) -> list[tuple[str, int, int]]:
        """Counted, not guessed: (language, files, lines), most lines first."""
        totals: dict[str, list[int]] = {}
        for path in self.files:
            language = LANGUAGES.get(PurePosixPath(path).suffix.lower())
            if language:
                entry = totals.setdefault(language, [0, 0])
                entry[0] += 1
                entry[1] += len(self.lines(path))
        return sorted(((k, *v) for k, v in totals.items()), key=lambda item: (-item[2], item[0]))
