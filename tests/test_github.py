import contextlib
import json
import re
from datetime import UTC, datetime

import httpx
import pytest
from test_chat import FakeModel, expert
from test_local import ShopAgents, git, repo  # noqa: F401

from fixcrew.demo import DemoSandbox
from fixcrew.github import BOT, ActionRun, GitHub, asked_in_issue, safe, with_links

NOW = datetime(2026, 12, 25, 9, tzinfo=UTC)


class FakeGitHub:
    """Keeps comments and pull requests in memory."""

    def __init__(self):
        self.permissions = {"owner": "admin", "dev": "write", "triager": "read", "reader": "read"}
        self.comments = []
        self.calls = []
        self.pulls_allowed = True
        self.open_pulls = []
        self.pull = {}  # The one that `/fix` is about.
        self.reviews = []
        self.moved_to = None  # Somebody else's commit, which appears before ours.

    def add(self, body, user, day="2026-12-25"):
        comment = {
            "id": len(self.comments) + 1,
            "body": body,
            "user": {"login": user},
            "created_at": f"{day}T08:00:00Z",
        }
        self.comments.append(comment)
        return comment

    def __call__(self, request):
        path = request.url.path.removeprefix("/repos/me/shop")
        data = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, data))
        if path.startswith("/collaborators/"):
            level = self.permissions.get(path.split("/")[2])
            if level is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"permission": level})
        if path.startswith("/pulls/7"):
            return self.about_pull(path.removeprefix("/pulls/7"))
        if path.endswith("/comments"):
            if request.method == "GET":
                return httpx.Response(200, json=self.comments)
            return httpx.Response(201, json=self.add(data["body"], BOT))
        if path.startswith("/issues/comments/"):
            self.comments[int(path.split("/")[-1]) - 1]["body"] = data["body"]
            return httpx.Response(200, json={})
        if path.startswith("/git/refs/heads/"):
            if self.moved_to:
                self.pull["head"]["sha"] = self.moved_to
                return httpx.Response(422, json={"message": "Update is not a fast forward"})
            return httpx.Response(200, json={})
        if path.startswith("/git/commits/"):
            return httpx.Response(200, json={"tree": {"sha": "tree-of-first"}})
        if path.startswith("/git/"):
            return httpx.Response(201, json={"sha": "abcdef1234567890"})
        if path == "/pulls" and request.method == "GET":
            return httpx.Response(200, json=self.open_pulls)
        if path == "/pulls":
            if not self.pulls_allowed:
                return httpx.Response(403, json={"message": "not permitted"})
            return httpx.Response(201, json={"html_url": "https://github.com/me/shop/pull/9"})
        return httpx.Response(200, json=[])

    def about_pull(self, path):
        if path == "/files":
            patch = "+++ LIMIT = 100"
            names = ("shop/cart.py", ".env")
            files = [{"filename": name, "status": "modified", "patch": patch} for name in names]
            return httpx.Response(200, json=files)
        if path == "/comments":
            comment = {
                "created_at": "2026-12-25T07:00:00Z",
                "user": {"login": "dev"},
                "path": "shop/cart.py",
                "line": 16,
                "body": "Why this limit?",
            }
            return httpx.Response(200, json=[comment])
        return httpx.Response(200, json=self.reviews if path == "/reviews" else self.pull)

    def sent(self, path):
        return [data for method, called, data in self.calls if called == path and method == "POST"]


@pytest.fixture
def server():
    return FakeGitHub()


@pytest.fixture
def act(repo, server, tmp_path):  # noqa: F811
    def run(
        user="dev",
        *,
        label=None,
        comment=None,
        opened=None,
        private=False,
        model=None,
        title="Shipping",
    ):
        event = {
            "action": "labeled" if label else "opened" if opened is not None else "created",
            "sender": {"login": user, "type": "User"},
            "issue": {"number": 7, "title": title, "body": opened or "It is wrong"},
            "repository": {"private": private, "default_branch": "main"},
        }
        if label:
            event["label"] = {"name": label}
        if comment:
            event["comment"] = server.add(comment, user)
        sandbox = DemoSandbox()
        sandbox.runs = 5

        def make_agents(index, client, settings, runner, on_use):
            agents = ShopAgents(repo, lambda *_: None)
            agents.fallbacks = lambda: ["coder: other/model"]
            return agents

        return ActionRun(
            "issues" if label or opened is not None else "issue_comment",
            event,
            repo,
            GitHub("me/shop", "token", transport=httpx.MockTransport(server)),
            client=model or FakeModel(),
            make_agents=make_agents,
            make_sandbox=lambda _, runner: contextlib.nullcontext(sandbox),
            index_file=tmp_path / "action.sqlite",
            now=lambda: NOW,
        ).handle()

    return run


