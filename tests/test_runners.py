import json

import pytest
from test_sandbox import docker  # noqa: F401

from fixcrew.config import Settings
from fixcrew.models import FileChange, FileEdit
from fixcrew.ports import ServiceError
from fixcrew.rules import check_patch, is_test_file
from fixcrew.runners import RUNNERS, choose_runner, parse_jest, syntax_problem
from fixcrew.sandbox import DockerSandbox

CODE = "export function last(items: number[]): number {\n  return items[items.length];\n}\n"
FIXED = CODE.replace("items.length]", "items.length - 1]")
OLD = (
    "import { expect, test } from 'vitest';\nimport { last } from '../src/last';\n\n"
    "test('empty', () => {\n  expect(last([])).toBeUndefined();\n});\n"
)
PROOF = FileEdit(
    path="tests/issue-1.test.ts",
    new_text=OLD.replace("'empty'", "'last item'").replace(
        "last([])).toBeUndefined()", "last([1, 2])).toBe(2)"
    ),
)


def package(folder, **data):
    (folder / "package.json").write_text(json.dumps(data))
    return folder


def test_runner_is_found(tmp_path):
    assert choose_runner(tmp_path, Settings()).name == "pytest"
    package(tmp_path, devDependencies={"jest": "29"})
    assert choose_runner(tmp_path, Settings()).name == "jest"
    package(tmp_path, devDependencies={"vitest": "3", "jest": "29"})
    assert choose_runner(tmp_path, Settings()).name == "vitest"
    package(tmp_path, devDependencies={"mocha": "1"})
    with pytest.raises(ServiceError, match="Only pytest"):
        choose_runner(tmp_path, Settings())
    (tmp_path / "pyproject.toml").touch()
    assert choose_runner(tmp_path, Settings()).name == "pytest"
    assert choose_runner(tmp_path, Settings(test_runner="jest")).name == "jest"


def test_jest_report():
    def test(name, status):
        return {"fullName": name, "status": status}

    report = {
        "testResults": [
            {
                "name": "/work/a.test.js",
                "status": "failed",
                "assertionResults": [test("a", "passed"), test("b", "failed"), test("c", "todo")],
            },
            {"name": "/work/b.test.js", "status": "failed", "assertionResults": []},
        ]
    }
    assert parse_jest(json.dumps(report).encode()) == {
        "a.test.js::a": "passed",
        "a.test.js::b": "failed",
        "a.test.js::c": "skipped",
        "b.test.js::file": "error",
    }


@pytest.mark.parametrize("data", [b"", b"[]", b"{}", b'{"testResults": [1]}'])
def test_broken_jest_reports_are_refused(data):
    with pytest.raises(ValueError):
        parse_jest(data)


def test_javascript_tests_and_settings_are_locked():
    for path in ("src/a.test.ts", "src/__tests__/a.js", "a.spec.jsx"):
        assert is_test_file(path)
    assert not is_test_file("src/latest.ts")
    for path in ("package.json", "vitest.config.ts", "jest.config.js", "package-lock.json"):
        change = FileChange(path=path, status="modified", lines_added=1, lines_deleted=0)
        assert check_patch([change], Settings())


def test_syntax_is_checked():
    assert syntax_problem("a.ts", CODE) == syntax_problem("a.py", "a = 1") == ""
    assert syntax_problem("a.ts", "function ( {") and syntax_problem("a.py", "def")


@pytest.mark.docker
def test_vitest_in_the_real_sandbox(docker, tmp_path):  # noqa: F811
    package(tmp_path, name="x", type="module", devDependencies={"vitest": "3.2.4"})
    for name, text in {"src/last.ts": CODE, "tests/last.test.ts": OLD}.items():
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).write_text(text)
    with DockerSandbox(tmp_path, runner=RUNNERS["vitest"]) as sandbox:
        assert sandbox.baseline() == {"tests/last.test.ts::empty": "passed"}
        assert sandbox.confirm_bug(PROOF).passed
        broken = PROOF.model_copy(update={"new_text": "import './missing';\n" + PROOF.new_text})
        assert "broken" in sandbox.confirm_bug(broken).details
        fix = FileEdit(path="src/last.ts", new_text=FIXED)
        assert sandbox.run_tests(PROOF, [fix]).passed
        worse = FileEdit(path="src/last.ts", new_text=CODE.replace("items[", "1 + items["))
        assert not sandbox.run_tests(None, [worse]).passed


@pytest.mark.docker
def test_jest_in_the_real_sandbox(docker, tmp_path):  # noqa: F811
    package(tmp_path, name="x", devDependencies={"jest": "29.7.0"})
    (tmp_path / "add.js").write_text("module.exports = (a, b) => a - b;\n")
    test = "const add = require('./add');\ntest('add', () => expect(add(2, %d)).toBe(2 + %d));\n"
    (tmp_path / "add.test.js").write_text(test % (0, 0))
    proof = FileEdit(path="issue.test.js", new_text=test % (3, 3))
    with DockerSandbox(tmp_path, runner=RUNNERS["jest"]) as sandbox:
        assert sandbox.confirm_bug(proof).passed
        fix = FileEdit(path="add.js", new_text="module.exports = (a, b) => a + b;\n")
        assert sandbox.run_tests(proof, [fix]).passed
