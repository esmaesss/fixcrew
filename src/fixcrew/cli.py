"""The `fixcrew` command."""

import argparse
import getpass
import locale
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from fixcrew import __version__
from fixcrew.config import ConfigError, Settings, load_settings

if TYPE_CHECKING:
    from fixcrew.local import Run, Workspace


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
    from fixcrew.runners import choose_runner
    from fixcrew.sandbox import DockerSandbox

    print("Installing dependencies and running the tests in an isolated container...")
    try:
        runner = choose_runner(repo, load_settings(repo))
        with DockerSandbox(repo, runner=runner) as sandbox:
            results = sandbox.baseline()
    except ServiceError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    for test, result in sorted(results.items()):
        if result != "passed":
            print(f"  {result:<8} {test}")
    print(f"{list(results.values()).count('passed')} of {len(results)} tests passed")
    return 0


def _agree(workspace: "Workspace") -> bool:
    if workspace.consent:
        return True
    print("Parts of this repo's code will be sent to NVIDIA and Google to answer.")
    print("Do not use free services for confidential code. Their terms may allow training on it.")
    if not sys.stdin.isatty() or input("Continue? [y/N] ").strip().lower() not in ("y", "e"):
        print("Nothing was sent.", file=sys.stderr)
        return False
    workspace.give_consent()
    return True


def ask(workspace: "Workspace", question: str) -> int:
    if not _agree(workspace):
        return 1
    _, answer = workspace.ask(
        question, on_progress=lambda kind, detail: print(f"  {kind} {detail}", file=sys.stderr)
    )
    print(answer.text)
    if answer.searched:
        print("\nSearched for: " + "; ".join(answer.searched))
    return 0


def fix(workspace: "Workspace", title: str, body: str) -> int:
    if not _agree(workspace):
        return 1
    shown = 0

    def show(run: "Run") -> None:
        nonlocal shown
        for step in run.steps[shown:]:
            print(f"  {step['agent']:<10} {step['result']} ({step['seconds']:.0f} s)", flush=True)
        shown = len(run.steps)

    run = workspace.start_run(title, body, wait=True, on_event=show)
    print(f"\nOutcome: {run.outcome} ({run.reason})")
    if run.investigation and run.investigation.diagnosis:
        print(f"\n{run.investigation.diagnosis.why_it_is_a_bug}")
    if run.diff:
        print(f"\n{run.diff}\n\nNothing was changed. Open `fixcrew web` to review and apply it.")
    return 0 if run.outcome != "report" else 2


class Terminal:
    """The questions of `fixcrew init`."""

    def __init__(self, turkish: bool) -> None:
        self.choice = "[e/H]" if turkish else "[y/N]"

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def agree(self, question: str) -> bool:
        return input(f"{question} {self.choice} ").strip().lower() in ("y", "yes", "e", "evet")

    def secret(self, question: str) -> str:
        return getpass.getpass(question)


def speaks_turkish(chosen: str | None) -> bool:
    """`--lang` first, then the language of this computer."""
    names = [chosen, *(os.environ.get(name) for name in ("LC_ALL", "LC_MESSAGES", "LANG"))]
    # On Windows the variables are usually missing.
    name = next(filter(None, names), None) or locale.getlocale()[0] or ""
    return name.lower().startswith(("tr", "turkish"))


