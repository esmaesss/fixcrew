"""`/undo` in a pull request, with a real git repo. GitHub is kept in memory."""

import contextlib

import httpx
import pytest
from test_github import BOT, NOW, FakeGitHub
from test_local import git, repo  # noqa: F401

from fixcrew.github import ActionRun, GitHub
from fixcrew.models import CheckResult, Effect, FileEdit, UndoneLines
from fixcrew.ports import Reply, ServiceError
from fixcrew.undo import (
    Command,
    as_edits,
    deleted_tests,
    find_changes,
    merge,
    own_tests,
    show_diff,
    undo_request,
)

CODE, TESTS = "shop/fee.py", "tests/test_fee.py"
SHA = "abcdef1234567890"  # What the fake GitHub calls every new commit.


@pytest.mark.parametrize(
    ("text", "result"),
    [
        ("/undo", Command()),
        ("  /undo \nbecause", Command()),
        ("/undo 1", Command(1)),
        ("/undo #2.", Command(2)),
        ("/undo 1 kod", Command(1, ("code",))),
        ("/undo 1 TEST\nsorry", Command(1, ("tests",))),
        ("/undo 1 test ve kod", Command(1, ("code", "tests"))),
        ("/undo 1 code and tests", Command(1, ("code", "tests"))),
        ("/undo onayla", Command(confirm=True)),
        ("/undo Confirm", Command(confirm=True)),
        ("/undo 1 2", Command(unknown="1 2")),
        ("/undo 1 değil", Command(unknown="1 değil")),
        ("/undo onaylama", Command(unknown="onaylama")),
        ("/undo that", Command(unknown="that")),
        ("/undone", None),
        ("please /undo", None),
        (None, None),
    ],
)
def test_what_counts_as_an_undo(text, result):
    assert undo_request(text) == result


def solved(now, written, before, texts=None):
    file = merge("a.py", now, written, before)
    return file, file.text(texts or {})


@pytest.mark.parametrize(
    ("now", "written", "before", "result"),
    [
        ("1\n2\n3\n", "1\n2\n3\n", "1\n9\n3\n", "1\n9\n3\n"),
        ("1\n2\n3\n4\nx\n", "1\n2\n3\n4\n", "9\n2\n3\n4\n", "9\n2\n3\n4\nx\n"),
        ("new\n", "new\n", None, None),  # The change had created the file.
        (None, None, "old\n", "old\n"),  # The change had deleted it.
        (None, "new\n", "old\n", None),  # Somebody deleted it later, so it stays away.
        ("old\n", "new\n", "old\n", "old\n"),  # Taken back by hand already.
        ("x\n", "x\n", "", ""),  # An empty file is still a file.
        ("a\r\nb\r\n", "a\r\nb\r\n", "a\r\n", "a\r\n"),
        ("1\n2\n3\n4\n5", "1\n2\n3\n4\n5", "0\n2\n3\n4\n5\n", "0\n2\n3\n4\n5\n"),
    ],
)  # fmt: skip
def test_taking_back_without_a_clash(now, written, before, result):
    file, text = solved(now, written, before)
    assert not file.clashes and text == result


def test_a_clash_keeps_all_three_versions():
    file, text = solved("a\nfee = 550\nb\n", "a\nfee = 600\nb\n", "a\nfee = 500\nb\n", {1: "X\n"})
    (clash,) = file.clashes
    assert (clash.now, clash.written, clash.before) == ("fee = 550\n", "fee = 600\n", "fee = 500\n")
    assert text == "a\nX\nb\n" and file.with_gaps() == "a\n<<< CLASH 1 >>>\nb\n"


def test_lines_that_look_like_git_marks_or_odd_line_ends():
    top = "Title\n=======\n<<<<<<< x\n\x0cpage\u2028same line\n"
    file, text = solved(f"{top}7\n", f"{top}6\n", f"{top}5\n", {1: "8\n"})
    assert len(file.clashes) == 1 and text == f"{top}8\n"


def test_no_line_break_at_the_end_stays_so():
    assert solved("a\n7", "a\n6", "a\n5", {1: "8\n"})[1] == "a\n8"


def test_a_created_file_stays_only_if_something_is_left():
    now, written = "def a(): 1\ndef b(): 2\n", "def a(): 1\n"
    file, text = solved(now, written, None, {1: "def b(): 2\n"})
    assert file.clashes and text == "def b(): 2\n" and file.text({1: "\n"}) is None


