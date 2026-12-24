"""Scripted agents that show the workflow without any AI model, API key or network."""

from fixcrew.crew import Reply
from fixcrew.models import (
    CheckResult,
    CodeRef,
    Diagnosis,
    FileChange,
    FixExplanation,
    Investigation,
    Issue,
    Patch,
    Plan,
)

DEMO_ISSUE = Issue(number=1, title="average([]) crashes", body="It should return 0.")


class DemoAgents:
    """The first patch fails the tests, the second is rejected, the third is approved."""

    def __init__(self) -> None:
        self.attempt = 0

    def investigate(self, issue: Issue) -> Reply[Investigation]:
        diagnosis = Diagnosis(
            title="Division by zero for an empty list",
            why_it_is_a_bug="The sum is divided by the list length, which can be 0.",
            trigger_scenarios=["Calling average([])"],
            evidence=[CodeRef(path="src/stats.py", start_line=2, end_line=2)],
        )
        test = FileChange(path="tests/test_issue_1.py", status="added", lines_added=5)
        return Reply(Investigation(notes="Reproduced", diagnosis=diagnosis, proof_test=test), 1200)

    def plan(self, issue: Issue, investigation: Investigation) -> Reply[Plan]:
        return Reply(Plan(files=["src/stats.py"], approach="Handle the empty list first"), 400)

    def write_patch(
        self, issue: Issue, investigation: Investigation, plan: Plan, feedback: list[str]
    ) -> Reply[Patch]:
        self.attempt += 1
        change = FileChange(path="src/stats.py", status="modified", lines_added=2)
        explanation = FixExplanation(
            reasoning="Return early for an empty list", pros=["Small change"], cons=[]
        )
        return Reply(Patch(changes=[change], explanation=explanation), 900)

    def run_tests(self, investigation: Investigation, patch: Patch) -> Reply[CheckResult]:
        return Reply(CheckResult(passed=self.attempt > 1, details="test_issue_1 failed"))

    def review(
        self, issue: Issue, investigation: Investigation, patch: Patch
    ) -> Reply[CheckResult]:
        return Reply(CheckResult(passed=self.attempt > 2, details="Also handle None"), 600)
