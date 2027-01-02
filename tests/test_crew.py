import threading
import time
from dataclasses import replace

import pytest

from fixcrew.cli import main
from fixcrew.config import Settings
from fixcrew.crew import ApprovedPlan, run_crew
from fixcrew.demo import BUGGY_CODE, DEMO_ISSUE, DemoAgents, create_demo_repo
from fixcrew.models import (
    Amount,
    ChangedTests,
    CheckResult,
    CodeRef,
    Comparison,
    Conflict,
    FileEdit,
    Investigation,
    Review,
)
from fixcrew.ports import Reply, ServiceError

OK = Review(passed=True)
FAILED = Review(passed=False, details="boom\nlong output")
OLD_TEST = FileEdit(path="tests/test_issue_1_2.py", new_text="def test_one(): ...\n")


class FakeCrew(DemoAgents):
    """Agents and sandbox in one. Succeeds at once; the last scripted verdict repeats."""

    def __init__(
        self, tests=(OK,), reviews=(OK,), edits=(), proof=OK, down=None, compared=(), **found
    ):
        self.tests, self.reviews, self.edits = list(tests), list(reviews), list(edits)
        self.proof, self.down, self.found = proof, down, found
        self.compared = list(compared)
        self.calls, self.memories, self.plan_memories, self.reviewed = [], [], [], []

    def _call(self, name):
        self.calls.append(name)
        if name == self.down:
            raise ServiceError("no answer")

    @staticmethod
    def _next(script):
        return script.pop(0) if len(script) > 1 else script[0]

    def investigate(self, issue):
        self._call("detective")
        reply = super().investigate(issue)
        return Reply(reply.value.model_copy(update=self.found), reply.tokens)

    def plan(self, issue, investigation, memory):
        self._call("planner")
        self.plan_memories.append(memory)
        return super().plan(issue, investigation, memory)

    def write_patch(self, issue, investigation, plan, memory):
        self._call("coder")
        self.memories.append(memory)
        reply = super().write_patch(issue, investigation, plan, memory)
        if self.edits:
            patch = reply.value.model_copy(update={"edits": self._next(self.edits)})
            return Reply(patch, reply.tokens)
        return reply

    def review(self, *args):
        self._call("critic")
        self.reviewed.append(args)
        return Reply(self._next(self.reviews), 600)

    def confirm_bug(self, proof_test):
        self._call("confirm")
        return self.proof

    def run_tests(self, proof_test, edits, **options):
        self._call("tester")
        return self._next(self.tests)

    def compare(self, test, edits):
        self._call("compare")
        return self._next(self.compared)


@pytest.fixture
def run(tmp_path):
    repo = create_demo_repo(tmp_path)

    def run(crew, settings=None, **kwargs):
        result = run_crew(DEMO_ISSUE, repo, crew, crew, Settings(**settings or {}), **kwargs)
        assert (repo / "src" / "stats.py").read_text() == BUGGY_CODE  # Never touches the repo.
        return result

    run.repo = repo
    return run


def test_happy_path(run):
    crew = FakeCrew()
    result = run(crew)
    assert result["outcome"] == "pull_request"
    assert crew.calls == ["detective", "confirm", "planner", "coder", "tester", "critic"]
    assert result["tokens"] == 1200 + 400 + 900 + 600


def test_replans_once_after_two_failures(run):
    crew = FakeCrew(tests=[FAILED])
    result = run(crew, {"max_attempts": 6})
    assert (result["outcome"], result["attempts"]) == ("report", 6)
    steps = [call for call in crew.calls if call in ("planner", "coder")]
    assert steps == ["planner", "coder", "coder", "planner", "coder", "coder", "coder", "coder"]
    assert crew.plan_memories[0].last is None
    assert crew.plan_memories[1].last.number == 2


def test_coder_remembers_last_failure_in_full_and_older_ones_briefly(run):
    crew = FakeCrew(tests=[FAILED, OK], reviews=[FAILED, OK])
    assert run(crew)["outcome"] == "pull_request"
    first, second, third = crew.memories
    assert (first.last, first.earlier) == (None, [])
    assert (second.last.source, second.last.details) == ("tests", FAILED.details)
    assert second.last.edits[0].path == "src/stats.py"
    assert third.last.source == "review"
    assert third.earlier == ["Attempt 1 (tests): boom"]