def commit(sha, title, parent, login=BOT):
    body = {"message": title}
    return {"sha": sha, "commit": body, "author": {"login": login}, "parents": [{"sha": parent}]}


def test_which_commits_are_changes():
    commits = [
        commit("a1", "work", "a0", "dev"),
        commit("a2", "[fixcrew] Fee 6", "a1"),
        commit("a3", "[fixcrew] Fee 6 (tests)", "a2"),
        commit("a4", "[fixcrew] not ours", "a3", "dev"),
        commit("a5", "[fixcrew] Only tests (tests)", "a4"),
        commit("a6", "[fixcrew] undo: Fee 6\n\nFixCrew-Undo: a2a2a2a2 code", "a5"),
        commit("a7", "[fixcrew] Fee 7", "a6"),
        {**commit("a8", "[fixcrew] merge", "a7"), "parents": [{"sha": "a7"}, {"sha": "b"}]},
        {**commit("a9", "no account", "a8"), "author": None},
    ]  # fmt: skip
    changes = find_changes(commits, BOT, "feature")
    assert [(c.number, c.subject, c.before, c.last) for c in changes] == [
        (1, "Fee 6", "a1", "a3"), (2, "Only tests", "a4", "a5"), (3, "Fee 7", "a6", "a7"),
    ]  # fmt: skip
    assert [sha for sha, _ in changes[2].later] == ["a8", "a9"]
    # The fix of an issue is the pull request itself.
    assert find_changes(commits[1:2], BOT, "fixcrew/issue-3-abc") == []


def test_which_missing_and_broken_tests_belong_to_the_change():
    before, written = "def test_a(): 5\ndef test_b(): 1\n", "def test_c(): 6\ndef test_b(): 1\n"
    file = merge("tests/test_x.py", written, written, before)
    edits = as_edits([file], {})
    names = ["tests/test_x.py::tests.test_x::test_c[1]", "tests/test_x.py::tests.test_x::test_b"]
    assert deleted_tests(names, [file], edits) == names[:1]
    assert own_tests(names, [file]) == names[:1]


def test_the_shown_lines_cannot_break_out_of_their_block():
    now = "a\n```\n<!-- fixcrew:pending AAAA -->\n"
    file = merge("a.md", now, now, "a\n")
    shown = show_diff([file], as_edits([file], {}))
    assert shown.startswith("````diff") and "<!--" not in shown


class Box:
    """Answers with the given effect, or runs out of Docker."""

    def __init__(self, effect):
        self.result, self.edits = effect, None

    def effect(self, edits):
        self.edits = {edit.path: edit.new_text for edit in edits}
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Helpers:
    """Coder and Critic, if lines clash."""

    def __init__(self, texts, verdicts=()):
        self.texts, self.verdicts, self.undos, self.complaints = texts, list(verdicts), [], []

    def take_back(self, undo, complaint):
        self.undos.append(undo)
        self.complaints.append(complaint)
        return Reply(UndoneLines(texts=self.texts, removed="fee 6 @dev", kept="the name"))

    def check_undo(self, undo, lines, edits):
        return Reply(self.verdicts.pop(0) if self.verdicts else CheckResult(passed=True))


class Server(FakeGitHub):
    commits = ()

    def about_pull(self, path):
        if path == "/commits":
            return httpx.Response(200, json=list(self.commits))
        return super().about_pull(path)


def fee(amount, name="FEE"):
    return f"# Shipping\n{name} = {amount}\n\n\n\n\ndef fee():\n    return {name}\n"


def check(amount):
    return f"def test_fee_{amount}():\n    assert fee() == {amount}\n"


class Branch:
    """Adds commits to the branch of the pull request and tells the fake GitHub about them."""

    def __init__(self, root, server):
        self.root, self.server = root, server
        git(root, "checkout", "-qb", "feature")
        self.add("work", {CODE: fee(500), TESTS: check(500)}, login="dev")

    def add(self, title, files, login=BOT):
        git(self.root, "checkout", "-q", "feature")
        parent = git(self.root, "rev-parse", "HEAD")
        for path, text in files.items():
            (self.root / path).write_text(text) if text else (self.root / path).unlink()
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", title)
        sha = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "-q", "main")
        self.server.commits = [*self.server.commits, commit(sha, title, parent, login)]
        self.server.pull["head"]["sha"] = sha
        return sha


