import json

import httpx
import pytest
from test_chat import FakeModel
from test_github import NOW, FakeGitHub
from test_local import repo  # noqa: F401

from fixcrew.github import ActionRun, GitHub
from fixcrew.review import keep_indentation, number_lines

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

    def run(model, user="dev", comment="/review", title="Change b", is_pull=True):
        event = {
            "action": "created",
            "sender": {"login": user, "type": "User"},
            "comment": {"id": 1, "body": comment},
            "issue": {"number": 7, "title": title, "body": None},
            "repository": {"private": False, "default_branch": "main"},
        }
        if is_pull:
            event["issue"]["pull_request"] = {"url": "https://api.github.com/pulls/7"}
        github = GitHub("me/shop", "token", transport=httpx.MockTransport(server))
        file = tmp_path / "index.sqlite"
        done = ActionRun(
            "issue_comment", event, repo, github, client=model, index_file=file,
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
    assert "PR review: 1 finding\n" in server.comments[0]["body"]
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


def test_review_needs_the_exact_command_and_a_pull_request(review):
    done, server = review(FakeModel(), comment="/reviewer please")
    assert done == "Nothing to do" and not server.comments
    done, server = review(FakeModel(), is_pull=False)
    assert "not a pull request" in done and "only works in" in server.comments[0]["body"]


def test_an_english_review_of_a_turkish_pull_request_is_sent_back(review):
    english = ("submit", {"summary": "One crash", "findings": [finding(2, 2)]})
    problem = finding(2, 2, problem="Sıfıra bölünüyor", situation="Her çağrıda")
    model = FakeModel(english, ("submit", {"summary": "Bir çökme", "findings": [problem]}))
    _, server = review(model, title="Bölme hatası düzeltildi mi")
    assert "in Turkish" in model.requests[0][1][-1]["content"]
    (sent,) = server.sent("/pulls/7/reviews")
    assert "Sıfıra bölünüyor" in sent["comments"][0]["body"]


@pytest.mark.parametrize(
    ("suggestion", "fixed"),
    [
        ("if b:\n    c = 1", "    if b:\n        c = 1"),
        ("    b = 1", "    b = 1"),
        ("", ""),
    ],
)
def test_missing_indentation_is_added(suggestion, fixed):
    text, _ = number_lines("@@ -1,2 +1,2 @@\n def f():\n-    b = 2\n+    b = 3")
    assert keep_indentation(suggestion, text, 2) == fixed
    assert keep_indentation("x = 1", text, 1) == "x = 1"