def test_critic_never_sees_the_coders_explanation(run):
    crew = FakeCrew()
    run(crew)
    assert "Return early for an empty list" not in repr(crew.reviewed)
    assert "Small change" not in repr(crew.reviewed)


def test_a_fix_that_breaks_old_behaviour_goes_back_to_the_coder(run):
    approved = Review(passed=True, old_behaviour_test=OLD_TEST)
    broken = Comparison(kept=1, broken=["test_one"], details="TypeError")
    crew = FakeCrew(reviews=[approved], compared=[broken, Comparison(kept=3)])
    result = run(crew)
    assert (result["outcome"], result["attempts"], result["kept"]) == ("pull_request", 2, 3)
    told = crew.memories[1].last
    assert told.source == "review"
    assert all(part in told.details for part in ("test_one", "TypeError", OLD_TEST.new_text))

    crew = FakeCrew(reviews=[approved], compared=[broken])
    assert run(crew)["outcome"] == "report"  # An approval alone is not enough.


def test_nothing_is_compared_after_a_rejection_and_failures_are_reported(run):
    crew = FakeCrew(reviews=[FAILED.model_copy(update={"old_behaviour_test": OLD_TEST}), OK])
    assert run(crew)["outcome"] == "pull_request" and "compare" not in crew.calls
    approved = Review(passed=True, old_behaviour_test=OLD_TEST)
    result = run(FakeCrew(reviews=[approved], down="compare"))
    assert result["outcome"] == "report" and "no answer" in result["reason"]


@pytest.mark.parametrize("script", [{"tests": [FAILED]}, {"reviews": [FAILED]}])
def test_stops_after_three_attempts(run, script):
    crew = FakeCrew(**script)
    assert run(crew)["outcome"] == "report"
    assert crew.calls.count("coder") == 3


def test_more_attempts_than_langgraphs_default_step_limit(run):
    crew = FakeCrew(tests=[FAILED] * 39 + [OK])
    assert run(crew, {"max_attempts": 40})["outcome"] == "pull_request"


def test_unlimited_attempts_still_stop_at_the_token_limit(run):
    settings = {"max_attempts": "unlimited", "max_tokens_per_run": 50_000}
    result = run(FakeCrew(tests=[FAILED]), settings)
    assert (result["outcome"], result["reason"]) == ("report", "Token limit reached")
    assert 50_000 <= result["tokens"] < 51_000


def test_unlimited_attempts_still_stop_at_the_time_limit(run):
    now = [0.0]

    def clock():
        now[0] += 5
        return now[0]

    settings = {"max_attempts": "unlimited", "max_minutes_per_run": 10}
    result = run(FakeCrew(tests=[FAILED]), settings, clock=clock)
    assert (result["outcome"], result["reason"]) == ("report", "Time limit reached")


def test_limit_does_not_skip_the_critic(run):
    crew = FakeCrew()
    assert run(crew, {"max_tokens_per_run": 2500})["outcome"] == "report"
    assert "critic" not in crew.calls


@pytest.mark.parametrize(
    "edits, problem",
    [
        ([], "does not change"),
        ([FileEdit(path="src/stats.py", new_text=BUGGY_CODE)], "does not change"),
        ([FileEdit(path=".github/ci.yml", new_text="x")], "protected"),
        ([FileEdit(path="../x.py", new_text="x")], "unsafe"),
        ([FileEdit(path="tests/test_issue_1.py", new_text="x")], "proof test"),
        ([FileEdit(path="tests/TEST_issue_1.py", new_text="x")], "proof test"),
    ],
)
def test_blocked_patch_is_never_run(run, edits, problem):
    crew = FakeCrew(edits=[edits])
    assert run(crew)["outcome"] == "report"
    assert "tester" not in crew.calls
    assert problem in crew.memories[1].last.details


def test_existing_test_is_locked_whatever_the_coder_claims(run):
    (run.repo / "tests").mkdir()
    (run.repo / "tests" / "test_old.py").write_text("def test_old(): assert True\n")
    crew = FakeCrew(edits=[[FileEdit(path="tests/test_old.py", new_text="")]])
    assert run(crew)["outcome"] == "report"
    assert "existing tests" in crew.memories[1].last.details


def test_proof_test_counts_towards_the_size_limit(run):
    # The fix adds 2 lines and the proof test 5.
    assert run(FakeCrew(), {"max_changed_lines": 6})["outcome"] == "report"
    assert run(FakeCrew(), {"max_changed_lines": 7})["outcome"] == "pull_request"


