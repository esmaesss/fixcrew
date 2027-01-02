"""`/undo`: take back a change that `/fix` has added to a pull request.

Everything here is worked out by git and by code. Only if later commits changed the same lines, the
agents help, and they only write the text for those places.
"""

import base64
import binascii
import difflib
import json
import re
import subprocess
import tempfile
import zlib
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fixcrew.language import Texts
from fixcrew.models import Clash, FileEdit
from fixcrew.pulls import GitError
from fixcrew.rules import is_test_file
from fixcrew.testedits import find_tests, locate

Part = Literal["code", "tests"]
COMMAND = re.compile(r"\s*/undo(?!\S)[^\S\n]*([^\n]*)")
CHOICE = re.compile(r"#?(\d{1,3})((?:\s+\w+){0,3})")
WORDS: dict[str, Part] = {
    "kod": "code",
    "kodu": "code",
    "code": "code",
    "test": "tests",
    "testi": "tests",
    "testler": "tests",
    "testleri": "tests",
    "tests": "tests",
}
AND = ("ve", "and")
CONFIRM = ("onayla", "onaylıyorum", "confirm")
PREFIX = "[fixcrew] "
TESTS_SUFFIX = " (tests)"
UNDID = re.compile(r"^FixCrew-Undo: ([0-9a-f]{7,64}) (code|tests|code tests)$", re.M)
PENDING = re.compile(r"<!-- fixcrew:pending ([\w+/=]*) -->")
MAX_PENDING = 25_000  # Together with the shown lines it has to fit into one comment.
MAX_LATER = 60  # Commits that are searched for the one that is in the way.
MARKER = 47  # So long that no file contains such a line by chance.


@dataclass(frozen=True)
class Command:
    """What a person wrote after `/undo`. All empty: show the list."""

    number: int = 0
    parts: tuple[Part, ...] = ()  # None named means all.
    confirm: bool = False
    unknown: str = ""


def undo_request(text: str | None) -> Command | None:
    """None if it is another comment. Only the first line counts."""
    found = COMMAND.match(text or "")
    if not found:
        return None
    words = found[1].strip()
    if words.lower() in CONFIRM:
        return Command(confirm=True)
    chosen = CHOICE.fullmatch(words.rstrip(".").lower())
    names = [word for word in chosen[2].split() if word not in AND] if chosen else []
    if not chosen or any(name not in WORDS for name in names):
        return Command(unknown=words)  # Never guess what should be taken back.
    wanted = {WORDS[name] for name in names}
    return Command(int(chosen[1]), tuple(part for part in ("code", "tests") if part in wanted))


@dataclass(frozen=True)
class Change:
    """One `/fix` in a pull request: its code and, if they changed too, the tests."""

    number: int
    subject: str
    before: str  # The commit that it was made on.
    first: str
    last: str
    later: tuple[tuple[str, str], ...]  # The commits after it, each with its title.
    undone: frozenset[Part]


def find_changes(commits: list[dict[str, Any]], bot: str, branch: str) -> list[Change]:
    """Oldest first, so that the numbers stay the same when more is added."""
    found: list[dict[str, Any]] = []
    undone: dict[str, set[Part]] = {}
    for index, item in enumerate(commits):
        message = item["commit"]["message"]
        title = message.partition("\n")[0]
        if (item.get("author") or {}).get("login") != bot or not title.startswith(PREFIX):
            continue
        if taken_back := UNDID.search(message):
            parts = [part for part in ("code", "tests") if part in taken_back[2].split()]
            undone.setdefault(taken_back[1], set()).update(parts)
            continue
        if len(item["parents"]) != 1 or (index == 0 and branch.startswith("fixcrew/issue-")):
            continue  # The pull request of an issue is that first change. Closing it is enough.
        parent = item["parents"][0]["sha"]
        previous = found[-1] if found else None
        if previous and previous["last"] == parent and title == previous["title"] + TESTS_SUFFIX:
            previous |= {"last": item["sha"], "index": index}
            continue
        found.append(
            {"title": title, "before": parent, "first": item["sha"], "last": item["sha"]}
            | {"index": index}
        )
    return [
        Change(
            number=number,
            subject=item["title"].removeprefix(PREFIX).removesuffix(TESTS_SUFFIX),
            before=item["before"],
            first=item["first"],
            last=item["last"],
            later=tuple(
                (after["sha"], after["commit"]["message"].partition("\n")[0])
                for after in commits[item["index"] + 1 :]
            ),
            undone=frozenset(undone.get(item["first"], ())),
        )
        for number, item in enumerate(found, 1)
    ]


def _read(repo: Path, *arguments: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, timeout=60)
    if done.returncode:
        raise GitError(f"git {arguments[0]} failed: {done.stderr.decode()[-300:].strip()}")
    return done.stdout


