"""Safety rules for patches, enforced by code instead of by asking the model."""

from collections.abc import Iterable, Sequence
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

from fixcrew.config import CONFIG_FILE, Settings
from fixcrew.models import FileChange

SECRET_FILES = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
)
ALWAYS_PROTECTED = (".github/", ".git/", CONFIG_FILE, *SECRET_FILES)

# These can switch tests off, so even adding a new one is not allowed.
TEST_CONFIG_FILES = {
    "conftest.py",
    "pytest.ini",
    ".pytest.ini",
    "pyproject.toml",
    "tox.ini",
    "setup.cfg",
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
}
TEST_CONFIG_PATTERNS = (
    "jest.config.*",
    "jest.setup.*",
    "vitest.*",
    "vite.config.*",
    "babel.config.*",
)


def is_unsafe_path(path: str) -> bool:
    """True for paths that could point outside the repo or hide their real target."""
    return (
        path.startswith("/")
        or "\\" in path
        or any(part in ("", ".", "..") for part in path.split("/"))
    )


def matches(path: str, patterns: Iterable[str]) -> bool:
    """`dir/` matches a folder, `*.key` a file name anywhere, `a/*.py` a full path."""
    path = path.lower()
    name = PurePosixPath(path).name
    for pattern in patterns:
        pattern = pattern.lower().removeprefix("./")
        if pattern.endswith("/"):
            if path.startswith(pattern):
                return True
        elif fnmatchcase(path if "/" in pattern else name, pattern):
            return True
    return False


def is_test_file(path: str) -> bool:
    parts = PurePosixPath(path.lower()).parts
    name = parts[-1]
    return (
        any(part in ("test", "tests", "__tests__") for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name in ("test.py", "tests.py")
        or matches(name, ("*.test.*", "*.spec.*"))
    )


def check_patch(
    changes: Sequence[FileChange], settings: Settings, *, may_edit_tests: bool = False
) -> list[str]:
    """Return every rule the patch breaks. An empty list means it may be applied.

    `may_edit_tests` is a permission that a person gives for one run. It is not a setting.
    """
    if not changes:
        return ["The patch does not change any file"]

    problems = []
    if len(changes) > settings.max_files:
        problems.append(f"Changes {len(changes)} files, the limit is {settings.max_files}")
    lines = sum(change.lines_added + change.lines_deleted for change in changes)
    if lines > settings.max_changed_lines:
        problems.append(f"Changes {lines} lines, the limit is {settings.max_changed_lines}")

    protected = (*ALWAYS_PROTECTED, *settings.protected_paths)
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            if is_unsafe_path(path):
                problems.append(f"{path}: unsafe path")
            elif matches(path, protected):
                problems.append(f"{path}: protected file")
            elif PurePosixPath(path.lower()).name in TEST_CONFIG_FILES or matches(
                path, TEST_CONFIG_PATTERNS
            ):
                problems.append(f"{path}: test settings cannot be changed")
            elif change.status != "added" and is_test_file(path) and not may_edit_tests:
                problems.append(f"{path}: existing tests cannot be changed")
    return problems
