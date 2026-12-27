import json
from pathlib import Path

import pytest
import yaml
from test_index import Embedder
from test_local import repo  # noqa: F401

import fixcrew.github
from fixcrew.github import build_index, open_index, run_action

ROOT = Path(__file__).parent.parent


@pytest.fixture
def build(repo, tmp_path):  # noqa: F811
    def run(model=None, private=False):
        model = model or Embedder()
        event = {"repository": {"private": private, "default_branch": "main"}}
        return build_index(
            event, repo, client=model, file=tmp_path / "action.sqlite",
            clock=model.clock, sleep=model.sleep,
        )  # fmt: skip

    return run


def test_only_a_changed_index_is_stored_again(build, repo):  # noqa: F811
    assert build() == ("Index: complete", True)
    model = Embedder()
    assert build(model) == ("Index: complete", False) and not model.sent
    (repo / "shop" / "new.py").write_text("def brand_new():\n    return 1\n")
    assert build(model) == ("Index: complete", True)
    assert model.sent and all("new.py" in text for text in model.sent)


def test_unfinished_index_is_stored_and_continued(build):
    line, changed = build(Embedder(daily=20, biggest=20))
    assert "left for the next push" in line and changed
    model = Embedder()
    assert build(model) == ("Index: complete", True)


def test_private_code_is_not_sent_without_permission(build, repo):  # noqa: F811
    model = Embedder()
    line, changed = build(model, private=True)
    assert "private" in line and not changed and not model.sent
    (repo / ".fixcrew.yml").write_text("allow_private: true\n")
    assert build(model, private=True)[1]


def test_damaged_file_is_built_again(repo, tmp_path):  # noqa: F811
    file = tmp_path / "action.sqlite"
    file.write_bytes(b"not a database" * 1000)
    index = open_index(repo, file)
    assert index.symbols("getSum")
    index.close()


@pytest.mark.parametrize("changed", [True, False])
def test_push_tells_the_next_step_whether_to_store(monkeypatch, tmp_path, changed):
    (tmp_path / "event.json").write_text("{}")
    for name, value in {
        "GITHUB_EVENT_PATH": str(tmp_path / "event.json"),
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REPOSITORY": "me/shop",
        "GITHUB_TOKEN": "token",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(fixcrew.github, "build_index", lambda *_: ("Index: complete", changed))
    assert run_action() == 0
    assert (tmp_path / "output").read_text() == f"index-changed={json.dumps(changed)}\n"


def test_the_action_reads_and_stores_the_same_file():
    steps = yaml.safe_load((ROOT / "action.yml").read_text())["runs"]["steps"]
    cache = {s["uses"].split("@")[0]: s for s in steps if "actions/cache" in s.get("uses", "")}
    restore, save = cache["actions/cache/restore"], cache["actions/cache/save"]
    assert restore["with"]["path"] == save["with"]["path"]
    assert save["with"]["key"].startswith(restore["with"]["restore-keys"])
    assert save["if"] == "steps.fixcrew.outputs.index-changed == 'true'"
    assert any(step.get("id") == "fixcrew" for step in steps)


def test_only_the_default_branch_is_indexed_without_any_right_to_write():
    jobs = yaml.safe_load((ROOT / "examples/workflow/fixcrew.yml").read_text())["jobs"]
    assert "default_branch" in jobs["index"]["if"]
    assert jobs["index"]["permissions"] == {"contents": "read"}
    assert all(
        "github.event_name == 'issue" in jobs[name]["if"] for name in jobs.keys() - {"index"}
    )
