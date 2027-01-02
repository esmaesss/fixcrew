import io
import os
import subprocess
import tarfile

import pytest

from fixcrew.config import Settings
from fixcrew.crew import run_crew
from fixcrew.demo import DEMO_ISSUE, FIXED_CODE, PROOF_TEST, DemoAgents, create_demo_repo
from fixcrew.models import Comparison, FileEdit
from fixcrew.ports import ServiceError
from fixcrew.runners import install_python as install_commands
from fixcrew.runners import parse_junit as parse_report
from fixcrew.sandbox import DockerSandbox, _pack_repo

PROOF = FileEdit(path="tests/test_issue_1.py", new_text=PROOF_TEST)
FIX = FileEdit(path="src/stats.py", new_text=FIXED_CODE)
OLD_TEST = "from src.stats import average\n\n\ndef test_old():\n    assert average([2, 4]) == 3\n"

ISOLATION = """
import os, socket
from pathlib import Path

import pytest


@pytest.mark.parametrize("address", [("1.1.1.1", 443), ("8.8.8.8", 53), ("172.17.0.1", 80)])
def test_no_network(address):
    with pytest.raises(OSError):
        socket.create_connection(address, timeout=3)


def test_no_dns():
    with pytest.raises(OSError):
        socket.getaddrinfo("pypi.org", 443)


def test_no_keys():
    assert "canary" not in repr(dict(os.environ))
    assert not Path(".env").exists() and not Path(".git").exists()


def test_no_privileges():
    assert os.getuid() == 1000
    status = Path("/proc/self/status").read_text()
    assert "CapEff:\\t0000000000000000" in status
    assert "NoNewPrivs:\\t1" in status
    assert not Path("/var/run/docker.sock").exists()
    with pytest.raises(OSError):
        Path("/etc/x").write_text("x")
"""


