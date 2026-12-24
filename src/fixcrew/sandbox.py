"""Run a repo's tests in throwaway Docker containers.

Dependencies are installed with network access. Tests then run without any network. Neither
step gets the host's environment, files, API keys or Docker socket: nothing is mounted, and
the repo is copied in without its Git data and secret files.

Limit: a patch runs in the same process as pytest, so code written to forge test results
could do so. The Critic and the human reviewer are the defence against that.
"""

import hashlib
import io
import os
import shlex
import subprocess
import tarfile
import time
import tomllib
import uuid
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Self
from xml.etree import ElementTree

from fixcrew.models import CheckResult, FileEdit
from fixcrew.patching import describe_edits
from fixcrew.ports import ServiceError
from fixcrew.rules import SECRET_FILES, matches

DOCKERFILE = """\
FROM python:3.12-slim
RUN useradd --create-home --uid 1000 crew && install -d -o crew -g crew /work /venv /report
USER crew
WORKDIR /work
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \\
    PIP_NO_CACHE_DIR=1 SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0
"""
REPORT = "/report/report.xml"
MAX_REPORT_BYTES = 20_000_000
SKIPPED_FOLDERS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".tox"}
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

TestResults = dict[str, str]
"""Maps a test's id to "passed", "failed", "error" or "skipped"."""


def install_commands(repo: Path) -> list[list[str]]:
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


