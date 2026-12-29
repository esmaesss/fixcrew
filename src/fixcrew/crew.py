"""The fix workflow: a fixed LangGraph graph whose routes are decided by code, not by a model."""

import operator
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from fixcrew.config import Settings
from fixcrew.models import (
    CheckResult,
    CoderMemory,
    FailedAttempt,
    FileEdit,
    Investigation,
    Issue,
    Patch,
    Plan,
)
from fixcrew.patching import PatchError, describe_edits
from fixcrew.ports import Agents, Reply, Sandbox, ServiceError
from fixcrew.rules import check_patch, is_test_file

Outcome = Literal[
    "pull_request", "draft_pull_request", "awaiting_plan_approval", "question", "report"
]
# The Detective may end a request with a word to the person instead of a change.
MAY_CHANGE = ("fix_bug", "change_behaviour", "keep_behaviour")

PROOF_CORRECTIONS = 2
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
    helper = ThreadPoolExecutor(1)
    early: list[Future[Reply[Plan]]] = []
    unused: list[Future[Reply[Plan]]] = []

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

    def detective(state: CrewState) -> dict[str, Any]:
        since = clock()
        reply = agents.investigate(state["issue"])
        found, tokens = reply.value, reply.tokens
        proven, result = False, "bug not proven"
        if found.decision not in MAY_CHANGE:
            result = found.decision.replace("_", " ")
        elif found.decision == "keep_behaviour":
            result = "behaviour stays the same"
        if found.proof_test:
            check = confirm(found.proof_test)
            if state["issue"].request and check.passed:
                # Most tests are right, so the Planner need not wait for the check.
                early.append(helper.submit(agents.plan, state["issue"], found, CoderMemory()))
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
        return {
            "investigation": found,
            "proven": proven,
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
        reply = agents.write_patch(
            state["issue"], state["investigation"], state["plan"], memory(state)
        )
        problems = _patch_problems(
            repo, reply.value, state["investigation"].proof_test, settings, may_edit_tests
        )
        result = f"attempt {attempt}: " + ("blocked by the rules" if problems else "patch ready")
        return {
            "patch": reply.value,
            "attempts": attempt,
            "passed": not problems,
            "failures": [failure(state, "rules", "; ".join(problems), reply.value)]
            if problems
            else [],
            **log("coder", result, reply.tokens, since),
        }

    def tester(state: CrewState) -> dict[str, Any]:
        since = clock()
        patch = state["patch"]
        found, tokens = state["investigation"], 0
        check = sandbox.run_tests(found.proof_test, patch.edits)
        result = "tests passed" if check.passed else "tests failed"
        # `broken` means that the new test passes. If an old one must change, no attempt can help.
        if check.broken and found.decision == "change_behaviour" and not may_edit_tests:
            on_stage("in_the_way")
            try:
                reply = agents.test_in_the_way(state["issue"], found, patch.edits, check)
            except ServiceError:
                reply = Reply(None)  # Then go on as after any failed attempt.
            tokens = reply.tokens
            if reply.value:
                result = "an existing test is in the way"
                asks = {"notes": reply.value.notes, "places": reply.value.places}
                found = found.model_copy(update={"decision": "tests_must_change", **asks})
        return {
            "investigation": found,
            "tests": check,
            "passed": check.passed,
            "failures": [] if check.passed else [failure(state, "tests", check.details, patch)],
            **log("tester", result, tokens, since),
        }

    def critic(state: CrewState) -> dict[str, Any]:
        since = clock()
        patch = state["patch"]
        reply = agents.review(state["issue"], state["investigation"], patch.edits, state["tests"])
        passed, details, kept = reply.value.passed, reply.value.details, 0
        result = "approved" if passed else "rejected"
        test = reply.value.old_behaviour_test
        if passed and test:
            on_stage("compare")
            compared = sandbox.compare(test, patch.edits)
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
            if state["proven"] or decision == "keep_behaviour":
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
        return {"outcome": "report", "reason": f"No working fix in {state['attempts']} attempts"}

    graph = StateGraph(CrewState)
    for node in (detective, planner, coder, tester, critic):
        graph.add_node(node.__name__, guarded(node))
    graph.add_node("finish", finish)
    retry = ["coder", "planner", "finish"]
    graph.add_conditional_edges(
        START, lambda _: "coder" if approved else "detective", ["coder", "detective"]
    )
    graph.add_conditional_edges("detective", after_detective, ["planner", "finish"])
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