def test_detectives_claim_is_not_proof(run):
    crew = FakeCrew(proof=CheckResult(passed=False, details="the test passed"))
    result = run(crew)
    assert result["outcome"] == "report"
    assert crew.calls == ["detective", "confirm"]
    assert result["investigation"].proof_test is None
    assert "the test passed" in result["investigation"].notes


@pytest.mark.parametrize("path", ["src/stats.py", "src/helper.py", "conftest.py", "../test_x.py"])
def test_proof_must_be_a_new_test_file(run, path):
    crew = FakeCrew(proof_test=FileEdit(path=path, new_text="x"))
    assert run(crew)["outcome"] == "report"
    assert crew.calls == ["detective"]


def test_unproven_bug_can_become_a_draft_but_never_a_normal_pr(run):
    draft = {"unproven_fix": "draft_pr"}
    result = run(FakeCrew(proof=FAILED), draft)
    assert result["outcome"] == "draft_pull_request"
    crew = FakeCrew(diagnosis=None, proof_test=None)
    assert run(crew, draft)["outcome"] == "report"
    assert crew.calls == ["detective"]


@pytest.mark.parametrize("down", ["detective", "confirm", "planner", "coder", "tester", "critic"])
def test_service_failure_ends_in_a_report_that_keeps_the_findings(run, down):
    result = run(FakeCrew(down=down))
    assert result["outcome"] == "report"
    assert "no answer" in result["reason"]
    assert ("investigation" in result) == (down not in ("detective", "confirm"))


def test_plan_approval_pauses_and_resumes(run):
    settings = {"require_plan_approval": True}
    first = FakeCrew()
    paused = run(first, settings)
    assert paused["outcome"] == "awaiting_plan_approval"
    assert "coder" not in first.calls

    approved = ApprovedPlan(paused["investigation"], paused["proven"], paused["plan"])
    second = FakeCrew()
    assert run(second, settings, approved=approved)["outcome"] == "pull_request"
    assert second.calls == ["coder", "tester", "critic"]

    third = FakeCrew(tests=[FAILED])  # A changed plan needs a new approval.
    assert run(third, settings, approved=approved)["outcome"] == "awaiting_plan_approval"
    assert third.calls == ["coder", "tester", "coder", "tester", "planner"]


def test_proof_without_diagnosis_is_invalid():
    with pytest.raises(ValueError):
        Investigation(notes="x", proof_test=FileEdit(path="tests/test_x.py", new_text="x"))


def test_demo_command(capsys):
    assert main(["demo"]) == 0
    output = capsys.readouterr().out
    assert "no AI model is used" in output
    assert "new plan ready" in output
    assert "Outcome: pull_request" in output


REQUEST = DEMO_ISSUE.model_copy(update={"request": "return 0 for an empty list"})


class Correcting(FakeCrew):
    """The Detective sees the result of its test and hands in other ones."""

    def __init__(self, *corrections, results, **options):
        super().__init__(**options)
        self.corrections, self.results = list(corrections), list(results)

    def confirm_bug(self, proof_test):
        self._call("confirm")
        return self.results.pop(0)

    def read_amounts(self, issue, investigation):
        return Reply([])

    def check_proof(self, issue, investigation, result):
        self._call("check")
        code = self.corrections.pop(0) if self.corrections else None
        proof = investigation.proof_test
        return Reply(code and proof.model_copy(update={"new_text": code}), 5)


@pytest.mark.parametrize(
    ("corrections", "results", "proven", "last"),
    [
        ([], [OK], True, None),
        (["better"], [OK, OK], True, "better"),
        (["better"], [FAILED, OK], True, "better"),
        (["worse"], [OK, FAILED], False, None),
        (["one", "two", "three"], [OK, OK, OK], True, "two"),
    ],
)
def test_wrong_proof_tests_are_corrected_before_they_are_locked(
    tmp_path, corrections, results, proven, last
):
    repo = create_demo_repo(tmp_path)
    crew = Correcting(*corrections, results=results, decision="change_behaviour")
    state = run_crew(REQUEST, repo, crew, crew, Settings())
    assert state["proven"] is proven and not crew.results
    if last:
        assert state["investigation"].proof_test.new_text == last


def test_a_reported_bug_is_handled_as_before(run):
    crew = Correcting("better", results=[OK])
    assert run(crew)["proven"] and "check" not in crew.calls


