"""What the workflow needs from the outside world. It knows no provider or tool by name."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from fixcrew.models import (
    Amount,
    ChangedTests,
    CheckResult,
    CoderMemory,
    Comparison,
    Conflict,
    Effect,
    FileEdit,
    Investigation,
    Issue,
    Patch,
    Plan,
    Review,
    Undo,
    UndoneLines,
)


class ServiceError(Exception):
    """A model or the sandbox is still failing after its own retries and fallbacks."""


@dataclass(frozen=True)
class Reply[T]:
    """An agent's answer and the tokens it used."""

    value: T
    tokens: int = 0


class Agents(Protocol):
    """The four crew members that use an AI model."""

    def investigate(self, issue: Issue) -> Reply[Investigation]: ...

    def check_proof(
        self, issue: Issue, investigation: Investigation, result: CheckResult
    ) -> Reply[FileEdit | None]:
        """Look at the proof test's real result. Return a corrected test, or None to keep it."""
        ...

    def read_amounts(self, issue: Issue, investigation: Investigation) -> Reply[list[Amount]]:
        """Copy the amounts of the request, each with an example of its unit from the code."""
        ...

    def test_in_the_way(
        self,
        issue: Issue,
        investigation: Investigation,
        edits: list[FileEdit],
        tests: CheckResult,
    ) -> Reply[Conflict | None]:
        """Say if a test that the change broke has to change too, or None if the change is wrong."""
        ...

    def change_tests(
        self,
        issue: Issue,
        investigation: Investigation,
        edits: list[FileEdit],
        tests: list[str],
        result: str,
        complaint: str,
    ) -> Reply[ChangedTests]:
        """Adapt these existing tests, and no others, to the change. `complaint` says what was wrong
        with the last try."""
        ...

    def plan(
        self, issue: Issue, investigation: Investigation, memory: CoderMemory
    ) -> Reply[Plan]: ...

    def write_patch(
        self, issue: Issue, investigation: Investigation, plan: Plan, memory: CoderMemory
    ) -> Reply[Patch]: ...

    def review(
        self,
        issue: Issue,
        investigation: Investigation,
        edits: list[FileEdit],
        tests: CheckResult,
    ) -> Reply[Review]:
        """Judge the edits. The Coder's explanation is withheld so it cannot persuade."""
        ...

    def take_back(self, undo: Undo, complaint: str) -> Reply[UndoneLines]:
        """Write the lines of every clash without the change that is taken back."""
        ...

    def check_undo(
        self, undo: Undo, lines: UndoneLines, edits: list[FileEdit]
    ) -> Reply[CheckResult]:
        """Say whether only that change is gone and everything later is still there."""
        ...


class Sandbox(Protocol):
    """Runs the repo's code in isolation. Uses no AI model, so results cannot be made up."""

    def failing_tests(self) -> list[str]:
        """The repo's own tests that fail before any change."""
        ...

    def failing_details(self) -> str:
        """What the test run before any change printed."""
        ...

    def confirm_bug(self, proof_test: FileEdit) -> CheckResult:
        """Pass if the proof test really fails on the unchanged code."""
        ...

    def run_tests(
        self,
        proof_test: FileEdit | None,
        edits: list[FileEdit],
        *,
        must_pass: Sequence[str] = (),
        deleted: Sequence[str] = (),
    ) -> CheckResult:
        """Pass if the proof test passes and no test that used to pass is broken.

        `must_pass` are tests that have to pass whatever they did before. `deleted` ones must be
        gone.
        """
        ...

    def effect(self, edits: list[FileEdit]) -> Effect:
        """Run all tests with these edits and compare them with the results before."""
        ...

    def compare(self, test: FileEdit, edits: list[FileEdit]) -> Comparison:
        """Run a new test file on the unchanged and on the changed code."""
        ...
