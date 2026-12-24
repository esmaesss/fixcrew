"""The fix workflow: a fixed LangGraph graph whose routes are decided by code, not by a model."""

import operator
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph

from fixcrew.config import Settings
from fixcrew.models import CheckResult, Investigation, Issue, Patch, Plan
from fixcrew.rules import check_patch

Outcome = Literal["pull_request", "draft_pull_request", "awaiting_plan_approval", "report"]


@dataclass(frozen=True)
class Reply[T]:
    """An agent's answer and the tokens it used."""

    value: T
    tokens: int = 0


class Agents(Protocol):
    """The five crew members. Tests use fakes; real ones call Gemini, NIM and the sandbox."""

    def investigate(self, issue: Issue) -> Reply[Investigation]: ...

    def plan(self, issue: Issue, investigation: Investigation) -> Reply[Plan]: ...

    def write_patch(
        self, issue: Issue, investigation: Investigation, plan: Plan, feedback: list[str]
    ) -> Reply[Patch]: ...

    def run_tests(self, investigation: Investigation, patch: Patch) -> Reply[CheckResult]: ...

    def review(
        self, issue: Issue, investigation: Investigation, patch: Patch
    ) -> Reply[CheckResult]: ...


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
    plan: Plan


class CrewState(TypedDict, total=False):
    issue: Issue
    investigation: Investigation
    plan: Plan
    patch: Patch
    check: CheckResult
    attempts: int
    feedback: Annotated[list[str], operator.add]
    steps: Annotated[list[Step], operator.add]
    tokens: Annotated[int, operator.add]
    outcome: Outcome
    reason: str


def _check_rules(patch: Patch, investigation: Investigation, settings: Settings) -> list[str]:
    changes = list(patch.changes)
    problems = [] if changes else ["The patch does not change any file"]
    proof = investigation.proof_test
    if proof:
        if any(proof.path in (change.path, change.old_path) for change in changes):
            problems.append(f"{proof.path}: the proof test cannot be changed")
        changes.append(proof)  # New tests count towards the size limits.
    if changes:
        problems += check_patch(changes, settings)
    return problems