class Planning(Correcting):
    """Remembers for which test each plan was made, and can fail at the first one."""

    def __init__(self, *corrections, fail_first=False, **options):
        super().__init__(*corrections, **options)
        self.planned_for, self.fail_first = [], fail_first

    def plan(self, issue, investigation, memory):
        self.planned_for.append(investigation.proof_test.new_text)
        if self.fail_first and len(self.planned_for) == 1:
            raise ServiceError("no answer")
        return super().plan(issue, investigation, memory)


def test_the_plan_is_made_while_the_test_is_checked(tmp_path):
    repo = create_demo_repo(tmp_path)
    crew = Planning(results=[OK], decision="change_behaviour")
    state = run_crew(REQUEST, repo, crew, crew, Settings())
    assert state["outcome"] == "pull_request" and len(crew.planned_for) == 1
    assert [step.agent for step in state["steps"]][:3] == ["detective", "planner", "coder"]


def test_a_plan_for_a_wrong_test_is_not_used(tmp_path):
    repo = create_demo_repo(tmp_path)
    crew = Planning("better", results=[OK, OK], decision="change_behaviour")
    assert run_crew(REQUEST, repo, crew, crew, Settings())["outcome"] == "pull_request"
    # The first plan is made at the same time. It may be noted down last or after the run.
    assert crew.planned_for.count("better") == 1


def test_a_failed_early_plan_is_made_again(tmp_path):
    repo = create_demo_repo(tmp_path)
    crew = Planning(results=[OK], fail_first=True, decision="change_behaviour")
    assert run_crew(REQUEST, repo, crew, crew, Settings())["outcome"] == "pull_request"
    assert len(crew.planned_for) == 2


def test_stages_are_reported(tmp_path):
    repo, stages = create_demo_repo(tmp_path), []
    crew = Correcting(results=[OK], decision="change_behaviour")
    run_crew(REQUEST, repo, crew, crew, Settings(), on_stage=stages.append)
    assert stages == ["try_test", "read_amounts", "check_test"]


LIMIT = Amount(asked="7.50", known="5.00", known_in_code="500")


class Pricing(Correcting):
    """Writes one price after the other into the code."""

    def __init__(self, *prices, amounts=(LIMIT,), **options):
        super().__init__(results=[OK], decision="change_behaviour", **options)
        self.prices, self.amounts, self.seen, self.hold = list(prices), amounts, [], None

    def read_amounts(self, issue, investigation):
        if self.hold:
            self.hold.wait(5)
        self._call("amounts")
        return Reply(list(self.amounts), 9)

    def check_proof(self, issue, investigation, result):
        self.seen.append(investigation.amounts)
        return super().check_proof(issue, investigation, result)

    def write_patch(self, issue, investigation, plan, memory):
        reply = super().write_patch(issue, investigation, plan, memory)
        self.seen.append(investigation.amounts)
        edit = FileEdit(path="src/price.py", new_text=f"FEE = {self.prices.pop(0)}\n")
        return replace(reply, value=reply.value.model_copy(update={"edits": [edit]}))


PRICE = DEMO_ISSUE.model_copy(update={"request": "shipping should cost 7.50"})


def price(tmp_path, crew, issue=PRICE, **settings):
    return run_crew(issue, create_demo_repo(tmp_path), crew, crew, Settings(**settings))


def test_an_amount_in_the_wrong_unit_is_corrected(tmp_path):
    crew = Pricing(75, 750, tests=[OK])
    state = price(tmp_path, crew)
    assert state["outcome"] == "pull_request" and crew.calls.count("tester") == 1
    assert crew.seen == [[LIMIT]] * 3  # Known before the proof test is checked.
    (failed,) = state["failures"]
    assert failed.source == "rules" and "the change writes 75" in failed.details
    assert [item.result for item in state["amounts"]] == ["right"]
    assert state["steps"][0].tokens >= 9


def test_an_amount_that_stays_wrong_changes_nothing(tmp_path):
    crew = Pricing(75, 75, 75, tests=[OK])
    state = price(tmp_path, crew)
    assert state["outcome"] == "report" and "tester" not in crew.calls


def test_an_unclear_amount_does_not_stop_the_change(tmp_path):
    state = price(tmp_path, Pricing(720, tests=[OK]))
    assert state["outcome"] == "pull_request"
    assert [item.result for item in state["amounts"]] == ["unknown"]


