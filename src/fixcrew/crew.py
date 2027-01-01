"""The fix workflow: a fixed LangGraph graph whose routes are decided by code, not by a model."""

import operator
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from fixcrew.amounts import Checked, check_amounts, complaint, has_numbers
from fixcrew.config import Settings
from fixcrew.models import (
    Amount,
    ChangedTests,
    CheckResult,
    CoderMemory,
    FailedAttempt,
    FileEdit,
    FixExplanation,
    Investigation,
    Issue,
    Patch,
    Plan,
)
from fixcrew.patching import PatchError, describe_edits
from fixcrew.ports import Agents, Reply, Sandbox, ServiceError
from fixcrew.rules import check_patch, is_test_file
from fixcrew.testedits import (
    locate,
    not_found,
    own_name,
    problem_with,
    rename_test,
    same_tests,
)

Outcome = Literal[
    "pull_request", "draft_pull_request", "awaiting_plan_approval", "question", "report"
]
# The Detective may end a request with a word to the person instead of a change.
MAY_CHANGE = ("fix_bug", "change_behaviour", "keep_behaviour", "only_tests")
NEEDS_NO_PROOF = ("keep_behaviour", "only_tests")

PROOF_CORRECTIONS = 2
AMOUNTS_WAIT = 90  # Seconds that the check of the proof test waits for the amounts.
TEST_TRIES = 3  # Tries to adapt the existing tests to one attempt of the Coder.
REPLAN_AFTER = 2  # Failed attempts before the Planner gets one chance to change the plan.


@dataclass(frozen=True)
class Step:
    """One line of the run log."""

    agent: str
    result: str
    tokens: int
    seconds: float


@dataclass(frozen=True)
class ApprovedPlan:
    """What a human approved, used to continue a run that stopped after planning."""

    investigation: Investigation
    proven: bool
    plan: Plan


class CrewState(TypedDict, total=False):
    issue: Issue
    investigation: Investigation
    proven: bool
    plan: Plan
    replanned: bool
    patch: Patch
    amounts: list[Checked]  # Amounts of the request, compared with the last patch.
    changed_tests: ChangedTests | None  # Only if a person allowed it for this run.
    tests: CheckResult
    kept: int  # Old behaviours that were tested before and after the final patch.
    passed: bool
    attempts: int
    failures: Annotated[list[FailedAttempt], operator.add]
    steps: Annotated[list[Step], operator.add]
    tokens: Annotated[int, operator.add]
    error: str
    outcome: Outcome
    reason: str


def _proof_problems(repo: Path, proof: FileEdit, settings: Settings) -> list[str]:
    try:
        changes = describe_edits(repo, [proof])
    except PatchError as error:
        return [str(error)]
    problems = check_patch(changes, settings)
    if any(change.status != "added" for change in changes) or not is_test_file(proof.path):
        problems.append(f"{proof.path}: the proof must be a new test file")
    return problems


def _patch_problems(
    repo: Path, patch: Patch, proof: FileEdit | None, settings: Settings, may_edit_tests: bool
) -> list[str]:
    try:
        changes = describe_edits(repo, patch.edits)
        if not changes:
            return ["The patch does not change any file"]
        if proof:
            if any(edit.path.lower() == proof.path.lower() for edit in patch.edits):
                return [f"{proof.path}: the proof test cannot be changed"]
            changes += describe_edits(repo, [proof])  # New tests count towards the size limits.
    except PatchError as error:
        return [str(error)]
    return check_patch(changes, settings, may_edit_tests=may_edit_tests)


def _checked_amounts(repo: Path, patch: Patch, amounts: list[Amount]) -> list[Checked]:
    files = []
    for edit in patch.edits:
        file = repo / edit.path
        if not is_test_file(edit.path):
            before = file.read_bytes().decode("utf-8", "replace") if file.is_file() else ""
            files.append((edit.path, before, edit.new_text or ""))
    return check_amounts(amounts, files)


def _with_old_names(edit: FileEdit, before: str, renamed: dict[str, str]) -> FileEdit:
    """Undo the declared new names, so that the edit can be compared with the old file."""
    text = edit.new_text
    for old, new in renamed.items():
        (path, test), (_, now) = locate(old), locate(new)
        if path == edit.path and text is not None:
            text, _ = rename_test(path, text, now, own_name(path, before, test))
    return edit.model_copy(update={"new_text": text})