def _text(repo: Path, commit: str, path: str) -> str | None:
    """The file in that commit, or None if it is not there."""
    if not _read(repo, "ls-tree", commit, "--", f":(literal){path}"):
        return None
    try:
        return _read(repo, "cat-file", "blob", f"{commit}:{path}").decode("utf-8")
    except UnicodeDecodeError as error:
        raise GitError(f"{path} is not a text file") from error


def files_of(repo: Path, change: Change) -> dict[Part, list[str]]:
    """Its files. A new test that came together with the code counts as a test as well."""
    names = _read(repo, "diff", "--name-only", "--no-renames", "-z", change.before, change.last)
    paths = [name for name in names.decode("utf-8", "replace").split("\0") if name]
    return {
        "code": [path for path in paths if not is_test_file(path)],
        "tests": [path for path in paths if is_test_file(path)],
    }


@dataclass
class Merged:
    """A file without the change. Where later commits touched the same lines, there is a clash."""

    path: str
    now: str | None
    written: str | None  # What the change made of the file.
    before: str | None
    pieces: list[str | Clash]
    settled: bool = False  # Nothing had to be merged: the file becomes `result`.
    result: str | None = None

    @property
    def clashes(self) -> list[Clash]:
        return [piece for piece in self.pieces if isinstance(piece, Clash)]

    def text(self, solutions: dict[int, str]) -> str | None:
        """The whole file, with the solved clashes by their number."""
        if self.settled:
            return self.result
        whole = "".join(
            solutions[piece.number] if isinstance(piece, Clash) else piece for piece in self.pieces
        )
        if self.clashes and self.now and self.pieces[-1] is self.clashes[-1]:
            # Git ends every side of a clash with a line break, also at the end of the file.
            whole = whole if self.now.endswith("\n") else whole.removesuffix("\n")
        if not whole.strip() and self.before is None:
            return None  # The change had created the file, and nothing else is in it.
        return whole

    def with_gaps(self) -> str:
        return "".join(
            f"<<< CLASH {piece.number} >>>\n" if isinstance(piece, Clash) else piece
            for piece in self.pieces
        )


def merge(
    path: str, now: str | None, written: str | None, before: str | None, number: int = 1
) -> Merged:
    """Take back the step from `before` to `written`, and keep everything that came later.

    `number` is the one of the first clash.
    """

    def whole(text: str | None) -> Merged:
        return Merged(path, now, written, before, [], settled=True, result=text)

    if now == written:
        return whole(before)
    if now == before or now is None:
        return whole(now)  # Taken back already, or a later commit has deleted the file.
    with tempfile.TemporaryDirectory(prefix="fixcrew-") as folder:
        files = [Path(folder) / name for name in ("now", "written", "before")]
        for file, text in zip(files, (now, written, before), strict=True):
            file.write_bytes((text or "").encode())
        done = subprocess.run(
            ["git", "merge-file", "-p", "--diff3", f"--marker-size={MARKER}", *map(str, files)],
            capture_output=True, timeout=60,
        )  # fmt: skip
    if not 0 <= done.returncode < 128:
        raise GitError(f"{path} could not be merged: {done.stderr.decode()[-300:].strip()}")
    pieces: list[str | Clash] = [""]
    sides: list[str] = []
    for line in re.findall(r"[^\n]*\n|[^\n]+", done.stdout.decode()):
        mark = line[0] if line.startswith(tuple(sign * MARKER for sign in "<|=>")) else ""
        if mark == "<":
            sides = [""]
        elif mark in ("|", "=") and sides:
            sides.append("")
        elif mark == ">" and sides:
            clash = Clash(number=number, path=path, now=sides[0], written=sides[1], before=sides[2])
            pieces += [clash, ""]
            number, sides = number + 1, []
        elif sides:
            sides[-1] += line
        else:
            assert isinstance(pieces[-1], str)
            pieces[-1] += line
    return Merged(path, now, written, before, [piece for piece in pieces if piece != ""])


def merge_all(repo: Path, change: Change, paths: Sequence[str], head: str) -> list[Merged]:
    files: list[Merged] = []
    for path in paths:
        texts = (_text(repo, commit, path) for commit in (head, change.last, change.before))
        number = 1 + sum(len(file.clashes) for file in files)
        files.append(merge(path, *texts, number=number))
    return files


def as_edits(files: Sequence[Merged], solutions: dict[int, str]) -> list[FileEdit]:
    """Only files that really change."""
    edits = [FileEdit(path=file.path, new_text=file.text(solutions)) for file in files]
    return [edit for edit, file in zip(edits, files, strict=True) if (edit.new_text != file.now)]


def in_the_way(repo: Path, change: Change, files: Sequence[Merged]) -> list[tuple[str, str]]:
    """The later commits, with their titles, because of which these files have clashes.

    Their versions of the file are tried one after the other.
    """
    found = []
    for file in files:
        seen: list[str] = []
        for commit, title in change.later[:MAX_LATER] if file.clashes else ():
            then = merge(
                file.path, _text(repo, commit, file.path), file.written, file.before
            ).clashes
            if (texts := [clash.now for clash in then]) != seen:
                seen = texts
                if texts:
                    found.append((commit, title))
    order = [commit for commit, _ in change.later]
    return sorted(set(found), key=lambda item: order.index(item[0]))


