"""Scripted agents that show the workflow without any AI model, API key, network or sandbox."""

from collections.abc import Sequence
from pathlib import Path

from fixcrew.models import (
    Amount,
    CheckResult,
    CodeRef,
    CoderMemory,
    Comparison,
    Diagnosis,
    FileEdit,
    FixExplanation,
    Investigation,
    Issue,
    Patch,
    Plan,
    Review,
)
from fixcrew.ports import Reply

DEMO_ISSUE = Issue(number=1, title="average([]) crashes", body="It should return 0.")
BUGGY_CODE = "def average(numbers):\n    return sum(numbers) / len(numbers)\n"
FIXED_CODE = (
    "def average(numbers):\n"
    "    if not numbers:\n"
    "        return 0\n"
    "    return sum(numbers) / len(numbers)\n"
)
PROOF_TEST = (
    "from src.stats import average\n\n\n"
    "def test_average_of_empty_list():\n    assert average([]) == 0\n"
)


def create_demo_repo(folder: Path) -> Path:
    (folder / "src").mkdir()
    (folder / "src" / "stats.py").write_text(BUGGY_CODE, encoding="utf-8")
    return folder


class DemoAgents:
    def investigate(self, issue: Issue) -> Reply[Investigation]:
        diagnosis = Diagnosis(
            title="Division by zero for an empty list",
            why_it_is_a_bug="The sum is divided by the list length, which can be 0.",
            trigger_scenarios=["Calling average([])"],
            evidence=[CodeRef(path="src/stats.py", start_line=2, end_line=2)],
        )
        proof = FileEdit(path="tests/test_issue_1.py", new_text=PROOF_TEST)
        return Reply(
            Investigation(notes="Found the cause", diagnosis=diagnosis, proof_test=proof), 1200
        )

    def check_proof(
        self, issue: Issue, investigation: Investigation, result: CheckResult
    ) -> Reply[FileEdit | None]:
        return Reply(None)

    def read_amounts(self, issue: Issue, investigation: Investigation) -> Reply[list[Amount]]:
        return Reply([])

    def plan(self, issue: Issue, investigation: Investigation, memory: CoderMemory) -> Reply[Plan]:
        return Reply(Plan(files=["src/stats.py"], approach="Handle the empty list first"), 400)

    def write_patch(
        self, issue: Issue, investigation: Investigation, plan: Plan, memory: CoderMemory
    ) -> Reply[Patch]:
        explanation = FixExplanation(
            reasoning="Return early for an empty list", pros=["Small change"], cons=[]
        )
        edit = FileEdit(path="src/stats.py", new_text=FIXED_CODE)
        return Reply(Patch(edits=[edit], explanation=explanation), 900)

    def review(
        self,
        issue: Issue,
        investigation: Investigation,
        edits: list[FileEdit],
        tests: CheckResult,
    ) -> Reply[Review]:
        return Reply(Review(passed=True), 600)


class DemoSandbox:
    """Pretends to run tests: the first two patches fail and the third one passes."""

    def __init__(self) -> None:
        self.runs = 0

    def failing_tests(self) -> list[str]:
        return []

    def failing_details(self) -> str:
        return ""

    def confirm_bug(self, proof_test: FileEdit) -> CheckResult:
        return CheckResult(passed=True)

    def run_tests(
        self, proof_test: FileEdit | None, edits: list[FileEdit], **_: Sequence[str]
    ) -> CheckResult:
        self.runs += 1
        return CheckResult(passed=self.runs > 2, details="test_average_of_empty_list failed")

    def compare(self, test: FileEdit, edits: list[FileEdit]) -> Comparison:
        return Comparison(kept=2)
