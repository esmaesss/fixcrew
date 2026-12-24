import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "evals"))
from bugs import BUGS  # noqa: E402


def run_tests(folder, *files):
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *files],
        cwd=folder,
        capture_output=True,
        env={"PYTHONPATH": str(folder), "PYTHONDONTWRITEBYTECODE": "1"},
    ).returncode


@pytest.mark.parametrize("bug", BUGS, ids=lambda bug: bug.name)
def test_bug_is_real_and_can_be_fixed(bug, tmp_path):
    for name, text in {**bug.files, "tests/test_hidden.py": bug.hidden_test}.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    assert run_tests(tmp_path, "tests/test_app.py") == 0
    assert run_tests(tmp_path, "tests/test_hidden.py") == 1
    old, new = bug.fix
    assert bug.code.count(old) == 1
    (tmp_path / bug.module).write_text(bug.code.replace(old, new))
    assert run_tests(tmp_path) == 0


def test_there_are_twenty_different_bugs():
    assert len({bug.name for bug in BUGS}) == 20