def test_fix_opens_a_pull_request_and_explains_it(act, server, repo):  # noqa: F811
    assert act(label="ai-fix").startswith("pull_request")
    (pull,) = server.sent("/pulls")
    assert pull["body"].startswith("Fixes #7") and not pull["draft"] and pull["base"] == "main"
    assert "Why is it a bug?" in pull["body"] and "other/model" in pull["body"]
    assert "2 extra tests by the Critic" in pull["body"]
    (tree,) = server.sent("/git/trees")
    assert [entry["path"] for entry in tree["tree"]] == ["shop/cart.py", "tests/test_issue_1.py"]
    assert ("DELETE", "/issues/7/labels/ai-fix", None) in server.calls
    assert len(server.comments) == 1 and "/pull/9" in server.comments[0]["body"]
    assert git(repo, "status", "--porcelain") == ""


def test_live_comment_shows_every_agent(act, server):
    act(label="ai-fix", title="Kargo ücreti yanlış")
    shown = [data["body"] for method, _, data in server.calls if method == "PATCH"]
    coding = next(body for body in shown if "| 🔄 | Kodcu" in body)
    assert "Deneme: 1" in coding and "| ✅ | Dedektif" in coding and "| ⏳ | Testçi" in coding


@pytest.mark.parametrize("user", ["triager", "reader", "stranger"])
def test_only_write_access_can_start_a_fix(act, server, user):
    assert act(user, label="ai-fix").startswith("Stopped")
    assert not server.comments and not server.sent("/pulls")


def test_private_repo_needs_permission_in_the_settings(act, server, repo):  # noqa: F811
    assert act(label="ai-fix", private=True) == "Stopped: private repo"
    assert "allow_private: true" in server.comments[0]["body"]
    (repo / ".fixcrew.yml").write_text("allow_private: true\n")
    assert act(label="ai-fix", private=True).startswith("pull_request")


def test_an_open_fix_is_not_repeated(act, server):
    def pull(branch, home="me/shop"):
        head = {"ref": branch, "repo": {"full_name": home} if home else None}
        return {"head": head, "html_url": "https://github.com/me/shop/pull/3"}

    server.open_pulls = [pull("fixcrew/issue-7-abc", "you/shop"), pull("fixcrew/issue-70-abc")]
    server.open_pulls.append(pull("fixcrew/issue-7-abc", None))
    assert act(label="ai-fix").startswith("pull_request")
    server.open_pulls.append(pull("fixcrew/issue-7-abc"))
    assert act(label="ai-fix") == "Stopped: there is an open pull request"
    body = server.comments[-1]["body"]
    assert "/pull/3" in body and "`/fix <" in body and "fixcrew:fix" not in body
    assert ("DELETE", "/issues/7/labels/ai-fix", None) in server.calls


def test_plan_waits_for_approval(act, server, repo):  # noqa: F811
    (repo / ".fixcrew.yml").write_text("require_plan_approval: true\n")
    assert act(label="ai-fix").startswith("awaiting_plan_approval")
    assert act("reader", label="ai-fix-approved").startswith("Stopped")
    assert not server.sent("/pulls")
    assert act(label="ai-fix-approved").startswith("pull_request")


def test_a_plan_in_a_strangers_comment_is_not_used(act, server, repo):  # noqa: F811
    (repo / ".fixcrew.yml").write_text("require_plan_approval: true\n")
    act(label="ai-fix")
    server.comments[0]["user"]["login"] = "stranger"
    assert act(label="ai-fix-approved") == "Stopped: no plan"


def test_missing_right_to_open_pull_requests_is_explained(act, server):
    server.pulls_allowed = False
    act(label="ai-fix")
    assert "Allow GitHub Actions to create" in server.comments[0]["body"]


def test_question_gets_an_answer_with_links(act, server, repo):  # noqa: F811
    model = FakeModel("Takes `discount` [shop/cart.py:12]. Thanks @dev")
    assert (
        act("reader", comment="/ask what does getSum() take?", model=model) == "Answered (search)"
    )
    body = server.comments[-1]["body"]
    commit = git(repo, "rev-parse", "HEAD")
    assert f"https://github.com/me/shop/blob/{commit}/shop/cart.py#L12" in body
    assert "@dev" not in body
    assert re.search(r"<sub>Time: \d+ s · Token: \d+ · Model: [^/]+</sub>$", body)


def test_answer_without_a_model_says_so(act, server):
    question = "/ask hangi programlama dili kullanılmış?"
    assert act("reader", opened=question) == "Answered (count)"
    assert server.comments[-1]["body"].endswith("Token: 0 · Model: kullanılmadı</sub>")
    assert "<sub>" not in remembered(server, question)[0][1]


def test_earlier_questions_of_the_issue_are_remembered(act):
    act(comment="/ask what does getSum() take?", model=FakeModel("A discount [shop/cart.py:12]"))
    model = FakeModel("Cents [shop/cart.py:13]")
    act(comment="/ask what does getSum() return?", model=model)
    texts = [message["content"] for message in model.requests[0][1]]
    assert texts[1] == "what does getSum() take?" and "A discount" in texts[2]


@pytest.mark.parametrize(
    ("title", "body", "question"),
    [
        ("Question", "/ask what does getSum() take?", "what does getSum() take?"),
        ("/ask what does it do?", None, "what does it do?"),
        ("/ask what does it do?", "In short", "what does it do?\n\nIn short"),
        ("/ask what?", "/ask in short", "what?\n\nin short"),
        ("What does it do?", "/ask", "What does it do?"),
        ("/ask", "What does it do?", "What does it do?"),
        ("/ask", "/ask", ""),
        ("Bug", "Please /ask somebody", ""),
        ("/asking", None, ""),
    ],
)
def test_question_in_a_new_issue(title, body, question):
    assert asked_in_issue({"title": title, "body": body}) == question