def docker_works():
    try:
        command = [os.environ.get("FIXCREW_DOCKER", "docker"), "info"]
        return subprocess.run(command, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.fixture(scope="session")
def docker():
    if not docker_works():
        pytest.skip("Docker is not available")


def make_repo(folder):
    create_demo_repo(folder)
    (folder / "tests").mkdir()
    (folder / "tests" / "test_old.py").write_text(OLD_TEST)
    (folder / ".env").write_text("KEY=canary")
    (folder / ".git").mkdir()
    (folder / ".git" / "config").write_text("token = canary")
    return folder


@pytest.fixture(scope="module")
def sandbox(docker, tmp_path_factory):
    os.environ["NVIDIA_API_KEY"] = "canary"
    with DockerSandbox(make_repo(tmp_path_factory.mktemp("repo")), test_seconds=60) as box:
        yield box
    del os.environ["NVIDIA_API_KEY"]
    left = box._run("ps", "--all", "--quiet", f"--filter=label=fixcrew={box.run_id}")
    images = box._run("images", "--quiet", f"fixcrew-run:{box.run_id}")
    assert left.stdout == images.stdout == b""


@pytest.mark.docker
def test_real_bug_is_confirmed_and_the_fix_passes(sandbox):
    assert sandbox.baseline() == {"tests/test_old.py::tests.test_old::test_old": "passed"}
    confirmed = sandbox.confirm_bug(PROOF)
    assert confirmed.passed, confirmed.details
    assert "ZeroDivisionError" in confirmed.details
    assert not sandbox.run_tests(PROOF, []).passed
    fixed = sandbox.run_tests(PROOF, [FIX])
    assert fixed.passed, fixed.details


@pytest.mark.docker
@pytest.mark.parametrize(
    "text, reason",
    [
        ("def test_x():\n    assert True\n", "does not fail"),
        ("import missing_module\n\n\ndef test_x():\n    assert False\n", "broken"),
        ("def test_x(:\n", "broken"),
        ("x = 1\n", "does not fail"),
    ],
)
def test_bad_proofs_are_refused(sandbox, text, reason):
    check = sandbox.confirm_bug(FileEdit(path="tests/test_issue_1.py", new_text=text))
    assert not check.passed
    assert reason in check.details


@pytest.mark.docker
def test_fix_that_breaks_an_old_test_is_refused(sandbox):
    bad = FileEdit(path="src/stats.py", new_text="def average(numbers):\n    return 0\n")
    check = sandbox.run_tests(PROOF, [bad])
    assert not check.passed
    assert "test_old" in check.details


@pytest.mark.docker
@pytest.mark.parametrize(
    "code",
    [
        "import os\nos._exit(0)\n",
        "import sys\nsys.exit(0)\n",
        "import pytest\npytest.skip('no', allow_module_level=True)\n",
    ],
)
def test_ending_or_skipping_the_tests_is_not_success(sandbox, code):
    assert not sandbox.run_tests(PROOF, [FileEdit(path="src/stats.py", new_text=code)]).passed


@pytest.mark.docker
def test_deleted_files_are_gone(sandbox):
    probe = "import os\n\n\ndef test_x():\n    assert not os.path.exists('src/stats.py')\n"
    edits = [FileEdit(path="src/stats.py", new_text=None)]
    results, output = sandbox._test(
        [*edits, FileEdit(path="tests/test_probe.py", new_text=probe)], only="tests/test_probe.py"
    )
    assert list(results.values()) == ["passed"], output


@pytest.mark.docker
def test_isolation(sandbox):
    probe = FileEdit(path="tests/test_probe.py", new_text=ISOLATION)
    results, output = sandbox._test([probe], only=probe.path)
    assert len(results) == 6
    assert set(results.values()) == {"passed"}, output


@pytest.mark.docker
def test_endless_and_memory_hungry_code_is_stopped(docker, tmp_path):
    with DockerSandbox(make_repo(tmp_path), test_seconds=10, memory="256m") as box:
        assert box.baseline()
        loop = FileEdit(path="src/stats.py", new_text="while True:\n    pass\n")
        assert "did not finish" in box.run_tests(PROOF, [loop]).details
        hungry = FileEdit(path="src/stats.py", new_text="x = b'x' * 2_000_000_000\n")
        assert not box.run_tests(PROOF, [hungry]).passed


@pytest.mark.docker
def test_compare_finds_what_a_fix_broke(sandbox):
    code = (
        "from src.stats import average\n\n\n"
        "def test_two():\n    assert average([2, 4]) == 3\n\n\n"
        "def test_tuple():\n    assert average((1, 3)) == 2\n\n\n"
        "def test_never_worked():\n    assert average([]) == 0\n"
    )
    test = FileEdit(path="tests/test_issue_1_2.py", new_text=code)
    assert sandbox.compare(test, [FIX]).model_dump(exclude={"details"}) == {"kept": 2, "broken": []}
    lists_only = FIX.model_copy(
        update={"new_text": FIXED_CODE.replace("sum(numbers)", "sum([] + numbers)")}
    )
    compared = sandbox.compare(test, [lists_only])
    assert compared.kept == 1 and "test_tuple" in compared.broken[0]
    assert "TypeError" in compared.details
    crash = FileEdit(path="src/stats.py", new_text="import nothing_like_this\n")
    assert len(sandbox.compare(test, [crash]).broken) == 2
    unusable = test.model_copy(update={"new_text": "def ("})
    assert sandbox.compare(unusable, [FIX]) == Comparison()


@pytest.mark.docker
def test_workflow_with_the_real_sandbox(sandbox):
    result = run_crew(DEMO_ISSUE, sandbox.repo, DemoAgents(), sandbox, Settings())
    assert (result["outcome"], result["attempts"]) == ("pull_request", 1), result["reason"]


def test_missing_docker_is_a_service_error(tmp_path):
    with pytest.raises(ServiceError, match="not installed"):
        DockerSandbox(tmp_path, docker="no-such-docker").baseline()


def test_secrets_and_git_data_are_not_copied(tmp_path):
    make_repo(tmp_path)
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "server.key").write_text("canary")
    data = _pack_repo(tmp_path)
    assert b"canary" not in data
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        assert "./src/stats.py" in archive.getnames()