def test_requests_without_numbers_cost_nothing_more(tmp_path):
    crew = Pricing(75, tests=[OK])
    words = PRICE.model_copy(update={"request": "make shipping cheaper"})
    assert price(tmp_path, crew, words)["outcome"] == "pull_request" and "amounts" not in crew.calls


def test_the_run_goes_on_without_the_amounts(tmp_path):
    crew = Pricing(75, tests=[OK], down="amounts")
    state = price(tmp_path, crew)
    assert state["outcome"] == "pull_request" and state["investigation"].amounts is None


def test_late_amounts_still_reach_the_coder(tmp_path, monkeypatch):
    monkeypatch.setattr("fixcrew.crew.AMOUNTS_WAIT", 0.01)
    crew = Pricing(75, 750, tests=[OK])
    crew.hold = threading.Event()
    check = crew.check_proof

    def slow_check(*arguments):
        crew.hold.set()
        time.sleep(0.2)
        return check(*arguments)

    crew.check_proof = slow_check
    state = price(tmp_path, crew)
    assert crew.seen[0] is None and crew.seen[-1] == [LIMIT]
    assert [item.result for item in state["amounts"]] == ["right"]


def test_tokens_of_an_unused_plan_are_counted(tmp_path):
    class Costly(Planning):
        def plan(self, *arguments):
            return replace(super().plan(*arguments), tokens=1000)

        def check_proof(self, *arguments):
            while not self.planned_for:
                time.sleep(0.01)
            time.sleep(0.05)
            return super().check_proof(*arguments)

    repo = create_demo_repo(tmp_path)
    crew = Costly("better", results=[OK, OK], decision="change_behaviour")
    state = run_crew(REQUEST, repo, crew, crew, Settings())
    assert next(s.tokens for s in state["steps"] if s.agent == "planner") == 2000


BROKEN = CheckResult(passed=False, details="1 broken", broken=["tests/test_old.py::test_old"])
CONFLICT = Conflict(
    notes="test_old expects 5", places=[CodeRef(path="tests/test_old.py", start_line=1, end_line=2)]
)


class Judging(Correcting):
    """The Detective says whether a broken test is in the way."""

    def __init__(self, *answers, **options):
        super().__init__(results=[OK], **options)
        self.answers = list(answers)

    def test_in_the_way(self, issue, investigation, edits, tests):
        self._call("judge")
        return Reply(self.answers.pop(0), 7)


def test_a_test_in_the_way_is_asked_about_at_once(tmp_path):
    repo = create_demo_repo(tmp_path)
    crew = Judging(CONFLICT, tests=[BROKEN], decision="change_behaviour")
    state = run_crew(REQUEST, repo, crew, crew, Settings())
    assert (state["outcome"], state["reason"]) == ("question", "tests_must_change")
    assert crew.calls.count("coder") == 1 and "critic" not in crew.calls
    found = state["investigation"]
    assert found.notes == "test_old expects 5" and found.places == CONFLICT.places
    assert (state["steps"][-1].result, state["steps"][-1].tokens) == (
        "an existing test is in the way", 7,
    )  # fmt: skip


def test_a_mistake_of_the_coder_is_tried_again(tmp_path):
    repo = create_demo_repo(tmp_path)
    crew = Judging(None, tests=[BROKEN, OK], decision="change_behaviour")
    assert run_crew(REQUEST, repo, crew, crew, Settings())["outcome"] == "pull_request"
    assert crew.calls.count("coder") == 2 and crew.calls.count("judge") == 1


def test_without_an_answer_the_crew_goes_on(tmp_path):
    repo = create_demo_repo(tmp_path)
    crew = Judging(tests=[BROKEN, OK], down="judge", decision="change_behaviour")
    assert run_crew(REQUEST, repo, crew, crew, Settings())["outcome"] == "pull_request"


@pytest.mark.parametrize(
    ("tests", "decision", "allowed"),
    [
        ([FAILED, OK], "change_behaviour", False),  # The new test itself does not pass yet.
        ([BROKEN, OK], "fix_bug", False),
        ([BROKEN, OK], "keep_behaviour", False),
        ([BROKEN, OK], "change_behaviour", True),
    ],
)
def test_other_failures_are_not_judged(tmp_path, tests, decision, allowed):
    repo = create_demo_repo(tmp_path)
    crew = Judging(tests=tests, decision=decision)
    run_crew(REQUEST, repo, crew, crew, Settings(), may_edit_tests=allowed)
    assert "judge" not in crew.calls and crew.calls.count("coder") == 2