def _test_problems(
    repo: Path, patch: Patch, proof: FileEdit | None, settings: Settings,
    changed: ChangedTests, allowed: list[str],
) -> list[str]:  # fmt: skip
    """What a change of existing tests does that nobody allowed."""
    names: dict[str, set[str]] = {}
    for path, test in map(locate, allowed):
        names.setdefault(path, set()).add(test)
    deleted: dict[str, set[str]] = {}
    for path, test in map(locate, changed.deleted):
        deleted.setdefault(path, set()).add(test)
    if others := {edit.path for edit in changed.edits} - set(names):
        return [f"{path}: this file may not be changed now" for path in sorted(others)]
    may = {locate(name) for name in allowed} - set(map(locate, changed.deleted))
    if others := [name for name in changed.renamed if locate(name) not in may]:
        return [f"{name}: this test may not get a new name" for name in others]
    everything = patch.model_copy(update={"edits": [*patch.edits, *changed.edits]})
    problems = _patch_problems(repo, everything, proof, settings, True)
    if problems:
        return problems
    for edit in changed.edits:
        before = (repo / edit.path).read_bytes().decode("utf-8")
        try:
            edit = _with_old_names(edit, before, changed.renamed)
        except ValueError as error:
            problems.append(f"{edit.path}: {error}")
            continue
        gone = deleted.pop(edit.path, set())
        problems.append(problem_with(edit, before, names[edit.path], gone))
    problems += [f"{path}: nothing was deleted there" for path in deleted]
    return [problem for problem in problems if problem]