def run_crew(
    issue: Issue,
    agents: Agents,
    settings: Settings,
    *,
    approved: ApprovedPlan | None = None,
    on_step: Callable[[Step], None] = lambda step: None,
    clock: Callable[[], float] = time.monotonic,
) -> CrewState:
    """Run the crew on one issue. Never merges or publishes: it only returns an outcome."""
    started = clock()

    def log(agent: str, result: str, tokens: int, since: float) -> dict[str, Any]:
        step = Step(agent, result, tokens, clock() - since)
        on_step(step)
        return {"steps": [step], "tokens": tokens}

    def detective(state: CrewState) -> dict[str, Any]:
        since = clock()
        reply = agents.investigate(state["issue"])
        result = "bug proven" if reply.value.proven else "bug not proven"
        return {"investigation": reply.value, **log("detective", result, reply.tokens, since)}

    def planner(state: CrewState) -> dict[str, Any]:
        since = clock()
        reply = agents.plan(state["issue"], state["investigation"])
        return {"plan": reply.value, **log("planner", "plan ready", reply.tokens, since)}

    def coder(state: CrewState) -> dict[str, Any]:
        since = clock()
        attempt = state.get("attempts", 0) + 1
        reply = agents.write_patch(
            state["issue"], state["investigation"], state["plan"], state.get("feedback", [])
        )
        problems = _check_rules(reply.value, state["investigation"], settings)
        result = f"attempt {attempt}: " + ("blocked by the rules" if problems else "patch ready")
        return {
            "patch": reply.value,
            "attempts": attempt,
            "check": CheckResult(passed=not problems, details="; ".join(problems)),
            "feedback": [f"Rules: {problem}" for problem in problems],
            **log("coder", result, reply.tokens, since),
        }

    def tester(state: CrewState) -> dict[str, Any]:
        since = clock()
        reply = agents.run_tests(state["investigation"], state["patch"])
        check = reply.value
        return {
            "check": check,
            "feedback": [] if check.passed else [f"Tests: {check.details}"],
            **log(
                "tester", "tests passed" if check.passed else "tests failed", reply.tokens, since
            ),
        }

    def critic(state: CrewState) -> dict[str, Any]:
        since = clock()
        reply = agents.review(state["issue"], state["investigation"], state["patch"])
        check = reply.value
        return {
            "check": check,
            "feedback": [] if check.passed else [f"Review: {check.details}"],
            **log("critic", "approved" if check.passed else "rejected", reply.tokens, since),
        }

    def limit_reached(state: CrewState) -> str | None:
        if state.get("tokens", 0) >= settings.max_tokens_per_run:
            return "Token limit reached"
        if clock() - started >= settings.max_minutes_per_run * 60:
            return "Time limit reached"
        return None

    def out_of_attempts(state: CrewState) -> bool:
        limit = settings.max_attempts
        return limit != "unlimited" and state.get("attempts", 0) >= limit

    def after_detective(state: CrewState) -> str:
        investigation = state["investigation"]
        may_continue = investigation.proven or (
            settings.unproven_fix == "draft_pr" and investigation.diagnosis is not None
        )
        return "planner" if may_continue and not limit_reached(state) else "finish"

    def after_planner(state: CrewState) -> str:
        return "finish" if settings.require_plan_approval or limit_reached(state) else "coder"

    def after_check(next_node: str) -> Callable[[CrewState], str]:
        def route(state: CrewState) -> str:
            if state["check"].passed and next_node == "finish":
                return "finish"
            if limit_reached(state):
                return "finish"
            if state["check"].passed:
                return next_node
            return "finish" if out_of_attempts(state) else "coder"

        return route

    def finish(state: CrewState) -> dict[str, Any]:
        """Turn the final state into an outcome. Only a critic approval leads to a PR."""
        investigation = state["investigation"]
        last_agent = state["steps"][-1].agent if state.get("steps") else ""
        if last_agent == "critic" and state["check"].passed:
            if investigation.proven:
                return {"outcome": "pull_request", "reason": "Tests passed and critic approved"}
            return {
                "outcome": "draft_pull_request",
                "reason": "The bug was not proven with a test, review with extra care",
            }
        if limit := limit_reached(state):
            return {"outcome": "report", "reason": limit}
        if last_agent == "detective":
            return {"outcome": "report", "reason": "The bug could not be proven with a test"}
        if last_agent == "planner":
            return {"outcome": "awaiting_plan_approval", "reason": "The plan needs approval"}
        return {"outcome": "report", "reason": f"No working fix in {state['attempts']} attempts"}

    graph = StateGraph(CrewState)
    for node in (detective, planner, coder, tester, critic, finish):
        graph.add_node(node.__name__, node)
    graph.add_conditional_edges(
        START, lambda _: "coder" if approved else "detective", ["coder", "detective"]
    )
    graph.add_conditional_edges("detective", after_detective, ["planner", "finish"])
    graph.add_conditional_edges("planner", after_planner, ["coder", "finish"])
    graph.add_conditional_edges("coder", after_check("tester"), ["tester", "coder", "finish"])
    graph.add_conditional_edges("tester", after_check("critic"), ["critic", "coder", "finish"])
    graph.add_conditional_edges("critic", after_check("finish"), ["coder", "finish"])
    graph.add_edge("finish", END)

    start: CrewState = {"issue": issue}
    if approved:
        start |= {"investigation": approved.investigation, "plan": approved.plan}
    # LangGraph stops after 25 steps by default, which would override the user's attempt limit.
    # Unlimited runs are still bounded by the token and time limits above.
    attempts = settings.max_attempts
    max_steps = 1_000_000_000 if attempts == "unlimited" else 3 * attempts + 10
    return graph.compile().invoke(start, {"recursion_limit": max_steps})
