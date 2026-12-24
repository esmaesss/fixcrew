"""How to install a repo and run its tests: pytest for Python, Jest or Vitest for JavaScript."""

import json
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from fixcrew.config import Settings
from fixcrew.parsing import has_syntax_error
from fixcrew.ports import ServiceError

TestResults = dict[str, str]
"""Maps a test's id to "passed", "failed", "error" or "skipped"."""

REPORT = "/report/report"

PYTHON_IMAGE = """\
FROM python:3.12-slim
RUN useradd --create-home --uid 1000 crew && install -d -o crew -g crew /work /venv /report
USER crew
WORKDIR /work
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \\
    PIP_NO_CACHE_DIR=1 SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0
"""
NODE_IMAGE = """\
FROM node:22-slim
RUN install -d -o node -g node /work /report
USER node
WORKDIR /work
ENV CI=1 npm_config_audit=false npm_config_fund=false npm_config_update_notifier=false
"""
REQUIREMENT_FILES = (
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-test.txt",
    "requirements_dev.txt",
    "requirements_test.txt",
    "dev-requirements.txt",
    "test-requirements.txt",
    "requirements/dev.txt",
    "requirements/test.txt",
)
TEST_EXTRAS = ("test", "tests", "testing", "dev")


@dataclass(frozen=True)
class Runner:
    name: str
    dockerfile: str
    install: Callable[[Path], list[list[str]]]
    command: Callable[[str | None], list[str]]
    parse: Callable[[bytes], TestResults]
    suffixes: tuple[str, ...]
    advice: str  # For the Detective, who writes the proof test.


def install_python(repo: Path) -> list[list[str]]:
    """Work out how to install the repo and its test dependencies."""
    pip = ["pip", "install", "--quiet"]
    commands = [[*pip, "-r", name] for name in REQUIREMENT_FILES if (repo / name).is_file()]
    project: dict = {}
    if (repo / "pyproject.toml").is_file():
        try:
            project = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ServiceError(f"pyproject.toml cannot be read: {error}") from error
    if "project" in project or "build-system" in project or (repo / "setup.py").is_file():
        optional = project.get("project", {}).get("optional-dependencies", {})
        extras = [name for name in TEST_EXTRAS if name in optional]
        commands.append([*pip, "-e", f".[{','.join(extras)}]" if extras else "."])
    groups = [name for name in TEST_EXTRAS if name in project.get("dependency-groups", {})]
    if groups:
        commands.append(["pip", "install", "--quiet", "--upgrade", "pip"])
        commands.append([*pip, *(part for name in groups for part in ("--group", name))])
    commands.append([*pip, "pytest"])  # Does nothing if the repo already installed it.
    return commands


def install_node(repo: Path) -> list[list[str]]:
    if (repo / "package-lock.json").is_file():
        return [["npm", "ci", "--silent"]]
    if (repo / "pnpm-lock.yaml").is_file():
        return [["npx", "--yes", "pnpm@9", "install", "--frozen-lockfile"]]
    if (repo / "yarn.lock").is_file():
        return [["npx", "--yes", "yarn@1", "install", "--frozen-lockfile"]]
    return [["npm", "install", "--silent", "--no-package-lock"]]


def pytest_command(only: str | None) -> list[str]:
    command = [
        "python", "-m", "pytest", "-p", "no:cacheprovider", "--continue-on-collection-errors",
        "--tb=short", "-o", "junit_family=xunit1", f"--junitxml={REPORT}",
    ]  # fmt: skip
    return [*command, "--", only] if only else command


def jest_command(only: str | None) -> list[str]:
    command = ["node_modules/.bin/jest", "--ci", "--json", f"--outputFile={REPORT}"]
    return [*command, "--runTestsByPath", only] if only else command


def vitest_command(only: str | None) -> list[str]:
    command = [
        "node_modules/.bin/vitest", "run", "--reporter=default", "--reporter=json",
        f"--outputFile.json={REPORT}",
    ]  # fmt: skip
    return [*command, only] if only else command