def _pack_repo(repo: Path) -> bytes:
    def keep(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
        path = member.name.removeprefix("./")
        if path.split("/")[-1] in SKIPPED_FOLDERS or matches(path, SECRET_FILES):
            return None
        member.uid = member.gid = 1000
        return member

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        archive.add(repo, arcname=".", filter=keep)
    return buffer.getvalue()


def _pack_edits(edits: Iterable[FileEdit]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        folders = set()
        for edit in edits:
            if edit.new_text is None:
                continue
            for parent in reversed(Path(edit.path).parents):
                if str(parent) != "." and parent not in folders:
                    folders.add(parent)
                    folder = tarfile.TarInfo(str(parent))
                    folder.type, folder.mode = tarfile.DIRTYPE, 0o755
                    folder.uid = folder.gid = 1000
                    archive.addfile(folder)
            data = edit.new_text.encode("utf-8")
            member = tarfile.TarInfo(edit.path)
            member.size, member.mode, member.uid, member.gid = len(data), 0o644, 1000, 1000
            member.mtime = int(time.time())
            archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def parse_report(xml: bytes) -> TestResults:
    """Read pytest's JUnit report. It comes from untrusted code, so expect anything."""
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("unexpected markup in the test report")
    try:
        cases = list(ElementTree.fromstring(xml).iter("testcase"))
    except ElementTree.ParseError as error:
        raise ValueError(f"broken test report: {error}") from error
    rank = {"passed": 0, "skipped": 1, "failed": 2, "error": 3}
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
        # A test can be listed twice, for example when its cleanup fails. The worst one counts.
        results[name] = max(results.get(name, result), result, key=rank.__getitem__)
    return results


class DockerSandbox:
    """Implements the `Sandbox` port. Use it in a `with` block so that it cleans up."""

    def __init__(
        self,
        repo: Path,
        *,
        docker: str | None = None,
        memory: str = "2g",
        cpus: str = "2",
        test_seconds: int = 300,
        install_seconds: int = 600,
    ) -> None:
        self.repo = repo
        self.docker = docker or os.environ.get("FIXCREW_DOCKER", "docker")
        self.test_seconds = test_seconds
        self.install_seconds = install_seconds
        self.run_id = uuid.uuid4().hex[:12]
        self.limits = [
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=256",
            f"--memory={memory}",
            f"--memory-swap={memory}",
            f"--cpus={cpus}",
            "--log-driver=json-file",
            "--log-opt=max-size=1m",
            f"--label=fixcrew={self.run_id}",
        ]
        self._image: str | None = None
        self._baseline: TestResults | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Remove this run's image. Containers are removed after each use."""
        if self._image:
            self._run("image", "rm", "--force", self._image, check=False)
            self._image = None

    def _run(
        self, *args: str, stdin: bytes | None = None, seconds: int = 300, check: bool = True
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            done = subprocess.run(
                [self.docker, *args],
                input=stdin if stdin is not None else b"",
                capture_output=True,
                timeout=seconds,
            )
        except FileNotFoundError as error:
            raise ServiceError("Docker is not installed") from error
        except subprocess.TimeoutExpired as error:
            raise ServiceError(f"docker {args[0]} did not answer in {seconds} seconds") from error
        if check and done.returncode:
            message = done.stderr.decode("utf-8", "replace").strip()[-1000:]
            raise ServiceError(f"docker {args[0]} failed: {message}")
        return done

    def _execute(
        self,
        image: str,
        command: Sequence[str],
        files: bytes,
        *,
        network: str,
        seconds: int,
        save_as: str | None = None,
    ) -> tuple[int | None, str, bytes | None]:
        """Run one container. Returns its exit code (None: out of time), output and report."""
        name = f"fixcrew-{self.run_id}-{uuid.uuid4().hex[:8]}"
        try:
            self._run(
                "create", f"--name={name}", f"--network={network}", *self.limits, image, *command
            )
            self._run("cp", "-", f"{name}:/work", stdin=files)
            self._run("start", name)
            try:
                waited = subprocess.run(
                    [self.docker, "wait", name],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=seconds,
                )
                code = int(waited.stdout) if waited.returncode == 0 else -1
            except subprocess.TimeoutExpired:
                code = None
                self._run("kill", name, check=False)
            logs = self._run("logs", "--tail=200", name, check=False)
            output = (logs.stdout + logs.stderr).decode("utf-8", "replace")[-8000:]
            if save_as and code == 0:
                self._run("commit", name, save_as)
            return code, output, None if save_as else self._read_report(name)
        finally:
            self._run("rm", "--force", "--volumes", name, check=False)

    def _read_report(self, name: str) -> bytes | None:
        copied = self._run("cp", f"{name}:{REPORT}", "-", check=False)
        if copied.returncode:
            return None
        try:
            with tarfile.open(fileobj=io.BytesIO(copied.stdout)) as archive:
                member = archive.next()
                if member is None or not member.isfile() or member.size > MAX_REPORT_BYTES:
                    return None
                file = archive.extractfile(member)
                return file.read() if file else None
        except tarfile.TarError:
            return None

    def _prepare(self) -> str:
        """Build an image that contains the repo and its dependencies."""
        if self._image:
            return self._image
        base = f"fixcrew-base:{hashlib.sha256(DOCKERFILE.encode()).hexdigest()[:12]}"
        if self._run("image", "inspect", base, check=False).returncode:
            self._run("build", "--quiet", f"--tag={base}", "-", stdin=DOCKERFILE.encode())
        script = "set -e\n" + "\n".join(shlex.join(line) for line in install_commands(self.repo))
        image = f"fixcrew-run:{self.run_id}"
        code, output, _ = self._execute(
            base,
            ["sh", "-c", script],
            _pack_repo(self.repo),
            network="bridge",
            seconds=self.install_seconds,
            save_as=image,
        )
        if code != 0:
            problem = "took too long" if code is None else "failed"
            raise ServiceError(f"Installing the repo's dependencies {problem}:\n{output[-2000:]}")
        self._image = image
        return image

    def _test(
        self, edits: Sequence[FileEdit], only: str | None = None
    ) -> tuple[TestResults | None, str]:
        """Run the tests on a fresh copy. Results are None if pytest did not finish."""
        image = self._prepare()
        describe_edits(self.repo, edits)  # Refuses paths that lead outside the repo.
        pytest = [
            "python",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "--continue-on-collection-errors",
            "--tb=short",
            "-o",
            "junit_family=xunit1",
            f"--junitxml={REPORT}",
        ]
        if only:
            pytest += ["--", only]
        deleted = [edit.path for edit in edits if edit.new_text is None]
        script = f'rm -f -- "$@"; exec {shlex.join(pytest)}'
        code, output, report = self._execute(
            image,
            ["sh", "-c", script, "sh", *deleted],
            _pack_edits(edits),
            network="none",
            seconds=self.test_seconds,
        )
        if code is None:
            return None, f"The tests did not finish in {self.test_seconds} seconds\n{output}"
        if report is None:
            return None, f"pytest stopped without a report (exit code {code})\n{output}"
        try:
            return parse_report(report), output
        except ValueError as error:
            return None, str(error)

    def baseline(self) -> TestResults:
        """The results of the repo's own tests before any change."""
        if self._baseline is None:
            results, output = self._test([])
            if results is None:
                raise ServiceError(f"The repo's own tests cannot run in the sandbox: {output}")
            self._baseline = results
        return self._baseline

    def confirm_bug(self, proof_test: FileEdit) -> CheckResult:
        results, output = self._test([proof_test], only=proof_test.path)
        if results is None:
            return CheckResult(passed=False, details=output)
        # An "error" means the test itself is broken, for example by a wrong import.
        if "error" in results.values():
            return CheckResult(passed=False, details=f"The proof test is broken\n{output}")
        if "failed" not in results.values():
            return CheckResult(
                passed=False, details=f"The proof test does not fail on the current code\n{output}"
            )
        return CheckResult(passed=True, details=output)

    def run_tests(self, proof_test: FileEdit | None, edits: list[FileEdit]) -> CheckResult:
        baseline = self.baseline()
        all_edits = [*edits, *([proof_test] if proof_test else [])]
        if proof_test:
            results, output = self._test(all_edits, only=proof_test.path)
            if results is None or not results or set(results.values()) != {"passed"}:
                return CheckResult(
                    passed=False, details=f"The proof test does not pass yet\n{output}"
                )
        results, output = self._test(all_edits)
        if results is None:
            return CheckResult(passed=False, details=output)
        broken = [
            test
            for test, result in baseline.items()
            if result == "passed" and results.get(test) != "passed"
        ]
        if broken:
            names = "\n".join(broken[:20])
            return CheckResult(
                passed=False,
                details=f"{len(broken)} tests that used to pass are broken:\n{names}\n{output}",
            )
        return CheckResult(passed=True, details=output)
