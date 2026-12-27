import contextlib
import json
from pathlib import Path

import httpx
import pytest
from test_chat import FakeModel
from test_github import BOT, FakeGitHub, act, server  # noqa: F401
from test_local import repo  # noqa: F401
from test_review import review  # noqa: F401

import fixcrew.github
from fixcrew.github import GitHub, run_action


class Stopped:
    """A model during which the job ends."""

    def __init__(self, error=KeyboardInterrupt):
        self.error = error

    def chat(self, *_, **__):
        raise self.error

    embed = chat


@pytest.fixture
def finish(monkeypatch, tmp_path):
    """The last step of the action."""

    def run(server, run_id="55", **event):  # noqa: F811
        file = tmp_path / "event.json"
        file.write_text(json.dumps({"issue": {"number": 7}, **event}))
        environment = {
            "GITHUB_EVENT_PATH": str(file),
            "GITHUB_EVENT_NAME": "issues",
            "GITHUB_REPOSITORY": "me/shop",
            "GITHUB_TOKEN": "token",
            "GITHUB_RUN_ID": run_id,
        }
        for name, value in environment.items():
            monkeypatch.setenv(name, value)
        transport = httpx.MockTransport(server)
        monkeypatch.setattr(
            fixcrew.github, "GitHub", lambda *names: GitHub(*names, transport=transport)
        )
        assert run_action(finish=True) == 0

    return run


@pytest.fixture(autouse=True)
def run_55(monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "55")


def test_cancelled_question_says_so(act, server, finish):  # noqa: F811
    with contextlib.suppress(KeyboardInterrupt):
        act("reader", comment="/ask bu repoyu anlat", model=Stopped())
    assert "🔄" in server.comments[-1]["body"]
    finish(server)
    body = server.comments[-1]["body"]
    assert "**Yarıda kaldı.**" in body and "`/ask`" in body and "🔄" not in body
    assert "https://github.com/me/shop/actions/runs/55" in body
    assert body.startswith("<!-- fixcrew:ask user=reader")  # Still counts for the limit.


def test_cancelled_review_says_so(review, finish):  # noqa: F811
    _, server = review(FakeModel(), user="reader")  # noqa: F811
    with contextlib.suppress(KeyboardInterrupt):
        review(Stopped())
    finish(server)
    assert "write `/review` once more" in server.comments[-1]["body"]


def test_cancelled_fix_can_be_started_again(act, server, finish, monkeypatch):  # noqa: F811
    def stop(*_, on_start, **__):
        on_start("detective")
        raise KeyboardInterrupt

    monkeypatch.setattr(fixcrew.github, "run_crew", stop)
    with contextlib.suppress(KeyboardInterrupt):
        act(label="ai-fix", title="Kargo ücreti yanlış")
    assert "🔄 | Dedektif" in server.comments[0]["body"]
    server.calls.clear()  # As if the job was killed before it could remove the label.
    finish(server, label={"name": "ai-fix"})
    assert "`ai-fix` etiketini yeniden ekle" in server.comments[0]["body"]
    assert ("DELETE", "/issues/7/labels/ai-fix", None) in server.calls


@pytest.mark.parametrize(
    "start", [{"label": "ai-fix"}, {"comment": "/ask what does getSum() take?"}]
)
def test_finished_work_is_never_touched(act, server, finish, start):  # noqa: F811
    act(**start, model=FakeModel("A discount [shop/cart.py:12]"))
    before = json.dumps(server.comments)
    assert "fixcrew:working" not in before
    server.calls.clear()
    finish(server, label={"name": "ai-fix"})
    assert json.dumps(server.comments) == before
    assert {method for method, _, _ in server.calls} == {"GET"}


def test_only_the_own_run_is_closed(server, finish):  # noqa: F811
    mark = "<!-- fixcrew:working run={} lang=en again=/ask -->"
    server.add(f"🔄 {mark.format(54)}", BOT)
    server.add(f"🔄 {mark.format(55)}", "stranger")
    before = json.dumps(server.comments)
    finish(server)
    assert json.dumps(server.comments) == before


def test_the_next_run_closes_very_old_ones(act, server):  # noqa: F811
    mark = "🔄 <!-- fixcrew:working run=1 lang=en again=/ask -->"
    old, new = server.add(mark, BOT), server.add(mark, BOT)
    old["updated_at"], new["updated_at"] = "2026-12-25T07:30:00Z", "2026-12-25T08:30:00Z"
    act(comment="/ask what does getSum() take?", model=FakeModel("ok [shop/cart.py:12]"))
    assert "not finished" in old["body"] and "actions/runs/1)" in old["body"]
    assert new["body"] == mark


def test_unexpected_error_in_a_review_is_shown(review):  # noqa: F811
    _, server = review(FakeModel(), user="reader")  # noqa: F811
    with pytest.raises(RuntimeError):
        review(Stopped(RuntimeError))
    assert "Something unexpected went wrong." in server.comments[-1]["body"]


def test_trouble_with_github_does_not_fail_the_job(finish):
    finish(lambda request: httpx.Response(500, json={}))


def test_the_action_always_runs_the_last_step():
    steps = (Path(__file__).parent.parent / "action.yml").read_text().split("\n    - ")
    assert steps[-1].startswith("if: always()") and "action --finish" in steps[-1]