def parse_junit(xml: bytes) -> TestResults:
    """Read pytest's JUnit report. It comes from untrusted code, so expect anything."""
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("unexpected markup in the test report")
    try:
        cases = list(ElementTree.fromstring(xml).iter("testcase"))
    except ElementTree.ParseError as error:
        raise ValueError(f"broken test report: {error}") from error
    results: TestResults = {}
    for case in cases:
        tags = {child.tag for child in case}
        result = (
            "error"
            if "error" in tags
            else "failed"
            if "failure" in tags
            else "skipped"
            if "skipped" in tags
            else "passed"
        )
        name = f"{case.get('file') or case.get('classname')}::{case.get('name')}"
        if case.get("file") and "." in (case.get("classname") or ""):
            # Keeps methods with the same name in different test classes apart.
            name = f"{case.get('file')}::{case.get('classname')}::{case.get('name')}"
        _add(results, name, result)
    return results


def _add(results: TestResults, name: str, result: str) -> None:
    # A test can be listed twice, for example when its cleanup fails. The worst one counts.
    rank = {"passed": 0, "skipped": 1, "failed": 2, "error": 3}
    results[name] = max(results.get(name, result), result, key=rank.__getitem__)


def parse_jest(data: bytes) -> TestResults:
    """Read the JSON report of Jest, which Vitest writes as well. It is untrusted too."""
    results: TestResults = {}
    try:
        for file in json.loads(data)["testResults"]:
            path = str(file["name"]).removeprefix("/work/")
            tests = file["assertionResults"]
            if not tests and file["status"] != "passed":
                _add(results, f"{path}::file", "error")  # It could not even be loaded.
            for test in tests:
                status = {"passed": "passed", "failed": "failed"}.get(test["status"], "skipped")
                _add(results, f"{path}::{test['fullName']}", status)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        raise ValueError(f"broken test report: {error}") from error
    return results


SCRIPT = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")
RUNNERS = {
    "pytest": Runner(
        "pytest",
        PYTHON_IMAGE,
        install_python,
        pytest_command,
        parse_junit,
        (".py",),
        "a pytest file such as tests/test_issue_12.py",
    ),
    "jest": Runner(
        "jest",
        NODE_IMAGE,
        install_node,
        jest_command,
        parse_jest,
        SCRIPT,
        "a Jest file next to the existing tests, such as tests/issue-12.test.js, in the same "
        "language and module style (import or require) as the existing tests",
    ),
    "vitest": Runner(
        "vitest",
        NODE_IMAGE,
        install_node,
        vitest_command,
        parse_jest,
        SCRIPT,
        "a Vitest file next to the existing tests, such as tests/issue-12.test.ts, that imports "
        "test and expect from 'vitest' and has the same language as the existing tests",
    ),
}


def choose_runner(repo: Path, settings: Settings) -> Runner:
    """Python projects use pytest. Otherwise package.json says if it is Vitest or Jest."""
    if settings.test_runner != "auto":
        return RUNNERS[settings.test_runner]
    python = (
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "pytest.ini",
        "tox.ini",
        "requirements.txt",
    )
    if any((repo / name).is_file() for name in python) or not (repo / "package.json").is_file():
        return RUNNERS["pytest"]
    try:
        package = json.loads((repo / "package.json").read_text("utf-8"))
        listed = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise ServiceError(f"package.json cannot be read: {error}") from error
    for name in ("vitest", "jest"):
        if name in listed:
            return RUNNERS[name]
    raise ServiceError("Only pytest, Jest and Vitest are supported, and package.json lists neither")


def syntax_problem(path: str, text: str, before: str = "") -> str:
    """Return what is wrong with the syntax, or an empty string."""
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".py":
        try:
            compile(text, path, "exec")
        except (SyntaxError, ValueError) as error:
            return f"{path} would have a syntax error: {error}"
    elif suffix in SCRIPT and has_syntax_error(path, text) and not has_syntax_error(path, before):
        return f"{path} would have a syntax error"
    return ""