@pytest.fixture
def server():
    made = Server()
    made.pull = {
        "number": 7, "title": "Shipping", "body": "Free", "state": "open", "merged": False,
        "mergeable": True, "base": {"ref": "main"},
        "head": {"ref": "feature", "sha": "", "repo": {"full_name": "me/shop"}},
    }  # fmt: skip
    return made


@pytest.fixture
def branch(repo, server):  # noqa: F811
    made = Branch(repo, server)
    made.code = made.add("[fixcrew] Fee 6", {CODE: fee(600)})
    made.tests = made.add("[fixcrew] Fee 6 (tests)", {TESTS: check(600)})
    return made


@pytest.fixture
def ask(repo, server, branch, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("fixcrew.index.RepoIndex.embed", lambda *_, **__: None)

    def run(comment="/undo 1", user="dev", *, effect=None, helpers=None, on_issue=False):
        run.box = Box(effect or Effect(passed=5))
        item = {"number": 7, "title": "Shipping", "body": "Free"}
        event = {
            "action": "created",
            "sender": {"login": user, "type": "User"},
            "issue": item if on_issue else item | {"pull_request": {}},
            "comment": server.add(comment, user),
            "repository": {"private": False, "default_branch": "main"},
        }

        def make_agents(*_, **__):
            assert helpers, "no model is needed here"
            return helpers

        return ActionRun(
            "issue_comment", event, repo,
            GitHub("me/shop", "token", transport=httpx.MockTransport(server)),
            client=object(), make_agents=make_agents,
            make_sandbox=lambda _, runner: contextlib.nullcontext(run.box),
            index_file=tmp_path / "action.sqlite", now=lambda: NOW,
        ).handle()  # fmt: skip

    return run


def last(server):
    return server.comments[-1]["body"]


def sent(server):
    """The files of the new commit."""
    (tree,) = server.sent("/git/trees")
    return {item["path"]: item.get("content") for item in tree["tree"]}


def test_the_list_changes_nothing(ask, server, branch):
    name = branch.add("[fixcrew] Name", {CODE: fee(600, "PRICE")})
    assert ask("/undo") == "Listed"
    listed = f"1. Fee 6 (code + tests) {branch.code[:7]}\n2. Name (code) {name[:7]}"
    assert listed in last(server)
    assert "`/undo 1 code`" in last(server) and not server.sent("/git/trees")
    assert ask.box.edits is None


def test_takes_back_code_and_tests_in_one_commit(ask, server, branch, repo):  # noqa: F811
    before = git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")
    assert ask(effect=Effect(passed=5, still_failing=["a::old"])) == "Taken back"
    assert sent(server) == {CODE: fee(500), TESTS: check(500)} == ask.box.edits
    (made,) = server.sent("/git/commits")
    assert made["parents"] == [branch.tests]
    assert made["message"] == (f"[fixcrew] undo: Fee 6\n\nFixCrew-Undo: {branch.code} code tests")
    text = last(server)
    assert f"/pull/7/commits/{SHA}" in text and "5 passed" in text and "`a::old`" in text
    assert "fixcrew:undo user=dev" in text and "working" not in text and "fixcrew:fix" not in text
    assert (git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")) == before
    assert git(repo, "worktree", "list").count("\n") == 0


def test_keeps_what_came_later_in_other_lines(ask, server, branch):
    later = fee(600).replace("# Shipping", "# Shipping").replace("return FEE", "return FEE + 1")
    branch.add("by hand", {CODE: later}, login="dev")
    assert ask("/undo 1 code") == "Taken back"
    assert sent(server) == {CODE: later.replace("600", "500")}


def test_what_is_undone_is_remembered(ask, server, branch):
    ask("/undo 1 kod")
    message = server.sent("/git/commits")[0]["message"]
    assert message.startswith("[fixcrew] undo: Fee 6 (only code)")
    branch.add(message, {CODE: fee(500)})
    server.calls.clear()
    ask("/undo")
    assert "1. Fee 6 (code taken back, tests left)" in last(server)
    assert ask("/undo 1 kod").startswith("Stopped")
    assert ask("/undo 1") == "Taken back" and sent(server) == {TESTS: check(500)}
    branch.add(server.sent("/git/commits")[0]["message"], {TESTS: check(500)})
    assert ask("/undo").startswith("Stopped") and "1. Fee 6 (taken back)" in last(server)


BROKEN = Effect(failing=[f"{TESTS}::tests.test_fee::test_fee_600"], passed=4)


def test_broken_tests_need_an_answer(ask, server, branch):
    assert ask("/undo 1 code", effect=BROKEN) == "Waiting for an answer"
    text = last(server)
    assert "test_fee_600` (a test of this change)" in text and "`/undo confirm`" in text
    assert "-FEE = 600" in text and "`/undo 1`" in text and not server.sent("/git/trees")
    assert ask("/undo confirm") == "Taken back" and ask.box.edits is None
    assert sent(server) == {CODE: fee(500)}
    assert server.sent("/git/commits")[0]["message"].endswith(f"{branch.code} code")


def test_tests_that_go_with_the_change_are_not_broken(ask):
    gone = f"{TESTS}::tests.test_fee::test_fee_600"
    assert ask(effect=Effect(gone=[gone], passed=4)) == "Taken back"
    other = Effect(gone=["tests/test_shop.py::tests.test_shop::test_x"], passed=4)
    assert ask(effect=other) == "Waiting for an answer"


@pytest.mark.parametrize(
    ("effect", "words"),
    [
        (ServiceError("Docker is not running"), "Docker is not running"),
        (Effect(finished=False, details="too slow <!-- x"), "too slow &lt;!--"),
        (Effect(), "No tests were found"),
    ],
)
def test_without_a_test_result_it_asks(ask, server, effect, words):
    assert ask(effect=effect) == "Waiting for an answer"
    assert words in last(server) and not server.sent("/git/trees")


def test_an_answer_counts_only_for_the_last_result_and_the_same_code(ask, server, branch):
    assert ask("/undo confirm").startswith("Stopped") and "No undo is waiting" in last(server)
    ask("/undo 1 code", effect=BROKEN)
    server.comments[-1]["user"]["login"] = "dev"  # Copied by a person.
    assert ask("/undo confirm").startswith("Stopped")
    ask("/undo 1 code", effect=BROKEN)
    branch.add("by hand", {"new.txt": "x"}, login="dev")
    assert ask("/undo confirm").startswith("Stopped") and "got a new commit" in last(server)
    ask("/undo 1 code", effect=BROKEN)
    ask("/undo")  # Only looking at the list does not take the question back.
    assert ask("/undo confirm") == "Taken back"
    for failed in ("/undo 9", "/undo that"):
        ask("/undo 1 code", effect=BROKEN)
        ask(failed)
        assert ask("/undo confirm").startswith("Stopped")
    ask("/undo 1 code", effect=BROKEN)
    ask("/undo 1 tests", effect=Effect(passed=1))  # The fake branch does not move by this.
    assert ask("/undo confirm").startswith("Stopped") and "No undo is waiting" in last(server)


def clashing(branch):
    return branch.add("[fixcrew] Price 6", {CODE: fee(600, "PRICE")})


def test_agents_solve_a_clash_and_the_person_is_told(ask, server, branch):
    sha = clashing(branch)
    helpers = Helpers({1: "PRICE = 500\n"})
    assert ask(effect=Effect(passed=5), helpers=helpers) == "Taken back"
    (undo,) = helpers.undos
    assert undo.subject == "Fee 6" and undo.later == ["[fixcrew] Price 6"]
    assert undo.files[CODE].startswith("# Shipping\n<<< CLASH 1 >>>\n")
    assert sent(server) == {CODE: fee(500, "PRICE"), TESTS: check(500)}
    texts = [
        data["body"] for method, _, data in server.calls if method == "PATCH" and "body" in data
    ]
    assert any("The agents try" in text and sha[:7] in text for text in texts[:-1])
    assert sha[:7] in last(server) and "Kept:** the name" in last(server)
    assert "@dev" not in last(server) and "The agents try" not in last(server)


def test_the_commit_in_the_way_is_found(ask, server, branch):
    branch.add("other file", {"new.txt": "x"}, login="dev")
    branch.add("other lines", {CODE: fee(600) + "# end\n"}, login="dev")
    wrong = branch.add("same line", {CODE: fee(700) + "# end\n"}, login="dev")
    branch.add("still other lines", {CODE: fee(700) + "# the end\n"}, login="dev")
    helpers = Helpers({1: "FEE = 700\n"})
    ask("/undo 1 code", helpers=helpers)
    assert helpers.undos[0].later == ["same line"] and wrong[:7] in last(server)


def test_nothing_is_left_if_later_commits_replaced_it(ask, server, branch):
    branch.add("[fixcrew] Fee 7", {CODE: fee(700)})
    assert ask("/undo 1 code", helpers=Helpers({1: "FEE = 700\n"})) == "Nothing left"
    assert "Nothing is left" in last(server) and "Removed:" not in last(server)
    assert ask.box.edits is None and not server.sent("/git/trees")


def test_a_bad_solution_is_written_again_and_never_added(ask, server, branch):
    clashing(branch)
    no = CheckResult(passed=False, details="the name is lost")
    helpers = Helpers({1: "PRICE = 500\n"}, [no])
    assert ask(helpers=helpers) == "Taken back" and helpers.complaints == ["", "the name is lost"]
    server.calls.clear()
    other = Effect(failing=["tests/test_shop.py::tests.test_shop::test_x"], passed=3)
    helpers = Helpers({1: "PRICE = 500\n"})
    assert ask(effect=other, helpers=helpers) == "Not taken back" and len(helpers.undos) == 3
    assert "test_x" in helpers.complaints[1] and "`/undo 2`" in last(server)
    assert not server.sent("/git/trees") and ask("/undo confirm").startswith("Stopped")


def test_a_solved_clash_can_wait_for_an_answer(ask, server, branch):
    clashing(branch)
    helpers = Helpers({1: "PRICE = 500\n"})
    assert ask("/undo 1 code", effect=BROKEN, helpers=helpers) == "Waiting for an answer"
    assert ask("/undo confirm") == "Taken back"  # No agent is asked again.
    assert sent(server) == {CODE: fee(500, "PRICE")} and "Kept:** the name" in last(server)


def test_the_old_test_must_pass_if_all_of_the_change_goes(ask, server, branch):
    """The agents left the amount as it was. That the old test fails proves it."""
    clashing(branch)
    old = Effect(failing=[f"{TESTS}::tests.test_fee::test_fee_500"], passed=4)
    written = Effect(failing=[f"{TESTS}::tests.test_fee::test_fee_600"], passed=4)
    for effect in (old, written):
        helpers = Helpers({1: "PRICE = 500\n"})
        assert ask("/undo 1", effect=effect, helpers=helpers) == "Not taken back"
        assert "test_fee" in helpers.complaints[1]


@pytest.mark.parametrize("words", ["/undo 9", "/undo that one"])
def test_unclear_words_change_nothing(ask, server, words):
    ask(words)
    assert "1. Fee 6" in last(server) and not server.sent("/git/trees")


@pytest.mark.parametrize("user", ["reader", "stranger"])
def test_only_write_access_can_undo(ask, server, user):
    assert ask(user=user).startswith("Stopped") and len(server.comments) == 1


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"state": "closed"}, "write your `/undo`"),
        ({"state": "closed", "merged": True}, "**Revert**"),
        ({"head": {"ref": "x", "sha": "1", "repo": None}}, "fork"),
        ({"head": {"ref": "feature", "sha": "1", "repo": {"full_name": "me/shop"}}}, "Not all"),
    ],
)
def test_pull_requests_that_cannot_be_changed(ask, server, change, words):
    server.pull |= change
    assert ask().startswith("Stopped") and words in last(server)
    assert not server.sent("/git/trees")