ALLOWED = REQUEST.model_copy(update={"may_change_tests": True})
OLD_NAMES = [f"tests/test_old.py::tests.test_old::{name}" for name in ("test_sum", "test_other")]
OLD_FILE = "def test_sum():\n    assert 1 == 1\n\n\ndef test_other():\n    assert 2 == 2\n"
NEW_FILE = OLD_FILE.replace("1 == 1", "3 == 3")


class Adapting(Judging):
    """Adapts old tests. Each entry of `changes` is the new text of the file, or a ChangedTests."""

    def __init__(self, *answers, changes=(), **options):
        super().__init__(*answers, **options)
        self.changes, self.wanted, self.complaints, self.ran = list(changes), [], [], []

    def change_tests(self, issue, investigation, edits, tests, result, complaint):
        self._call("adapt")
        self.wanted.append(tests)
        self.complaints.append(complaint)
        change = self._next(self.changes)
        if isinstance(change, str):
            edit = FileEdit(path="tests/test_old.py", new_text=change)
            change = ChangedTests(edits=[edit], reasoning="r")
        return Reply(change, 3)

    def run_tests(self, proof_test, edits, **options):
        self.ran.append(([edit.path for edit in edits], options))
        return super().run_tests(proof_test, edits, **options)


def broken(*names):
    return CheckResult(passed=False, details="broken", broken=list(names))


def in_way(*names):
    return CONFLICT.model_copy(update={"tests": list(names)})


@pytest.fixture
def old(tmp_path):
    repo = create_demo_repo(tmp_path)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests/test_old.py").write_text(OLD_FILE)
    return repo


def go(repo, crew, issue=ALLOWED, **settings):
    return run_crew(issue, repo, crew, crew, Settings(**settings))


def test_a_test_in_the_way_is_adapted(old):
    crew = Adapting(
        in_way(OLD_NAMES[0]), changes=[NEW_FILE], tests=[broken(OLD_NAMES[0]), OK],
        decision="change_behaviour",
    )  # fmt: skip
    state = go(old, crew)
    assert state["outcome"] == "pull_request" and crew.wanted == [[OLD_NAMES[0]]]
    assert crew.ran[-1] == (
        ["src/stats.py", "tests/test_old.py"], {"must_pass": [OLD_NAMES[0]], "deleted": []},
    )  # fmt: skip
    assert [edit.path for edit in state["patch"].edits] == ["src/stats.py"]
    assert [edit.path for edit in crew.reviewed[0][2]] == ["src/stats.py", "tests/test_old.py"]
    assert (old / "tests/test_old.py").read_text() == OLD_FILE


def test_a_test_that_the_coder_broke_by_mistake_is_not_adapted(old):
    crew = Adapting(
        in_way(OLD_NAMES[0]), in_way(OLD_NAMES[0]), changes=[NEW_FILE],
        tests=[broken(*OLD_NAMES), broken(OLD_NAMES[0]), OK], decision="change_behaviour",
    )  # fmt: skip
    state = go(old, crew)
    assert state["outcome"] == "pull_request" and crew.calls.count("coder") == 2
    assert crew.wanted == [[OLD_NAMES[0]]]
    assert "ignore them" in crew.memories[1].last.details


@pytest.mark.parametrize(
    ("bad", "complaint"),
    [
        (OLD_FILE.replace("2 == 2", "3 == 3"), "nothing else in the file"),
        (OLD_FILE.replace("assert 1 == 1", "pass"), "does not check anything"),
        (
            ChangedTests(
                edits=[FileEdit(path="tests/test_more.py", new_text="x = 1\n")], reasoning="r"
            ),
            "may not be changed now",
        ),
        (
            ChangedTests(edits=[FileEdit(path="src/stats.py", new_text="x = 1\n")], reasoning="r"),
            "may not be changed now",
        ),
    ],
)
def test_code_refuses_other_changes_whatever_the_model_says(old, bad, complaint):
    crew = Adapting(
        in_way(OLD_NAMES[0]), changes=[bad, NEW_FILE], tests=[broken(OLD_NAMES[0]), OK],
        decision="change_behaviour",
    )  # fmt: skip
    assert go(old, crew)["outcome"] == "pull_request"
    assert complaint in crew.complaints[1] and len(crew.ran) == 2


