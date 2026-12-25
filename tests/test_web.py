import json

import pytest
from fastapi.testclient import TestClient
from test_local import NoModels, git, repo, workspace  # noqa: F401

from fixcrew.web.server import create_app

HEADERS = {"X-FixCrew": "1"}


@pytest.fixture
def web(workspace):  # noqa: F811
    return TestClient(create_app(workspace), base_url="http://localhost:8765")


def test_page_and_pictures_are_served(web):
    page = web.get("/")
    assert "FixCrew" in page.text and "script-src" not in page.headers["content-security-policy"]
    for name in ("detective", "planner", "coder", "tester", "critic", "guide", "tunnel"):
        assert web.get(f"/static/crew/{name}.svg").status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {**HEADERS, "Origin": "https://evil.example"},
        {**HEADERS, "Origin": "null"},
        {**HEADERS, "Host": "evil.example"},
    ],
)
def test_other_websites_cannot_use_it(web, workspace, headers):  # noqa: F811
    assert web.post("/api/consent", headers=headers).status_code == 403
    assert not workspace.consent


def test_other_host_names_cannot_read(web):
    assert web.get("/api/status", headers={"Host": "evil.example"}).status_code == 403


def test_consent_comes_first(web):
    reply = web.post("/api/ask", headers=HEADERS, json={"question": "x"})
    assert reply.status_code == 409 and reply.json()["consent"] is True


def test_question_is_answered_step_by_step(web, workspace):  # noqa: F811
    workspace.give_consent()
    question = {"question": "en çok hangi dil kullanılmış?"}
    reply = web.post("/api/ask", headers=HEADERS, json=question)
    events = [json.loads(line) for line in reply.text.splitlines()]
    assert events[0] == {"progress": "way", "detail": "count"}
    assert "Python" in events[-1]["answer"]["text"]
    assert web.get(f"/api/chats/{events[-1]['chat_id']}").json()["turns"]


def test_a_failed_question_is_reported(web, workspace):  # noqa: F811
    workspace.give_consent()
    reply = web.post("/api/ask", headers=HEADERS, json={"question": "bu repoyu anlat"})
    assert "no models" in json.loads(reply.text.splitlines()[-1])["error"]


def test_change_needs_both_steps(web, workspace, repo):  # noqa: F811
    workspace.give_consent()
    run = workspace.start_run("Bug", wait=True)
    assert web.post(f"/api/runs/{run.id}/apply", headers=HEADERS).status_code == 404
    first = web.post(f"/api/runs/{run.id}/prepare/apply", headers=HEADERS).json()
    assert git(repo, "log", "--format=%s").splitlines() == ["start"]
    done = web.post("/api/confirm", headers=HEADERS, json={"token": first["token"]}).json()
    assert done["commit"] == git(repo, "rev-parse", "HEAD")


def test_unknown_things_are_not_found(web):
    assert web.get("/api/runs/000000000000").status_code == 404
    assert web.get("/api/chats/..%2f..%2fconsent").status_code == 404


def test_keys_are_never_shown(web, workspace):  # noqa: F811
    workspace.client.keys = {"nvidia": "top-secret"}
    reply = web.get("/api/status")
    assert reply.json()["keys"] == {"nvidia": True, "gemini": False}
    assert "top-secret" not in reply.text