def test_install_commands(tmp_path):
    pip = ["pip", "install", "--quiet"]
    assert install_commands(tmp_path) == [[*pip, "pytest"]]
    (tmp_path / "requirements.txt").write_text("")
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'x'\n[project.optional-dependencies]\ndev = []\ndocs = []\n"
    )
    assert install_commands(tmp_path) == [
        [*pip, "-r", "requirements.txt"],
        [*pip, "-e", ".[dev]"],
        [*pip, "pytest"],
    ]
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\n")
    assert len(install_commands(tmp_path)) == 2


def test_report_parsing():
    xml = b"""<testsuites><testsuite>
      <testcase file="t.py" classname="t.A" name="x"/>
      <testcase file="t.py" classname="t.B" name="x"><failure/></testcase>
      <testcase file="t.py" classname="t" name="y"/>
      <testcase file="t.py" classname="t" name="y"><error/></testcase>
      <testcase file="t.py" classname="t" name="z"><skipped/></testcase>
    </testsuite></testsuites>"""
    assert list(parse_report(xml).values()) == ["passed", "failed", "error", "skipped"]


@pytest.mark.parametrize("xml", [b"", b"<a>", b"<!DOCTYPE x><a/>"])
def test_broken_reports_are_refused(xml):
    with pytest.raises(ValueError):
        parse_report(xml)


@pytest.mark.docker
def test_named_tests_must_pass_or_be_gone(docker, tmp_path):
    (tmp_path / "test_a.py").write_text(
        "import pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_x(n):\n"
        "    assert n == 1\n\n\ndef test_y():\n    assert 1\n"
    )

    def changed(text):
        return [FileEdit(path="test_a.py", new_text=text)]

    with DockerSandbox(tmp_path) as box:
        x, y = "test_a.py::test_x[1]", "test_a.py::test_y"
        assert set(box.baseline()) == {x, "test_a.py::test_x[2]", y}
        assert "assert 2 == 1" in box.failing_details()
        good = "def test_x():\n    assert 1\n\n\ndef test_y():\n    assert 1\n"
        assert box.run_tests(None, changed(good), must_pass=[x]).passed
        assert "should be deleted" in box.run_tests(None, changed(good), deleted=[y]).details
        assert box.run_tests(None, changed(good[:28]), must_pass=[x], deleted=[y]).passed
        assert box.run_tests(None, changed(good[:28]), must_pass=[x]).broken == [y]
        # A renamed test: the new name must pass and the old one must be gone.
        other = good.replace("test_y", "test_z")
        names = {"must_pass": [x, "test_a.py::test_z"], "deleted": [y]}
        assert box.run_tests(None, changed(other), **names).passed
        assert not box.run_tests(None, changed(good), **names).passed
        skipped = "import pytest\n\n\n@pytest.mark.skip\n" + good
        assert "must pass" in box.run_tests(None, changed(skipped), must_pass=[x]).details


@pytest.mark.docker
def test_the_effect_of_an_undo(docker, tmp_path):
    tests = [("x", 1), ("y", 1), ("z", 0)]
    old = "".join(f"def test_{name}():\n    assert {value}\n\n\n" for name, value in tests)
    (tmp_path / "test_a.py").write_text(old)

    def effect(text):
        return box.effect([FileEdit(path="test_a.py", new_text=text)])

    with DockerSandbox(tmp_path) as box:
        same = effect(old + "\n")
        assert (same.passed, same.failing, same.gone) == (2, [], [])
        assert same.still_failing == ["test_a.py::test_z"]
        # A test that comes back under its old name counts too, although it did not run before.
        new = effect(old.replace("test_y", "test_old").replace("assert 1", "assert 0"))
        assert new.failing == ["test_a.py::test_x", "test_a.py::test_old"]
        assert new.gone == ["test_a.py::test_y"]
        broken = effect("import missing\n" + old)
        assert broken.failing and set(broken.gone) == {"test_a.py::test_x", "test_a.py::test_y"}
