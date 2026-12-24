"""The `fixcrew` command."""

import argparse
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from fixcrew import __version__
from fixcrew.config import ConfigError, Settings, load_settings


def run_demo() -> int:
    # Imported here so that the other commands start without loading LangGraph.
    from fixcrew.crew import run_crew
    from fixcrew.demo import DEMO_ISSUE, DemoAgents, DemoSandbox, create_demo_repo

    print("DEMO: scripted agents, no AI model is used and no code is run\n")
    print(f"Issue #{DEMO_ISSUE.number}: {DEMO_ISSUE.title}")
    with tempfile.TemporaryDirectory() as folder:
        result = run_crew(
            DEMO_ISSUE,
            create_demo_repo(Path(folder)),
            DemoAgents(),
            DemoSandbox(),
            Settings(),
            on_step=lambda step: print(f"  {step.agent:<10} {step.result}"),
        )
    print(f"\nOutcome: {result['outcome']} ({result['reason']})")
    return 0


def run_repo_tests(repo: Path) -> int:
    from fixcrew.ports import ServiceError
    from fixcrew.sandbox import DockerSandbox

    print("Installing dependencies and running the tests in an isolated container...")
    try:
        with DockerSandbox(repo) as sandbox:
            results = sandbox.baseline()
    except ServiceError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    for test, result in sorted(results.items()):
        if result != "passed":
            print(f"  {result:<8} {test}")
    print(f"{list(results.values()).count('passed')} of {len(results)} tests passed")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fixcrew")
    parser.add_argument("--version", action="version", version=f"fixcrew {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config", help="check .fixcrew.yml and show the settings in use")
    config.add_argument("--repo", type=Path, default=Path("."), help="path of the repo")
    commands.add_parser("demo", help="show the workflow with scripted agents, without AI")
    test = commands.add_parser("test", help="run the repo's tests in the Docker sandbox")
    test.add_argument("--repo", type=Path, default=Path("."), help="path of the repo")
    args = parser.parse_args(argv)

    if args.command == "demo":
        return run_demo()

    if not args.repo.is_dir():
        print(f"Error: {args.repo} is not a folder", file=sys.stderr)
        return 1
    if args.command == "test":
        return run_repo_tests(args.repo)
    try:
        settings = load_settings(args.repo)
    except ConfigError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    for name, value in settings.model_dump().items():
        print(f"{name}: {value}")
    return 0
