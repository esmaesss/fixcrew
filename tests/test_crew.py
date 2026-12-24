import pytest

from fixcrew.cli import main
from fixcrew.config import Settings
from fixcrew.crew import ApprovedPlan, Reply, run_crew
from fixcrew.demo import DEMO_ISSUE, DemoAgents
from fixcrew.models import CheckResult, FileChange, Investigation

OK = CheckResult(passed=True)
FAILED = CheckResult(passed=False, details="boom")


class FakeAgents(DemoAgents):
    """Succeeds at once unless told otherwise. The last scripted verdict repeats."""

    def __init__(self, tests=(OK,), reviews=(OK,), patches=(), proven=True, diagnosed=True):
        super().__init__()
        self.tests, self.reviews, self.patches = list(tests), list(reviews), list(patches)
        self.proven, self.diagnosed = proven, diagnosed
        self.calls, self.feedback_seen = [], []

    @staticmethod
    def _next(script):
        return script.pop(0) if len(script) > 1 else script[0]

    def investigate(self, issue):
        self.calls.append("detective")
        reply = super().investigate(issue)
        if self.proven:
            return reply
        diagnosis = reply.value.diagnosis if self.diagnosed else None
        return Reply(Investigation(notes="Could not reproduce", diagnosis=diagnosis), reply.tokens)

    def plan(self, issue, investigation):
        self.calls.append("planner")
        return super().plan(issue, investigation)

    def write_patch(self, issue, investigation, plan, feedback):
        self.calls.append("coder")
        self.feedback_seen.append(list(feedback))
        reply = super().write_patch(issue, investigation, plan, feedback)
        if self.patches:
            changes = self._next(self.patches)
            return Reply(reply.value.model_copy(update={"changes": changes}), reply.tokens)
        return reply

    def run_tests(self, investigation, patch):
        self.calls.append("tester")
        return Reply(self._next(self.tests))

    def review(self, issue, investigation, patch):
        self.calls.append("critic")
        return Reply(self._next(self.reviews), 600)


def run(agents, **kwargs):
    settings = Settings(**kwargs.pop("settings", {}))
    return run_crew(DEMO_ISSUE, agents, settings, **kwargs)


def test_happy_path_order():
    agents = FakeAgents()
    result = run(agents)
    assert result["outcome"] == "pull_request"
    assert agents.calls == ["detective", "planner", "coder", "tester", "critic"]
    assert [step.agent for step in result["steps"]] == agents.calls
    assert result["tokens"] == 1200 + 400 + 900 + 600


def test_failures_go_back_to_the_coder_with_feedback():
    agents = FakeAgents(tests=[FAILED, OK], reviews=[FAILED, OK])
    result = run(agents)
    assert result["outcome"] == "pull_request"
    assert result["attempts"] == 3
    assert agents.feedback_seen == [[], ["Tests: boom"], ["Tests: boom", "Review: boom"]]


@pytest.mark.parametrize("script", [{"tests": [FAILED]}, {"reviews": [FAILED]}])
def test_stops_after_three_attempts(script):
    agents = FakeAgents(**script)
    result = run(agents)
    assert (result["outcome"], agents.calls.count("coder")) == ("report", 3)


def test_more_attempts_than_langgraphs_default_step_limit():
    agents = FakeAgents(tests=[FAILED] * 39 + [OK])
    assert run(agents, settings={"max_attempts": 40})["outcome"] == "pull_request"


def test_unlimited_attempts_still_stop_at_the_token_limit():
    agents = FakeAgents(tests=[FAILED])
    result = run(agents, settings={"max_attempts": "unlimited", "max_tokens_per_run": 50_000})
    assert (result["outcome"], result["reason"]) == ("report", "Token limit reached")
    assert 50_000 <= result["tokens"] < 51_000


def test_unlimited_attempts_still_stop_at_the_time_limit():
    now = [0.0]

    def clock():
        now[0] += 5
        return now[0]

    settings = {"max_attempts": "unlimited", "max_minutes_per_run": 10}
    result = run(FakeAgents(tests=[FAILED]), settings=settings, clock=clock)
    assert (result["outcome"], result["reason"]) == ("report", "Time limit reached")


def test_limit_does_not_skip_the_critic():
    agents = FakeAgents()
    result = run(agents, settings={"max_tokens_per_run": 2500})
    assert result["outcome"] == "report"
    assert "critic" not in agents.calls


def test_blocked_patch_is_never_tested():
    bad = [FileChange(path=".github/workflows/ci.yml", status="modified")]
    agents = FakeAgents(patches=[bad])
    assert run(agents)["outcome"] == "report"
    assert "tester" not in agents.calls
    assert "protected file" in agents.feedback_seen[1][0]


@pytest.mark.parametrize("status", ["added", "modified", "deleted"])
def test_coder_cannot_touch_the_proof_test(status):
    agents = FakeAgents(patches=[[FileChange(path="tests/test_issue_1.py", status=status)]])
    assert run(agents)["outcome"] == "report"
    assert "tester" not in agents.calls


def test_empty_patch_is_blocked_even_with_a_proof_test():
    agents = FakeAgents(patches=[[]])
    assert run(agents)["outcome"] == "report"
    assert "tester" not in agents.calls


def test_proof_test_counts_towards_the_size_limit():
    agents = FakeAgents()  # 2 changed lines plus a 5 line proof test
    assert run(agents, settings={"max_changed_lines": 6})["outcome"] == "report"
    assert run(FakeAgents(), settings={"max_changed_lines": 7})["outcome"] == "pull_request"


def test_unproven_bug_leaves_the_code_alone_by_default():
    agents = FakeAgents(proven=False)
    assert run(agents)["outcome"] == "report"
    assert agents.calls == ["detective"]


def test_unproven_bug_can_become_a_draft_but_never_a_normal_pr():
    draft = {"unproven_fix": "draft_pr"}
    assert run(FakeAgents(proven=False), settings=draft)["outcome"] == "draft_pull_request"
    agents = FakeAgents(proven=False, diagnosed=False)
    assert run(agents, settings=draft)["outcome"] == "report"
    assert agents.calls == ["detective"]


def test_plan_approval_pauses_and_resumes():
    settings = {"require_plan_approval": True}
    first = FakeAgents()
    paused = run(first, settings=settings)
    assert paused["outcome"] == "awaiting_plan_approval"
    assert first.calls == ["detective", "planner"]

    second = FakeAgents()
    approved = ApprovedPlan(paused["investigation"], paused["plan"])
    assert run(second, settings=settings, approved=approved)["outcome"] == "pull_request"
    assert second.calls == ["coder", "tester", "critic"]


def test_demo_command(capsys):
    assert main(["demo"]) == 0
    output = capsys.readouterr().out
    assert "no AI model is used" in output
    assert "Outcome: pull_request" in output
