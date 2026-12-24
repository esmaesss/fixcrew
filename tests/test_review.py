import json

import httpx
import pytest
from test_chat import FakeModel
from test_github import NOW, FakeGitHub
from test_local import repo  # noqa: F401

from fixcrew.github import ActionRun, GitHub
from fixcrew.review import number_lines

PATCH = (
    "@@ -1,3 +1,3 @@\n a = 1\n-b = 2\n+b = 1 / 0\n c = 3\n@@ -20,2 +20,3 @@\n x = 1\n+y = 2\n z = 3"
)


def finding(start, line, **more):
    data = {"path": "app.py", "start_line": start, "line": line, "problem": "Crash #1"}
    return {**data, "situation": "Always", "suggestion": "", **more}


class ReviewServer(FakeGitHub):
    def __call__(self, request):
        path = request.url.path.removeprefix("/repos/me/shop")
        if path == "/pulls/7":
            return httpx.Response(200, json={"head": {"sha": "head1"}})
        if path == "/pulls/7/files":
            files = [
                {"filename": "app.py", "status": "modified", "patch": PATCH},
                {"filename": ".env", "status": "added", "patch": "@@ -0,0 +1 @@\n+KEY=top-secret"},
            ]
            return httpx.Response(200, json=files)
        return super().__call__(request)


@pytest.fixture
def review(repo, tmp_path):  # noqa: F811
    server = ReviewServer()

    def run(model, user="dev"):
        event = {
            "action": "labeled",
            "sender": {"login": user, "type": "User"},
            "label": {"name": "ai-review"},
            "pull_request": {"number": 7, "title": "Change b", "body": None},
            "repository": {"private": False, "default_branch": "main"},
        }
        github = GitHub("me/shop", "token", transport=httpx.MockTransport(server))
        file = tmp_path / "index.sqlite"
        done = ActionRun(
            "pull_request_target", event, repo, github, client=model, index_file=file,
            now=lambda: NOW,
        ).handle()  # fmt: skip
        return done, server

    return run


def test_lines_get_their_new_numbers():
    text, hunks = number_lines(PATCH)
    assert "    2 +b = 1 / 0" in text and "      -b = 2" in text
    assert hunks == [{1, 2, 3}, {20, 21, 22}]


def test_findings_become_suggestions_and_never_an_approval(review):
    answer = {"summary": "One crash", "findings": [finding(2, 2, suggestion="b = 1\n")]}
    model = FakeModel(("submit", answer))
    done, server = review(model)
    assert done == "Reviewed: 1 findings"
    (sent,) = server.sent("/pulls/7/reviews")
    assert sent["event"] == "COMMENT" and sent["commit_id"] == "head1"
    (comment,) = sent["comments"]
    assert comment["line"] == 2 and "```suggestion\nb = 1\n```" in comment["body"]
    assert "#1" not in comment["body"]
    assert "top-secret" not in json.dumps(model.requests[0][1])


@pytest.mark.parametrize("lines", [(9, 9), (3, 20), (3, 2)])
def test_lines_outside_the_change_are_sent_back(review, lines):
    bad = ("submit", {"summary": "s", "findings": [finding(*lines)]})
    model = FakeModel(bad, ("submit", {"summary": "Looks right", "findings": []}))
    done, server = review(model)
    assert done == "Reviewed: 0 findings" and not server.sent("/pulls/7/reviews")
    assert "not inside one block" in model.requests[1][1][-1]["content"]


def test_only_write_access_can_start_a_review(review):
    done, server = review(FakeModel(), user="reader")
    assert done.startswith("Stopped") and not server.comments