def set_up(command: str, folder: Path, lang: str | None) -> int:
    from fixcrew.doctor import examine, inspect, report
    from fixcrew.gh import Gh, GhError, NotReady, find_github_repo
    from fixcrew.installer import Installer, Stopped
    from fixcrew.language import Texts
    from fixcrew.llm import KEY_NAMES, load_keys

    t = Texts(speaks_turkish(lang))
    repo = find_github_repo(folder)
    if not repo:
        text = t(
            "Bu klasör bir GitHub reposuna bağlı değil. Reponun klasöründe çalıştır ya da "
            "`--repo <klasör>` yaz.",
            "This folder is not connected to a GitHub repo. Run this in the folder of the repo, "
            "or add `--repo <folder>`.",
        )
        print(text, file=sys.stderr)
        return 1
    try:
        if command == "doctor":
            checks = examine(inspect(Gh(repo)), folder, t)
            print(f"{repo}\n\n{report(checks, t)}")
            return int(any(check.status in ("problem", "waiting") for check in checks))
        if not sys.stdin.isatty():
            text = t("Bu komut soru sorar, bir terminalde çalıştır.", "Run this in a terminal.")
            print(text, file=sys.stderr)
            return 1
        keys = {KEY_NAMES[provider]: key for provider, key in load_keys().items()}
        installer = Installer(Gh(repo), folder, t, Terminal(t.turkish), local_keys=keys)
        installer.run()
        return int(bool(installer.left))
    except NotReady:
        text = t(
            "GitHub'a bağlanamadım. `gh` programını kur (https://cli.github.com), sonra "
            "`gh auth login` ile giriş yap.",
            "I could not connect to GitHub. Install `gh` (https://cli.github.com), then log in "
            "with `gh auth login`.",
        )
    except GhError as error:
        text = t(
            f"{repo} reposuna ulaşılamadı: {error}\nRepo adını, erişimini ve interneti kontrol et.",
            f"Could not reach {repo}: {error}\nCheck its name, your access and your connection.",
        )
    except Stopped as error:
        text = str(error)
    except (KeyboardInterrupt, EOFError):
        text = t(
            "\nDurduruldu. Yeniden çalıştırırsan kaldığı yerden sürer.",
            "\nStopped. Run it again to continue where you left off.",
        )
    print(text, file=sys.stderr)
    return 1


def _run_with_workspace(args: argparse.Namespace) -> int:
    from fixcrew.local import NotAllowed, Workspace
    from fixcrew.ports import ServiceError

    workspace = Workspace(args.repo)
    if args.command == "web":
        from fixcrew.web.server import serve

        serve(workspace, args.port)
        return 0
    try:
        if args.command == "ask":
            return ask(workspace, args.question)
        return fix(workspace, args.title, args.body)
    except (NotAllowed, ServiceError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fixcrew")
    parser.add_argument("--version", action="version", version=f"fixcrew {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config", help="check .fixcrew.yml and show the settings in use")
    config.add_argument("--repo", type=Path, default=Path("."), help="path of the repo")
    for name, text in (
        ("init", "set up FixCrew in a GitHub repo, step by step"),
        ("doctor", "check the setup of a GitHub repo, without changing anything"),
    ):
        setup = commands.add_parser(name, help=text)
        setup.add_argument("--repo", type=Path, default=Path("."), help="folder of the repo")
        setup.add_argument("--lang", choices=["tr", "en"], help="language of the messages")
    commands.add_parser("demo", help="show the workflow with scripted agents, without AI")
    test = commands.add_parser("test", help="run the repo's tests in the Docker sandbox")
    test.add_argument("--repo", type=Path, default=Path("."), help="path of the repo")
    question = commands.add_parser("ask", help="ask a question about the repo")
    question.add_argument("question")
    question.add_argument("--repo", type=Path, default=Path("."), help="path of the repo")
    bug = commands.add_parser("fix", help="let the crew fix a bug, without changing your files")
    bug.add_argument("title", help="what is wrong, in one sentence")
    bug.add_argument("--body", default="", help="more details")
    bug.add_argument("--repo", type=Path, default=Path("."), help="path of the repo")
    web = commands.add_parser("web", help="open the dashboard on this computer")
    web.add_argument("--repo", type=Path, default=Path("."), help="path of the repo")
    web.add_argument("--port", type=int, default=8765)
    action = commands.add_parser("action", help="used by the GitHub Action")
    action.add_argument("--finish", action="store_true", help="close the comment of a stopped run")
    args = parser.parse_args(argv)

    if args.command == "demo":
        return run_demo()

    if args.command == "action":
        from fixcrew.github import run_action

        return run_action(finish=args.finish)

    if not args.repo.is_dir():
        print(f"Error: {args.repo} is not a folder", file=sys.stderr)
        return 1
    if args.command in ("init", "doctor"):
        return set_up(args.command, args.repo, args.lang)
    if args.command == "test":
        return run_repo_tests(args.repo)
    try:
        settings = load_settings(args.repo)
        if args.command in ("ask", "fix", "web"):
            return _run_with_workspace(args)
    except ConfigError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    for name, value in settings.model_dump().items():
        print(f"{name}: {value}")
    return 0
