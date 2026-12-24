"""Compare an agent's edits with the files on disk.

The agent only supplies the new text. Whether a file is new and how many lines change is
worked out here, so an agent cannot get around the rules by describing its patch wrongly.
"""

import difflib
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from fixcrew.models import FileChange, FileEdit
from fixcrew.rules import is_unsafe_path


class PatchError(Exception):
    """The edits cannot be applied safely to this repo."""


def _locate(repo: Path, path: str) -> Path:
    """Return the file's location, refusing anything that could lead outside the repo."""
    if is_unsafe_path(path) or "\0" in path:
        raise PatchError(f"{path!r}: unsafe path")
    current = repo
    parts = PurePosixPath(path).parts
    for index, part in enumerate(parts):
        current = current / part
        if current.is_symlink():
            raise PatchError(f"{path}: symbolic links are not supported")
        is_last = index == len(parts) - 1
        if current.exists() and (current.is_dir() if is_last else not current.is_dir()):
            raise PatchError(f"{path}: conflicts with an existing file or folder")
    return current


def _read(target: Path, path: str) -> str:
    # Bytes, not read_text(): that would hide a change of line endings.
    try:
        return target.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise PatchError(f"{path}: not a readable text file") from error


def _count_lines(old: str, new: str) -> tuple[int, int]:
    diff = list(
        difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True), n=0)
    )[2:]
    return sum(line[0] == "+" for line in diff), sum(line[0] == "-" for line in diff)


def describe_edits(repo: Path, edits: Sequence[FileEdit]) -> list[FileChange]:
    """Return what the edits really change. Edits that change nothing are left out."""
    changes = []
    seen = set()
    for edit in edits:
        target = _locate(repo, edit.path)
        if edit.path.lower() in seen:
            raise PatchError(f"{edit.path}: edited more than once")
        seen.add(edit.path.lower())

        exists = target.exists()
        if edit.new_text is None and not exists:
            raise PatchError(f"{edit.path}: cannot delete a file that does not exist")
        old = _read(target, edit.path) if exists else ""
        new = edit.new_text or ""
        if exists and edit.new_text == old:
            continue
        status = "added" if not exists else "deleted" if edit.new_text is None else "modified"
        added, deleted = _count_lines(old, new)
        changes.append(
            FileChange(path=edit.path, status=status, lines_added=added, lines_deleted=deleted)
        )
    return changes


def apply_edits(repo: Path, edits: Sequence[FileEdit]) -> None:
    """Write the edits to a working copy. Check them with the rules first."""
    describe_edits(repo, edits)  # Refuse the whole patch before touching any file.
    for edit in edits:
        target = _locate(repo, edit.path)
        if edit.new_text is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(edit.new_text.encode("utf-8"))