def deleted_tests(
    names: Collection[str], files: Sequence[Merged], edits: Sequence[FileEdit]
) -> list[str]:
    """Of these names in the test results, the ones that are gone because the change is."""
    texts = {edit.path: edit.new_text for edit in edits}
    before = {file.path: file.now for file in files}
    gone = []
    for name in names:
        path, test = locate(name)
        if path not in texts:
            continue
        text = texts[path]
        known = test in find_tests(path, before[path] or "")
        if text is None or (known and test not in find_tests(path, text)):
            gone.append(name)
    return gone


def own_tests(names: Collection[str], files: Sequence[Merged]) -> list[str]:
    """Of these names in the test results, the tests that the change itself has written."""
    own: set[tuple[str, str]] = set()
    for file in files:
        if not is_test_file(file.path) or file.written is None:
            continue
        old, new = (_bodies(file.path, text or "") for text in (file.before, file.written))
        own |= {(file.path, test) for test, body in new.items() if old.get(test) != body}
    return [name for name in names if locate(name) in own]


def _bodies(path: str, text: str) -> dict[str, list[bytes]]:
    data = text.encode()
    return {
        name: [data[start:end] for start, end in spans]
        for name, spans in find_tests(path, text).items()
    }


def message_of(change: Change, parts: Collection[Part]) -> str:
    """The second paragraph is how the next `/undo` knows about this one."""
    named = [part for part in ("code", "tests") if part in parts]
    only = f" (only {named[0]})" if len(named) == 1 else ""
    return f"{PREFIX}undo: {change.subject}{only}\n\nFixCrew-Undo: {change.first} {' '.join(named)}"


@dataclass(frozen=True)
class Pending:
    """An undo that a person still has to allow, because tests would break."""

    change: str  # The first commit of the change.
    parts: tuple[Part, ...]
    head: str  # It is only valid for this commit.
    solutions: dict[int, str]
    removed: str = ""
    kept: str = ""


def save_pending(pending: Pending | None) -> str:
    """Hidden in the comment. None means that nothing is waiting. Empty if it is too long."""
    if pending is None:
        return "<!-- fixcrew:pending  -->"
    data = json.dumps(pending.__dict__).encode()
    packed = base64.b64encode(zlib.compress(data)).decode()
    return f"<!-- fixcrew:pending {packed} -->" if len(packed) <= MAX_PENDING else ""


def load_pending(comments: list[dict[str, Any]], bot: str) -> Pending | None:
    """Only the last result counts: `/undo confirm` must never mean an older one."""
    for comment in reversed(comments):
        body = comment["body"] or ""
        if comment["user"]["login"] != bot or "<!-- fixcrew:undo " not in body:
            continue
        found = PENDING.search(body)
        if not found or not found[1]:
            return None
        try:
            data = json.loads(zlib.decompress(base64.b64decode(found[1])))
        except (ValueError, binascii.Error, zlib.error):
            return None
        solutions = {int(number): text for number, text in data.pop("solutions").items()}
        return Pending(**data | {"parts": tuple(data["parts"])}, solutions=solutions)
    return None


def part_names(t: Texts, parts: Collection[Part]) -> str:
    names = {"code": t("kod", "code"), "tests": t("test", "tests")}
    return " + ".join(name for part, name in names.items() if part in parts)


def show_list(t: Texts, changes: Sequence[Change], files: dict[int, dict[Part, list[str]]]) -> str:
    """The changes with their numbers. The caller makes the text safe."""
    lines = []
    for change in changes:
        there = [part for part, paths in files[change.number].items() if paths]
        left = [part for part in there if part not in change.undone]
        state = f"({part_names(t, there)})"
        if not left:
            state = t("(geri alındı)", "(taken back)")
        elif len(left) < len(there):
            gone = part_names(t, change.undone)
            rest = part_names(t, left)
            state = t(f"({gone} geri alındı, {rest} duruyor)", f"({gone} taken back, {rest} left)")
        # GitHub turns the commit into a link. Two changes can have the same title.
        lines.append(f"{change.number}. {change.subject} {state} {change.first[:7]}")
    return "\n".join(lines)


def show_diff(files: Sequence[Merged], edits: Sequence[FileEdit], most: int = 80) -> str:
    now = {file.path: file.now or "" for file in files}
    lines = [
        line[:300]
        for edit in edits
        for line in difflib.unified_diff(
            now[edit.path].splitlines(), (edit.new_text or "").splitlines(),
            edit.path, edit.path if edit.new_text is not None else "/dev/null", lineterm="", n=2,
        )
    ]  # fmt: skip
    if len(lines) > most:
        lines = [*lines[:most], f"… +{len(lines) - most}"]
    # The text of a file must neither end the block nor imitate our hidden marks.
    text = "\n".join(lines).replace("<!--", "&lt;!--")
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}diff\n{text}\n{fence}"