def renamed(text, **names):
    edit = FileEdit(path="tests/test_old.py", new_text=text)
    start = "tests/test_old.py::tests.test_old::"
    names = {start + old: start + new for old, new in names.items()}
    return ChangedTests(edits=[edit], renamed=names, reasoning="r")


def test_a_renamed_test_must_pass_under_its_new_name(old):
    good = renamed(NEW_FILE.replace("test_sum", "test_total"), test_sum="test_total")
    crew = Adapting(
        in_way(OLD_NAMES[0]), changes=[good], tests=[broken(OLD_NAMES[0]), OK],
        decision="change_behaviour",
    )  # fmt: skip
    assert go(old, crew)["outcome"] == "pull_request"
    new = OLD_NAMES[0].replace("test_sum", "test_total")
    assert crew.ran[-1][1] == {"must_pass": [new], "deleted": [OLD_NAMES[0]]}


@pytest.mark.parametrize(
    ("bad", "complaint"),
    [
        (renamed(NEW_FILE.replace("test_sum", "test_total")), "added or renamed"),
        (
            renamed(NEW_FILE.replace("test_other", "test_more"), test_other="test_more"),
            "may not get a new name",
        ),
        (renamed(NEW_FILE, test_sum="test_total"), "cannot tell"),
        (
            renamed(
                NEW_FILE.replace("test_sum", "test_total").replace("2 == 2", "3 == 3"),
                test_sum="test_total",
            ),
            "nothing else in the file",
        ),
    ],
)
def test_a_new_name_hides_no_other_change(old, bad, complaint):
    crew = Adapting(
        in_way(OLD_NAMES[0]), changes=[bad, NEW_FILE], tests=[broken(OLD_NAMES[0]), OK],
        decision="change_behaviour",
    )  # fmt: skip
    assert go(old, crew)["outcome"] == "pull_request"
    assert complaint in crew.complaints[1]


def test_tests_that_cannot_be_adapted_end_without_a_change(old):
    crew = Adapting(
        *[in_way(OLD_NAMES[0])] * 3, changes=["nonsense ("], tests=[broken(OLD_NAMES[0])],
        decision="change_behaviour",
    )  # fmt: skip
    state = go(old, crew)
    assert state["outcome"] == "report" and state["changed_tests"] is None
    assert "could not be adapted" in state["failures"][-1].details


def test_a_renamed_function_also_adapts_its_tests(old):
    crew = Adapting(
        in_way(OLD_NAMES[0]), changes=[NEW_FILE], tests=[broken(OLD_NAMES[0]), OK],
        decision="keep_behaviour", proof_test=None,
    )  # fmt: skip
    assert go(old, crew)["outcome"] == "pull_request"


def test_only_outdated_tests_need_no_coder(old):
    crew = Adapting(
        changes=[NEW_FILE], tests=[OK], decision="only_tests", proof_test=None,
        outdated=[OLD_NAMES[0]],
    )  # fmt: skip
    state = go(old, crew)
    assert state["outcome"] == "pull_request" and state["patch"].edits == []
    assert not {"planner", "coder", "judge"} & set(crew.calls) and "critic" in crew.calls
    rejecting = Adapting(
        changes=[NEW_FILE], tests=[OK], reviews=[FAILED], decision="only_tests", proof_test=None,
        outdated=[OLD_NAMES[0]],
    )  # fmt: skip
    state = go(old, rejecting)
    assert (state["outcome"], state["reason"]) == ("report", "The tests could not be corrected")


def test_a_rejected_change_of_tests_is_explained_to_the_next_try(old):
    crew = Adapting(
        *[in_way(OLD_NAMES[0])] * 2, changes=[NEW_FILE],
        tests=[broken(OLD_NAMES[0]), OK, broken(OLD_NAMES[0]), OK], reviews=[FAILED, OK],
        decision="change_behaviour",
    )  # fmt: skip
    assert go(old, crew)["outcome"] == "pull_request"
    assert crew.complaints == ["", FAILED.details]


def test_the_limits_count_code_and_tests_together(old):
    crew = Adapting(
        *[in_way(OLD_NAMES[0])] * 3, changes=[NEW_FILE], tests=[broken(OLD_NAMES[0])],
        decision="change_behaviour",
    )  # fmt: skip
    assert go(old, crew, max_files=2)["outcome"] == "report"
    assert "the limit is 2" in crew.complaints[1]
