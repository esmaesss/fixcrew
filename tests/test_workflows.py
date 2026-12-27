import pytest

from fixcrew.reader import RepoReader
from fixcrew.workflows import MAX_CHARS, workflow_summary


@pytest.fixture
def summary(tmp_path):
    def run(text, name="ci.yml"):
        folder = tmp_path / ".github" / "workflows"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
        return workflow_summary(RepoReader(tmp_path))

    return run


def test_what_starts_a_job_and_what_waits(summary):
    text = summary(
        "name: x\non:\n  issues:\n    types: [labeled]\n  push:\njobs:\n  fix:\n"
        "    if: github.event.action == 'labeled'\n    concurrency:\n      group: fix-1\n"
        "  other:\n    needs: fix\n    runs-on: x\n"
    )
    assert "starts on: issues (types [labeled]), push" in text
    assert "job fix (.github/workflows/ci.yml:7): only if github.event.action == 'labeled'" in text
    assert "per group fix-1, a newer run waits" in text
    assert "job other (.github/workflows/ci.yml:11): after fix" in text


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        ("deploy", "per group deploy, a newer run waits"),
        ("{group: deploy, cancel-in-progress: true}", "a newer run cancels the one"),
        ("{group: d, cancel-in-progress: '${{ x }}'}", "cancels the running one if ${{ x }}"),
    ],
)
def test_concurrency_of_the_whole_workflow(summary, rule, expected):
    text = summary(f"on: push\nconcurrency: {rule}\njobs: {{}}\n")
    assert "whole workflow: concurrency" in text and expected in text


def test_times_of_a_schedule(summary):
    assert "schedule (cron 0 3 * * *)" in summary("on:\n  schedule:\n    - cron: '0 3 * * *'\n")


@pytest.mark.parametrize(
    "text", ["", "- a", "on: [", "on: push\njobs: 3", "on: push\njobs:\n  a: 1", "on: {push: 5}"]
)
def test_strange_files_do_no_harm(summary, text):
    assert "ci.yml" in summary(text)


def test_huge_files_stay_short(summary):
    bomb = "a: &a [x, x, x, x, x, x, x, x]\n" + "".join(
        f"{b}: &{b} [{', '.join([f'*{a}'] * 8)}]\n"
        for a, b in zip("abcdefghi", "bcdefghij", strict=True)
    )
    assert len(summary(f"{bomb}on: *j\nconcurrency: *j\njobs:\n  z:\n    if: *j\n")) < 1000
    jobs = "".join(f"  job{n}:\n    if: {'x' * 200}\n" for n in range(100))
    text = summary(f"on: push\njobs:\n{jobs}")
    assert len(text) <= MAX_CHARS + 20 and text.endswith("(shortened)")


def test_a_repo_without_workflows_has_no_such_part(tmp_path):
    (tmp_path / "a.yml").write_text("on: push")
    (tmp_path / "b.yml").write_text("services:\n  jobs:\n    image: x\n")
    assert workflow_summary(RepoReader(tmp_path)) == ""


def test_examples_are_shown_but_not_as_active(tmp_path):
    for name in ("examples/a.yml", "templates/b.yml"):
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).write_text("on: push\njobs:\n  x:\n    concurrency: one\n")
    text = workflow_summary(RepoReader(tmp_path))
    assert "examples/a.yml (not active in this repo" in text and "per group one" in text
    assert "templates/b.yml: the same text" in text
