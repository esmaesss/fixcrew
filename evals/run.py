"""Compare the crew with a single agent on the 20 bugs. Needs Docker and API keys.

    python evals/run.py --mode crew --jobs 4
    python evals/run.py --mode single --jobs 4

Both use the same models, tools, limits and number of attempts. The hidden test decides.
"""

import argparse
import json
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from bugs import BUGS, Bug

from fixcrew.agents import CODER_PROMPT, CoderAnswer, ModelAgents, apply_replacements
from fixcrew.config import Settings
from fixcrew.crew import run_crew
from fixcrew.index import RepoIndex, cache_folder
from fixcrew.llm import ModelClient, load_keys
from fixcrew.loop import Toolbox, run_loop
from fixcrew.models import FileEdit, Issue
from fixcrew.patching import describe_edits
from fixcrew.ports import ServiceError
from fixcrew.reader import RepoReader
from fixcrew.rules import check_patch
from fixcrew.sandbox import DockerSandbox

SETTINGS = Settings(max_minutes_per_run=15)
RESULTS = Path(__file__).parent / "results"


def single_agent(
    issue: Issue, index: RepoIndex, client: ModelClient, sandbox: DockerSandbox
) -> tuple[list[FileEdit], bool, int, int, list[str]]:
    """One agent that reads, fixes and sees the result of the existing tests."""
    feedback, tokens, models = "", 0, []
    edits: list[FileEdit] = []
    for attempt in range(1, int(SETTINGS.max_attempts) + 1):
        box = Toolbox(index, client)

        def check(answer: CoderAnswer) -> None:
            edits[:] = apply_replacements(index, answer.changes)

        result = run_loop(
            client,
            "coder",
            CODER_PROMPT.replace("by following the plan", "described in the issue"),
            f"{issue.title}\n\n{issue.body}\n\n{index.project_map()}{feedback}",
            CoderAnswer,
            box.tools(),
            check=check,
            max_steps=20,
            max_seconds=600,
        )
        tokens += result.tokens
        models += result.models
        problems = check_patch(describe_edits(index.reader.root, edits), SETTINGS)
        if not problems:
            tests = sandbox.run_tests(None, edits)
            if tests.passed:
                return list(edits), True, tokens, attempt, models
            problems = [tests.details[-4000:]]
        feedback = f"\n\nYour last attempt failed:\n{problems}"
    return [], False, tokens, int(SETTINGS.max_attempts), models


def solve(bug: Bug, mode: str, client: ModelClient) -> dict[str, Any]:
    started = time.monotonic()
    row: dict[str, Any] = {"bug": bug.name, "mode": mode, "claimed": False, "solved": False}
    issue = Issue(number=1, title=bug.title, body=bug.body)
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder) / "repo"
        for name, text in {**bug.files, "conftest.py": ""}.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text, "utf-8")
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        index = RepoIndex(RepoReader(repo), database=Path(folder) / "index.sqlite")
        index.update()
        try:
            with DockerSandbox(repo) as sandbox:
                if mode == "crew":
                    agents = ModelAgents(index, client, SETTINGS, sandbox=sandbox)
                    state = run_crew(issue, repo, agents, sandbox, SETTINGS)
                    row["claimed"] = state["outcome"] == "pull_request"
                    edits = state["patch"].edits if row["claimed"] else []
                    row |= {
                        "tokens": state["tokens"],
                        "attempts": state.get("attempts", 0),
                        "reason": state["reason"],
                        "proven": state.get("proven", False),
                        "steps": [f"{s.agent}: {s.result}" for s in state["steps"]],
                        "models": agents.models_used,
                        "kept": state.get("kept", 0),
                        "failures": [f.model_dump() for f in state.get("failures", [])],
                    }
                    if row["failures"] and (proof := state["investigation"].proof_test):
                        row["proof_test"] = proof.new_text
                else:
                    edits, row["claimed"], tokens, attempts, models = single_agent(
                        issue, index, client, sandbox
                    )
                    row |= {"tokens": tokens, "attempts": attempts, "models": models}
                row["patch"] = [edit.model_dump() for edit in edits]
                if row["claimed"]:
                    hidden = FileEdit(path="tests/test_hidden.py", new_text=bug.hidden_test)
                    verdict = sandbox.run_tests(hidden, edits)
                    row["solved"] = verdict.passed
                    if not verdict.passed:
                        row["hidden_test"] = verdict.details[-1500:]
        except ServiceError as error:
            row["reason"] = str(error)[:500]
        finally:
            index.close()
    row["seconds"] = round(time.monotonic() - started)
    return row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["crew", "single"], default="crew")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--only", nargs="*", help="names of single bugs")
    args = parser.parse_args()
    client = ModelClient(load_keys(), health_file=cache_folder() / "models.json")
    chosen = [bug for bug in BUGS if not args.only or bug.name in args.only]
    rows = []
    with ThreadPoolExecutor(args.jobs) as pool:
        for done in as_completed([pool.submit(solve, bug, args.mode, client) for bug in chosen]):
            row = done.result()
            rows.append(row)
            mark = "solved" if row["solved"] else "WRONG" if row["claimed"] else "gave up"
            print(
                f"{mark:<8} {row['bug']:<22} {row['seconds']} s {row.get('reason', '')[:300]}",
                flush=True,
            )
    rows.sort(key=lambda row: row["bug"])
    RESULTS.mkdir(exist_ok=True)
    if not args.only:
        (RESULTS / f"{args.mode}.json").write_text(json.dumps(rows, indent=1) + "\n", "utf-8")
    solved = sum(row["solved"] for row in rows)
    wrong = sum(row["claimed"] and not row["solved"] for row in rows)
    tokens = sum(row.get("tokens", 0) for row in rows)
    seconds = sum(row["seconds"] for row in rows)
    print(
        f"\n{args.mode}: {solved} of {len(rows)} solved, {wrong} wrongly called solved, "
        f"{tokens} tokens, {seconds / len(rows):.0f} s per bug"
    )


if __name__ == "__main__":
    main()