def test_a_conflict_with_main_does_not_matter(ask, server):
    server.pull["mergeable"] = False
    assert ask() == "Taken back"


def test_it_only_works_in_a_pull_request(ask, server):
    assert ask(on_issue=True).startswith("Stopped") and "only works in a pull" in last(server)


def test_it_costs_no_fix_of_the_day(ask, server):
    for _ in range(10):
        server.add("<!-- fixcrew:fix user=dev -->", BOT)
    assert ask() == "Taken back"


def test_nobodys_work_is_overwritten(ask, server):
    server.moved_to = "someone-elses-commit"
    assert ask() == "Stopped: the pull request moved" and "wrote nothing" in last(server)


def test_protected_files_stay(ask, server, branch):
    branch.add("[fixcrew] Key", {".env": "A=1\n"})
    assert ask("/undo 2").startswith("Stopped") and "protected file" in last(server)
    assert not server.sent("/git/trees")


def test_turkish_words_get_a_turkish_answer(ask, server):
    ask("/undo 1 kod", effect=BROKEN)
    assert "`/undo onayla`" in last(server) and "(kod)" in last(server)


def test_edits_leave_out_files_that_stay():
    files = [merge("a.py", "1\n", "2\n", "1\n"), merge("b.py", "2\n", "2\n", "1\n")]
    assert as_edits(files, {}) == [FileEdit(path="b.py", new_text="1\n")]