def run_crew(
    issue: Issue,
    repo: Path,
    agents: Agents,
    sandbox: Sandbox,
    settings: Settings,
    *,
    approved: ApprovedPlan | None = None,
    may_edit_tests: bool = False,
    on_start: Callable[[str], None] = lambda agent: None,
    on_step: Callable[[Step], None] = lambda step: None,
    on_stage: Callable[[str], None] = lambda stage: None,
    clock: Callable[[], float] = time.monotonic,
) -> CrewState:
    """Run the crew on one issue.

    Never writes to the repo, merges or publishes: it only returns an outcome.
    """
    started = clock()
    helper = ThreadPoolExecutor(2)
    early: list[Future[Reply[Plan]]] = []
    unused: list[Future[Reply[Plan]]] = []
    reading: list[Future[Reply[list[Amount]]]] = []

    def log(agent: str, result: str, tokens: int, since: float) -> dict[str, Any]:
        step = Step(agent, result, tokens, clock() - since)
        on_step(step)
        return {"steps": [step], "tokens": tokens}

    def failure(state: CrewState, source: str, details: str, patch: Patch) -> FailedAttempt:
        number = state.get("attempts", 0) + (source == "rules")
        return FailedAttempt(number=number, source=source, details=details, edits=patch.edits)

    def memory(state: CrewState) -> CoderMemory:
        return CoderMemory.from_failures(state.get("failures", []))

    def confirm(proof: FileEdit) -> CheckResult:
        if problems := _proof_problems(repo, proof, settings):
            return CheckResult(passed=False, details="; ".join(problems))
        on_stage("try_test")
        return sandbox.confirm_bug(proof)

    def with_amounts(found: Investigation, wait: float) -> tuple[Investigation, int]:
        """Add the amounts of the request once they are there. Without them the run goes on, and
        the person is told that nobody has checked the units."""
        if not reading or not (wait or reading[0].done()):
            return found, 0
        try:
            reply = reading[0].result(timeout=wait)
        except TimeoutError:
            return found, 0  # The Coder looks once more.
        except ServiceError:
            reading.clear()
            return found, 0
        reading.clear()
        return found.model_copy(update={"amounts": reply.value}), reply.tokens

    def detective(state: CrewState) -> dict[str, Any]:
        since = clock()
        reply = agents.investigate(state["issue"])
        found, tokens = reply.value, reply.tokens
        proven, result = False, "bug not proven"
        if found.decision not in MAY_CHANGE:
            result = found.decision.replace("_", " ")
        elif found.decision == "keep_behaviour":
            result = "behaviour stays the same"
        elif found.decision == "only_tests":
            result = "only tests have to change"
        if found.proof_test:
            issue = state["issue"]
            if has_numbers(issue.subject or issue.request):
                reading.append(helper.submit(agents.read_amounts, issue, found))
                found = found.model_copy(update={"amounts": None})
            check = confirm(found.proof_test)
            if state["issue"].request and check.passed:
                # Most tests are right, so the Planner need not wait for the check.
                early.append(helper.submit(agents.plan, state["issue"], found, CoderMemory()))
            if reading:
                on_stage("read_amounts")
                found, used = with_amounts(found, AMOUNTS_WAIT)
                tokens += used
            # Later nobody may change this test, so a mistake in it must be found now.
            for _ in range(PROOF_CORRECTIONS if state["issue"].request else 0):
                on_stage("check_test")
                checked = agents.check_proof(state["issue"], found, check)
                tokens += checked.tokens
                if checked.value is None:
                    break
                unused.extend(early)  # That plan was made for the wrong test.
                early.clear()
                found = found.model_copy(update={"proof_test": checked.value})
                check = confirm(checked.value)
            proven = check.passed
            if proven:
                result = "test fails as expected" if state["issue"].request else "bug proven"
            else:
                # Drop the test: it shows nothing and must not end up in a pull request.
                notes = f"{found.notes}\nThe proof test was not accepted: {check.details}"
                found = found.model_copy(update={"proof_test": None, "notes": notes})
        no_code = {}
        if found.decision == "only_tests":  # Then there is no work for the Planner and the Coder.
            why = FixExplanation(reasoning=found.notes, pros=[], cons=[])
            no_code = {"patch": Patch(edits=[], explanation=why), "attempts": 1}
        return {
            "investigation": found,
            "proven": proven,
            **no_code,
            **log("detective", result, tokens, since),
        }

    def planner(state: CrewState) -> dict[str, Any]:
        since = clock()
        again = bool(state.get("failures"))
        reply = None
        if early and not again:
            try:
                reply = early.pop().result()
            except ServiceError:
                pass  # Ask once more, now that it is the Planner's turn.
        if reply is None:
            reply = agents.plan(state["issue"], state["investigation"], memory(state))
        done = [plan for plan in unused if plan.done() and not plan.exception()]
        unused.clear()
        reply = Reply(reply.value, reply.tokens + sum(plan.result().tokens for plan in done))
        return {
            "plan": reply.value,
            "replanned": again,
            **log("planner", "new plan ready" if again else "plan ready", reply.tokens, since),
        }

    def coder(state: CrewState) -> dict[str, Any]:
        since = clock()
        attempt = state.get("attempts", 0) + 1
        found, used = with_amounts(state["investigation"], 0)
        reply = agents.write_patch(state["issue"], found, state["plan"], memory(state))
        problems = _patch_problems(repo, reply.value, found.proof_test, settings, may_edit_tests)
        result = f"attempt {attempt}: " + ("blocked by the rules" if problems else "patch ready")
        amounts: list[Checked] = []
        if not problems:
            amounts = _checked_amounts(repo, reply.value, found.amounts or [])
            problems = [complaint(item) for item in amounts if item.result == "wrong_unit"]
            if problems:
                result = f"attempt {attempt}: an amount has the wrong unit"
        return {
            "investigation": found,
            "amounts": amounts,
            "patch": reply.value,
            "attempts": attempt,
            "passed": not problems,
            "failures": [failure(state, "rules", "; ".join(problems), reply.value)]
            if problems
            else [],
            **log("coder", result, reply.tokens + used, since),
        }

    def change_tests(
        state: CrewState, names: list[str], check: CheckResult
    ) -> tuple[ChangedTests | None, CheckResult, int]:
        """Adapt the tests that are in the way. Code makes sure that no others are touched."""
        on_stage("change_tests")
        issue, found, patch, tokens = state["issue"], state["investigation"], state["patch"], 0
        failures = state.get("failures", [])
        rejected = failures and failures[-1].source == "review"
        complaint = failures[-1].details if rejected else ""
        for _ in range(TEST_TRIES):
            reply = agents.change_tests(issue, found, patch.edits, names, check.details, complaint)
            tokens, changed = tokens + reply.tokens, reply.value
            if problems := _test_problems(repo, patch, found.proof_test, settings, changed, names):
                complaint = "; ".join(problems)
                continue
            gone = {locate(name) for name in (*changed.deleted, *changed.renamed)}
            stay = [name for name in names if locate(name) not in gone]
            result = sandbox.run_tests(
                found.proof_test,
                [*patch.edits, *changed.edits],
                must_pass=[*found.must_pass, *stay, *changed.renamed.values()],
                deleted=[*changed.deleted, *changed.renamed],
            )
            if result.passed:
                return changed, result, tokens
            complaint = result.details
        details = f"The existing tests could not be adapted:\n{complaint}"
        return None, CheckResult(passed=False, details=details), tokens

    def tester(state: CrewState) -> dict[str, Any]:
        since = clock()
        patch = state["patch"]
        issue, found, tokens = state["issue"], state["investigation"], 0
        allowed = issue.may_change_tests
        check = sandbox.run_tests(found.proof_test, patch.edits, must_pass=found.must_pass)
        result = "tests passed" if check.passed else "tests failed"
        to_change = found.outdated if check.passed or check.broken else []
        # `broken` means that the new test passes. If an old one must change, no attempt can help.
        judged = found.decision == "change_behaviour" or (issue.request and allowed)
        if check.broken and judged and not may_edit_tests:
            on_stage("in_the_way")
            try:
                reply = agents.test_in_the_way(issue, found, patch.edits, check)
            except ServiceError:
                reply = Reply(None)  # Then go on as after any failed attempt.
            tokens = reply.tokens
            in_the_way = reply.value.tests if reply.value else []
            places = {locate(name) for name in in_the_way}
            mistakes = [name for name in check.broken if locate(name) not in places]
            if reply.value and not allowed:
                result = "an existing test is in the way"
                asks = {"notes": reply.value.notes, "places": reply.value.places}
                found = found.model_copy(update={"decision": "tests_must_change", **asks})
            to_change = [] if mistakes else [*to_change, *in_the_way]
            if mistakes and in_the_way:
                # Otherwise the Coder would try to please tests that cannot stay as they are.
                note = f"Somebody else adapts these later, ignore them: {', '.join(in_the_way)}"
                check = check.model_copy(update={"details": f"{note}\n{check.details}"})
            if reply.value and allowed and not mistakes and not_found(repo, in_the_way):
                asks = {"notes": reply.value.notes, "places": reply.value.places}
                found = found.model_copy(update=asks)
        changed = None
        if allowed and not_found(repo, to_change):
            # Nobody could check that only these tests change, so a person has to do it.
            result = "the tests cannot be told apart from the rest of their file"
            found = found.model_copy(update={"decision": "tests_must_change"})
            check = check.model_copy(update={"passed": False})
        elif allowed and to_change:
            changed, check, used = change_tests(state, same_tests(to_change), check)
            tokens += used
            result = "tests adapted and passed" if check.passed else "tests could not be adapted"
        return {
            "investigation": found,
            "changed_tests": changed,
            "tests": check,
            "passed": check.passed,
            "failures": [] if check.passed else [failure(state, "tests", check.details, patch)],
            **log("tester", result, tokens, since),
        }

    def critic(state: CrewState) -> dict[str, Any]:
        since = clock()
        patch = state["patch"]
        changed = state.get("changed_tests")
        edits = [*patch.edits, *(changed.edits if changed else [])]
        reply = agents.review(state["issue"], state["investigation"], edits, state["tests"])
        passed, details, kept = reply.value.passed, reply.value.details, 0
        result = "approved" if passed else "rejected"
        test = reply.value.old_behaviour_test
        if passed and test:
            on_stage("compare")
            compared = sandbox.compare(test, edits)
            kept = compared.kept
            if compared.broken:
                passed, result = False, "old behaviour is broken"
                names = "\n".join(compared.broken[:20])
                details = (
                    f"The bug is fixed, but these tests passed before the change and fail now:\n"
                    f"{names}\nKeep this behaviour. The tests:\n{(test.new_text or '')[:4000]}\n"
                    f"{compared.details[-3000:]}"
                )
        return {
            "passed": passed,
            "kept": kept,
            "failures": [] if passed else [failure(state, "review", details, patch)],
            **log("critic", result, reply.tokens, since),
        }

    def guarded(node: Callable[[CrewState], dict[str, Any]]) -> Callable[[CrewState], dict]:
        """End the run with a report, keeping what was found, if a service is down."""

        def run(state: CrewState) -> dict[str, Any]:
            since = clock()
            on_start(node.__name__)
            try:
                return node(state)
            except ServiceError as error:
                return {
                    "error": f"{node.__name__.capitalize()} stopped: {error}",
                    **log(node.__name__, "service unavailable", 0, since),
                }

        return run

    def limit_reached(state: CrewState) -> str | None:
        if state.get("tokens", 0) >= settings.max_tokens_per_run:
            return "Token limit reached"
        if clock() - started >= settings.max_minutes_per_run * 60:
            return "Time limit reached"
        return None

    def must_stop(state: CrewState) -> bool:
        return "error" in state or limit_reached(state) is not None

    def after_detective(state: CrewState) -> str:
        if must_stop(state):
            return "finish"
        found = state["investigation"]
        may_continue = (
            state["proven"]
            or (found.decision == "keep_behaviour" and found.diagnosis is not None)
            or (
                found.decision == "fix_bug"
                and settings.unproven_fix == "draft_pr"
                and found.diagnosis is not None
            )
        )
        if found.decision == "only_tests":
            return "tester" if found.diagnosis and found.outdated else "finish"
        return "planner" if may_continue else "finish"

    def after_planner(state: CrewState) -> str:
        # A changed plan needs approval too, not only the first one.
        # A request for a pull request is the instruction of a person, so it does not wait.
        waits = settings.require_plan_approval and not state["issue"].request
        return "finish" if must_stop(state) or waits else "coder"

    def after_check(next_node: str) -> Callable[[CrewState], str]:
        def route(state: CrewState) -> str:
            if must_stop(state) or (state["passed"] and next_node == "finish"):
                return "finish"
            if state["investigation"].decision not in MAY_CHANGE:
                return "finish"
            if state["passed"]:
                return next_node
            if state["investigation"].decision == "only_tests":
                return "finish"  # The Coder has nothing to do here.
            limit = settings.max_attempts
            if limit != "unlimited" and state["attempts"] >= limit:
                return "finish"
            if state["attempts"] >= REPLAN_AFTER and not state.get("replanned"):
                return "planner"
            return "coder"

        return route

    def finish(state: CrewState) -> dict[str, Any]:
        """Turn the final state into an outcome. Only a critic approval leads to a PR."""
        if "error" in state:
            return {"outcome": "report", "reason": state["error"]}
        last_agent = state["steps"][-1].agent
        decision = state["investigation"].decision
        if decision not in MAY_CHANGE:
            return {"outcome": "question", "reason": decision}
        if last_agent == "critic" and state["passed"]:
            if state["proven"] or decision in NEEDS_NO_PROOF:
                return {"outcome": "pull_request", "reason": "Tests passed and critic approved"}
            return {
                "outcome": "draft_pull_request",
                "reason": "The bug was not proven with a test, review with extra care",
            }
        if limit := limit_reached(state):
            return {"outcome": "report", "reason": limit}
        if last_agent == "detective":
            what = "change" if state["issue"].request else "bug"
            return {"outcome": "report", "reason": f"The {what} could not be proven with a test"}
        if last_agent == "planner":
            return {"outcome": "awaiting_plan_approval", "reason": "The plan needs approval"}
        if decision == "only_tests":
            return {"outcome": "report", "reason": "The tests could not be corrected"}
        return {"outcome": "report", "reason": f"No working fix in {state['attempts']} attempts"}

    graph = StateGraph(CrewState)
    for node in (detective, planner, coder, tester, critic):
        graph.add_node(node.__name__, guarded(node))
    graph.add_node("finish", finish)
    retry = ["coder", "planner", "finish"]
    graph.add_conditional_edges(
        START, lambda _: "coder" if approved else "detective", ["coder", "detective"]
    )
    graph.add_conditional_edges("detective", after_detective, ["planner", "tester", "finish"])
    graph.add_conditional_edges("planner", after_planner, ["coder", "finish"])
    graph.add_conditional_edges("coder", after_check("tester"), ["tester", *retry])
    graph.add_conditional_edges("tester", after_check("critic"), ["critic", *retry])
    graph.add_conditional_edges("critic", after_check("finish"), retry)
    graph.add_edge("finish", END)

    start: CrewState = {"issue": issue}
    if approved:
        start |= {
            "investigation": approved.investigation,
            "proven": approved.proven,
            "plan": approved.plan,
        }
    # LangGraph stops after 25 steps by default, which would override the user's attempt limit.
    # Unlimited runs are still bounded by the token and time limits above.
    attempts = settings.max_attempts
    max_steps = 1_000_000_000 if attempts == "unlimited" else 3 * attempts + 10
    try:
        return graph.compile().invoke(start, {"recursion_limit": max_steps})
    finally:
        helper.shutdown(wait=False, cancel_futures=True)