def test_new_issue_is_answered_and_remembered(act, server):
    first = "/ask what does getSum() take?"
    model = FakeModel("A discount [shop/cart.py:12]")
    assert act("reader", opened=first, model=model) == "Answered (search)"
    assert "question=0 -->" in server.comments[0]["body"]
    assert not any("closed" in str(data) for _, _, data in server.calls)
    # A later comment knows the question of the issue.
    turns = remembered(server, first)
    assert turns[0][0] == "what does getSum() take?" and "A discount" in turns[0][1]


def remembered(server, body):
    github = GitHub("me/shop", "token", transport=httpx.MockTransport(server))
    event = {"issue": {"number": 7, "title": "Question", "body": body}}
    return ActionRun("issue_comment", event, None, github)._earlier_turns(99)


def test_new_issue_follows_the_same_limits(act, server, repo):  # noqa: F811
    question = "/ask what does getSum() take?"
    assert act("stranger", opened=question).startswith("Stopped")
    assert act("reader", opened=question, private=True) == "Stopped: private repo"
    assert act("reader", opened="It is broken") == "Nothing to do"
    for number in range(5):
        server.add(f"<!-- fixcrew:ask user=reader question={number} -->", BOT)
    assert act("reader", opened=question) == "Stopped: daily limit"


def test_a_question_does_not_find_itself(server):
    issues = [{"number": n, "title": "getSum", "body": "", "state": "open"} for n in (7, 8)]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=issues))
    event = {"issue": {"number": 7, "title": "", "body": ""}}
    run = ActionRun("issues", event, None, GitHub("me/shop", "token", transport=transport))
    assert "#7" not in run._issue_search(0).run(words="getSum")
    assert "#7" in run._issue_search(5).run(words="getSum")


def test_questions_are_limited_per_person_and_day(act, server):
    for day, count in (("2026-12-24", 9), ("2026-12-25", 5)):
        for number in range(count):
            server.add(f"<!-- fixcrew:ask user=reader question={number} -->", BOT, day)
    assert act("reader", comment="/ask what does getSum() take?") == "Stopped: daily limit"
    model = FakeModel("ok [shop/cart.py:12]")
    assert act("dev", comment="/ask what does getSum() take?", model=model).startswith("Answered")


def test_marks_written_by_people_do_not_count(act, server):
    for number in range(40):
        server.add(f"<!-- fixcrew:ask user=dev question={number} -->", "stranger")
    model = FakeModel("ok [shop/cart.py:12]")
    assert act("dev", comment="/ask what does getSum() take?", model=model).startswith("Answered")


def test_asking_can_be_limited_to_write_access(act, server, repo):  # noqa: F811
    (repo / ".fixcrew.yml").write_text("ask_permission: write\n")
    assert act("reader", comment="/ask x").startswith("Stopped: reader needs write")


def test_other_comments_are_ignored(act, server):
    assert act(comment="please /ask") == act(comment="/asking") == "Nothing to do"


def test_model_text_cannot_ping_close_or_forge():
    text = safe("closes #5 @someone <!-- fixcrew:plan AAAA -->")
    assert "#5" not in text and "@someone" not in text and "<!--" not in text
    assert safe("use `@app.get`\n```\n@x\n```") == "use `@app.get`\n```\n@x\n```"


def test_links_point_to_the_commit():
    assert with_links("[a.py:1-2]", "o/r", "c") == (
        "[`a.py:1-2`](https://github.com/o/r/blob/c/a.py#L1-L2)"
    )


def test_notes_of_ours_are_not_part_of_the_memory(server):
    link = "[`a.py:3`](https://github.com/me/shop/blob/old/a.py#L3)"
    note = "*Worked out by reading, not run.*"
    for number, (question, text) in enumerate(
        [
            ("new", f"Adds {link}\n<!-- fixcrew:end -->\n\n{note}\n\n<sub>Time</sub>"),
            ("old", f"Adds {link}\n\n{note}\n\n<sub>Time</sub>"),
            ("failed", "**I cannot answer right now**: down"),
        ]
    ):
        server.add(f"/ask {question}", "dev")
        server.add(f"<!-- fixcrew:ask user=dev question={2 * number + 1} -->\n{text}", BOT)
    assert remembered(server, "b") == [("new", "Adds [a.py:3]"), ("old", "Adds [a.py:3]")]


def test_a_copied_note_is_shown_once(act, server):
    note = "*Kod okunarak çıkarıldı, çalıştırılmadı.*"
    read = ("read_file", {"path": "shop/cart.py"})
    final = expert(f"Toplar.\n\n{note}", [("shop/cart.py", 14, 14)], followed_code=True)
    act(comment="/ask bu repoyu anlat", model=FakeModel(read, final))
    assert server.comments[-1]["body"].count(note) == 1
