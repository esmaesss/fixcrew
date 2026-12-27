"""Find the places in the code that an answer cites, and leave everything else as it is.

Models write the same place in many ways: [a.py:3], `a.py:3`, (a.py:3-5), [[a.py:3]](a.py:3) or
[name](a.py#L3). All of them become [a.py:3], and places that are not true are removed.
Code samples and normal links are never changed.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from fixcrew.reader import LANGUAGES

# Returns the full path if the model has read these lines, or None.
Check = Callable[[str, int, int], str | None]

PATH = r"[\w@./()-]*\w\.\w+"
LINES = r"L?\d+(?:[-–]L?\d+)?"
# "path:12", "path:12-20", or more of them such as "a.py:1-2, 5-6; b.py:9".
PLACE = re.compile(
    rf"(?:(?P<path>{PATH}):|(?<=[\s,;]))L?(?P<start>\d+)(?:[-–]L?(?P<end>\d+))?(?!\w)"
)
FENCE = re.compile(r"(?P<lead>[ \t>]*)(?P<fence>`{3,}|~{3,})(?P<rest>[^\n]*)")
CODE = re.compile(r"(?<![`\\])(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`)")
TOKEN = re.compile(
    # The text of a link may contain one more pair of brackets, its target one of parentheses.
    r"(?<!!)\[(?P<label>(?:[^\[\]\n]|\[[^\[\]\n]*\])+)\]"
    r"\((?P<target>(?:[^()\n]|\([^()\n]*\))*)\)"
    rf"|(?P<code>{CODE.pattern})"
    rf"|(?P<brackets>\[\[`?{PATH}:L?\d[^\[\]\n]*\]\]|\[`?{PATH}:L?\d[^\[\]\n]*\])"
    r"|(?P<url>\w+://[^\s<>)\]]+)"
    rf"|(?P<bare>(?<![\w@./-])[\w@./-]*\w\.[a-zA-Z]\w*:{LINES}(?!\w|[.:]\d))"
)
ONLY_PLACES = re.compile(rf"{PATH}:{LINES}(?:[\s,;]+(?:{PATH}:)?{LINES})*")
ANCHOR = re.compile(rf"(?:https?://\S+?/blob/[^/\s]+/)?(?P<path>{PATH})#(?P<lines>{LINES})")
REMOVED = "\0"  # Stands for a citation that was not true, until the text is tidied up.
EMPTY_BRACKETS = re.compile(r"[ \t]*\((?:\0[\s,;]*)+\)|[ \t]+\0(?=[.,;:\s]|$)")


@dataclass(frozen=True)
class Place:
    path: str
    start: int
    end: int

    def __str__(self) -> str:
        return f"[{self.path}:{self.start}" + (f"-{self.end}]" if self.end > self.start else "]")


def _blocks(text: str) -> list[tuple[bool, str]]:
    """Split the text into (is it a code block, part).

    A fence counts only if it is closed and no line leaves its indentation or quote. Otherwise
    GitHub may show a part as normal text that we would take for code.
    """
    parts: list[tuple[bool, str]] = []
    normal: list[str] = []
    lines = text.splitlines(keepends=True)
    position = 0
    while position < len(lines):
        end = _end_of_block(lines, position)
        if end is None:
            normal.append(lines[position])
            position += 1
            continue
        parts += [(False, "".join(normal)), (True, "".join(lines[position:end]))]
        normal = []
        position = end
    return [*parts, (False, "".join(normal))]


def _end_of_block(lines: list[str], start: int) -> int | None:
    opening = FENCE.match(lines[start])
    if not opening or "`" in opening["rest"]:
        return None
    lead, fence = opening["lead"], opening["fence"]
    for number in range(start + 1, len(lines)):
        line = lines[number]
        if not line.strip() and ">" not in lead:
            continue
        if not line.startswith(lead):
            return None
        closing = line[len(lead) :].strip()
        if len(closing) >= len(fence) and not closing.strip(fence[0]):
            return number + 1
    return None


def outside_code(text: str, change: Callable[[str], str]) -> str:
    """Change the text, but neither code blocks nor `code`."""
    result = []
    for is_block, part in _blocks(text):
        if is_block:
            result.append(part)
            continue
        position = 0
        for match in CODE.finditer(part):
            result += [change(part[position : match.start()]), match[0]]
            position = match.end()
        result.append(change(part[position:]))
    return "".join(result)


def _places(text: str, check: Check) -> list[Place]:
    found = []
    path = ""
    for part in PLACE.finditer(text):
        path = part["path"] or path
        start = int(part["start"])
        end = int(part["end"] or start)
        full = check(path, start, end) if path and 1 <= start <= end else None
        if full:
            found.append(Place(full, start, end))
    return found


def _plain(text: str) -> str:
    """Without the brackets and backticks around it."""
    return text.strip("[]` ")


def tidy(text: str, check: Check) -> tuple[str, list[Place]]:
    """Return the text with one spelling for all true citations, and these citations."""
    cited: list[Place] = []

    def cite(source: str) -> str:
        places = _places(source, check)
        cited.extend(places)
        return " ".join(map(str, places)) or REMOVED

    def link(match: re.Match[str]) -> str:
        label, target = match["label"], match["target"].strip()
        address = _plain(target).removeprefix("./")
        if anchor := ANCHOR.fullmatch(address):
            address = f"{anchor['path']}:{anchor['lines']}"
        to_code = ONLY_PLACES.fullmatch(address)
        if ONLY_PLACES.fullmatch(_plain(label)):
            place = cite(label)
            if place == REMOVED and to_code:
                place = cite(address)
            # "[a.py:3] (a remark)" is not a link, so the remark has to stay.
            return f"{place} ({target})" if " " in target and not to_code else place
        if to_code:
            place = cite(address)
            return label if place == REMOVED else f"{label} {place}"
        return match[0]

    def replace(match: re.Match[str]) -> str:
        if match["url"]:
            return match[0]
        if match["label"]:
            return link(match)
        if match["brackets"]:
            return cite(match["brackets"])
        inner = _plain(match["code"] or match["bare"])
        if not ONLY_PLACES.fullmatch(inner):
            return match[0]
        place = cite(inner)
        # "example.com:8080" looks like a place, but it is none.
        ending = "." + inner.split(":")[0].rsplit(".", 1)[-1].lower()
        return match[0] if place == REMOVED and ending not in LANGUAGES else place

    parts = [
        part if is_block else EMPTY_BRACKETS.sub("", TOKEN.sub(replace, part))
        for is_block, part in _blocks(text.replace(REMOVED, ""))
    ]
    return "".join(parts).replace(REMOVED, ""), list(dict.fromkeys(cited))
