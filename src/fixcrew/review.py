"""Review the changed lines of a pull request and suggest fixes that a person can accept."""

import re
import textwrap
from collections.abc import Callable
from typing import Annotated, Any

from pydantic import BaseModel, Field

from fixcrew.agents import UNTRUSTED
from fixcrew.index import RepoIndex
from fixcrew.language import Explanations
from fixcrew.llm import ModelClient
from fixcrew.loop import Rejected, Toolbox, run_loop
from fixcrew.models import Text
from fixcrew.rules import SECRET_FILES, matches

MAX_DIFF_CHARS = 80_000

REVIEW_PROMPT = f"""You are Critic and review a pull request before a person does.
Report real problems in the changed lines: wrong results, crashes, security holes, lost data,
broken callers. No praise, no taste, no style. An empty list is a good answer for good code.
- The tools show the code BEFORE this pull request. Use them to see callers and related code.
- Lines of the new version are numbered in the diff. Use these numbers for start_line and line.
- Explain in plain words what goes wrong and in which situation.
- If a small change of exactly these lines fixes it, put the complete new text of the lines
  start_line to line in suggestion, with the right indentation. Otherwise leave it empty.
{UNTRUSTED}"""


class Finding(BaseModel):
    path: Text
    start_line: Annotated[int, Field(ge=1, description="First line of the new version")]
    line: Annotated[int, Field(ge=1, description="Last line of the new version")]
    problem: Text
    situation: Annotated[Text, Field(description="When does it go wrong?")]
    suggestion: str = ""

    def as_comment(self, t: Callable[[str, str], str], safe: Callable[[str], str]) -> dict:
        when = t("Ne zaman", "When")
        body = f"{safe(self.problem)}\n\n**{when}**: {safe(self.situation)}"
        # A fence inside the suggestion would end the block and show the rest as normal text.
        if self.suggestion.strip() and "```" not in self.suggestion:
            code = self.suggestion.rstrip("\n")
            body += f"\n\n```suggestion\n{code}\n```"
        comment = {"path": self.path, "line": self.line, "side": "RIGHT", "body": body}
        if self.start_line < self.line:
            comment |= {"start_line": self.start_line, "start_side": "RIGHT"}
        return comment


class Review(BaseModel):
    summary: Text
    findings: Annotated[list[Finding], Field(max_length=15)] = []


def number_lines(patch: str) -> tuple[str, list[set[int]]]:
    """Add the new line numbers to a diff, and return the lines of each hunk."""
    shown = []
    hunks: list[set[int]] = []
    number = 0
    for line in patch.splitlines():
        start = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", line)
        if start:
            number = int(start[1])
            hunks.append(set())
            shown.append(line)
        elif line.startswith("-"):
            shown.append(f"      {line}")
        elif line.startswith("\\"):
            continue
        else:
            if hunks:
                hunks[-1].add(number)
            shown.append(f"{number:>5} {line}")
            number += 1
    return "\n".join(shown), hunks


def keep_indentation(suggestion: str, numbered: str, start_line: int) -> str:
    """Models often leave out the indentation, and accepting that would break Python code."""
    line = re.search(rf"^ *{start_line} [+ ]([ \t]+)\S", numbered, re.M)
    if not line or not suggestion.strip() or suggestion.lstrip("\n")[0] in " \t":
        return suggestion
    return textwrap.indent(suggestion, line[1])


def review_changes(
    index: RepoIndex, client: ModelClient, title: str, body: str, files: list[dict[str, Any]]
) -> tuple[list[Finding], str]:
    parts, hunks, left_out = [], {}, []
    shown = {}
    size = 0
    language = Explanations(f"{title} {body}")
    for file in files:
        name = file["filename"]
        patch = file.get("patch")  # GitHub leaves it out for binary and very large files.
        if not patch or matches(name, SECRET_FILES) or size + len(patch) > MAX_DIFF_CHARS:
            left_out.append(name)
            continue
        text, hunks[name] = number_lines(patch)
        shown[name] = text
        size += len(patch)
        parts.append(f"### {name} ({file['status']})\n{text}")
    if not parts:
        none = "Okunabilen bir değişiklik yok." if language.turkish else "No readable changes."
        return [], none

    def check(review: Review) -> None:
        for item in review.findings:
            wanted = {item.start_line, item.line}
            if item.start_line > item.line or not any(
                wanted <= lines for lines in hunks.get(item.path, [])
            ):
                raise Rejected(
                    f"{item.path}:{item.start_line}-{item.line} is not inside one block of this "
                    "diff. Use the numbers at the start of the lines."
                )
        problems = " ".join(f"{item.problem} {item.situation}" for item in review.findings)
        language.check(review.summary, problems)

    result = run_loop(
        client,
        "detective",
        REVIEW_PROMPT,
        f"<pull_request>\n{title}\n\n{body[:6000]}\n</pull_request>\n\nDiff:\n"
        + "\n\n".join(parts)
        + language.reminder,
        Review,
        Toolbox(index, client).tools(),
        check=check,
        max_steps=15,
        max_seconds=480,
    )
    for item in result.value.findings:
        item.suggestion = keep_indentation(item.suggestion, shown[item.path], item.start_line)
    summary = result.value.summary
    if left_out:
        label = "İncelenmeyen dosyalar" if language.turkish else "Not reviewed"
        summary += f"\n\n{label}: " + ", ".join(f"`{name}`" for name in left_out[:20])
    return result.value.findings, summary
