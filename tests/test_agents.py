import shutil

import pytest
from test_chat import SHOP, FakeModel

from fixcrew.agents import HAS_TEST, ModelAgents, lint_hints
from fixcrew.config import Settings
from fixcrew.index import RepoIndex
from fixcrew.language import Explanations
from fixcrew.loop import Rejected
from fixcrew.models import CheckResult, CoderMemory, FileEdit, Investigation, Issue, Plan
from fixcrew.ports import ServiceError
from fixcrew.reader import RepoReader

ISSUE = Issue(number=3, title="Shipping at exactly 100.00", body="It should be free")
FOUND = Investigation(notes="The limit in shop/cart.py is wrong")
PLAN = Plan(files=["shop/cart.py"], approach="Use >=")
READ = ("read_file", {"path": "shop/cart.py"})


@pytest.fixture
def crew(tmp_path):
    shutil.copytree(SHOP, tmp_path / "shop")
    index = RepoIndex(RepoReader(tmp_path / "shop"), database=tmp_path / "index.sqlite")
    index.update()

    def make(*answers):
        model = FakeModel(*answers)
        model.chains = {
            name: ["best/model"] for name in ("detective", "planner", "coder", "critic")
        }
        return ModelAgents(index, model, Settings()), model

    yield make
    index.close()


def findings(**changes):
    data = {
        "notes": "n",
        "title": "Wrong limit",
        "why_it_is_a_bug": "> instead of >=",
        "trigger_scenarios": ["Exactly 100.00"],
        "evidence": [{"path": "shop/cart.py", "start_line": 16, "end_line": 16}],
        "proof_test_path": "tests/test_issue_3.py",
        "proof_test_code": "def test_x():\n    assert False",
    }
    return "submit", data | changes


def patch(old, new, path="shop/cart.py"):
    return "submit", {"changes": [{"path": path, "old": old, "new": new}], "reasoning": "r"}


def test_detective_returns_diagnosis_and_test(crew):
    agents, _ = crew(READ, findings())
    found = agents.investigate(ISSUE).value
    assert found.proof_test.path == "tests/test_issue_3.py"
    assert found.diagnosis.evidence[0].start_line == 16
    assert agents.fallbacks() == ["detective: fake/model"]


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"proof_test_path": "tests/test_shop.py"}, "already exists"),
        ({"proof_test_path": "shop/proof.py"}, "must be a pytest file"),
        ({"proof_test_path": "../test_x.py"}, "unsafe path"),
        ({"proof_test_code": "def ("}, "syntax error"),
        ({"evidence": []}, "needs why_it_is_a_bug"),
        (
            {"evidence": [{"path": "nope.py", "start_line": 1, "end_line": 1}]},
            "lines you have read",
        ),
    ],
)
def test_detective_must_correct_a_bad_answer(crew, changes, problem):
    agents, model = crew(READ, findings(**changes), findings())
    agents.investigate(ISSUE)
    assert problem in model.requests[-1][1][-1]["content"]


def test_detective_may_find_nothing(crew):
    agents, _ = crew(("submit", {"notes": "Which browser?"}))
    found = agents.investigate(ISSUE).value
    assert found.diagnosis is None and found.proof_test is None


def test_coder_replaces_exact_text(crew):
    agents, _ = crew(patch("total > 10_000", "total >= 10_000"))
    (edit,) = agents.write_patch(ISSUE, FOUND, PLAN, CoderMemory()).value.edits
    assert "if total >= 10_000:" in edit.new_text and "class Cart" in edit.new_text


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        (patch("not there", "x"), "appears 0 times"),
        (patch("total", "x"), "exactly once"),
        (patch("", "x"), "already exists"),
        (patch("total > 10_000:", "total >"), "syntax error"),
        (patch("KEY", "x", ".env"), "does not exist"),
    ],
)
def test_coder_must_correct_a_bad_change(crew, bad, problem):
    agents, model = crew(bad, patch("> 10_000", ">= 10_000"))
    agents.write_patch(ISSUE, FOUND, PLAN, CoderMemory())
    assert problem in model.requests[-1][1][-1]["content"]


def test_locked_tests_are_refused_without_using_up_an_attempt(crew):
    proof = FileEdit(path="tests/test_issue_3.py", new_text="def test_x(): ...\n")
    found = FOUND.model_copy(update={"proof_test": proof})
    good = patch("> 10_000", ">= 10_000")
    for bad in (patch("", "x = 1", proof.path), patch("Cart", "Kart", "tests/test_shop.py")):
        agents, model = crew(bad, good)
        assert agents.write_patch(ISSUE, found, PLAN, CoderMemory()).value.edits
        assert "locked test" in model.requests[-1][1][-1]["content"]
    plans = [{"files": [*extra, "shop/cart.py"], "approach": "a"} for extra in ([proof.path], [])]
    agents, model = crew(*[("submit", plan) for plan in plans])
    assert agents.plan(ISSUE, found, CoderMemory()).value.files == ["shop/cart.py"]
    assert "locked" in model.requests[-1][1][-1]["content"]


def test_windows_line_endings_are_kept(crew):
    agents, _ = crew(patch("a = 1\nb = 2", "a = 1\nb = 3", "win.py"))
    (agents.index.reader.root / "win.py").write_bytes(b"a = 1\r\nb = 2\r\n")
    agents.index.update()
    (edit,) = agents.write_patch(ISSUE, FOUND, PLAN, CoderMemory()).value.edits
    assert edit.new_text == "a = 1\r\nb = 3\r\n"


def test_planner_and_critic_answer_without_tools(crew):
    agents, model = crew(
        ("submit", {"files": ["shop/cart.py"], "approach": "Use >="}),
        ("submit", {"approved": False, "reason": "Only satisfies the test"}),
    )
    assert agents.plan(ISSUE, FOUND, CoderMemory()).value.files == ["shop/cart.py"]
    edit = FileEdit(path="shop/cart.py", new_text="x = 1\n")
    verdict = agents.review(ISSUE, FOUND, [edit], CheckResult(passed=True)).value
    assert not verdict.passed and "satisfies" in verdict.details
    for _, _, options in model.requests:
        assert [tool["function"]["name"] for tool in options["tools"]] == ["submit"]


def test_critic_writes_a_test_of_old_behaviour(crew):
    def verdict(code):
        return "submit", {"approved": True, "reason": "r", "old_behaviour_test": code}

    def review(*answers, name="tests/test_shop.py"):
        agents, model = crew(*map(verdict, answers))
        found = FOUND.model_copy(update={"proof_test": FileEdit(path=name, new_text="x")})
        edit = FileEdit(path="shop/cart.py", new_text="x = 1\n")
        reply = agents.review(ISSUE, found, [edit], CheckResult(passed=True)).value
        assert reply.passed
        return reply.old_behaviour_test, len(model.requests)

    test, _ = review("def test_a(): ...")
    assert (test.path, test.new_text) == ("tests/test_shop_2.py", "def test_a(): ...\n")
    assert review("", name="tests/a.test.js")[0] is None
    assert review("test('a', () => {})", name="tests/a.test.js")[0].path == "tests/a_2.test.js"
    assert review("def (", "def test_a(): ...")[1] == 2
    assert review("def (", "def (")[1] == 2  # The verdict is kept, the test then finds nothing.


TURKISH_ISSUE = Issue(number=3, title="Kargo ücreti yanlış", body="100.00 olunca alınmamalı")


def test_english_explanations_of_a_turkish_issue_are_sent_back_once(crew):
    turkish = findings(why_it_is_a_bug="Sınır yanlış", trigger_scenarios=["Toplam tam 100 ise, ş"])
    agents, model = crew(READ, findings(), turkish)
    found = agents.investigate(TURKISH_ISSUE).value
    assert found.diagnosis.why_it_is_a_bug == "Sınır yanlış"
    assert "not in Turkish" in model.requests[-1][1][-1]["content"]

    english = patch("> 10_000", ">= 10_000")
    agents, model = crew(english, english)  # Still useful, so the second one is accepted.
    assert agents.write_patch(TURKISH_ISSUE, FOUND, PLAN, CoderMemory()).value.edits
    assert len(model.requests) == 2


@pytest.mark.parametrize(
    ("text", "turkish"),
    [
        ("Sepet toplamı yanlış", True),
        ("bu repo ne yapar", True),
        ("var x is undefined in cart.js", False),
        ("Der Preis ist falsch für Kunden", False),
        ("Shipping is charged at 100.00", False),
    ],
)
def test_language_of_an_issue(text, turkish):
    assert Explanations(text).turkish is turkish


def test_foreign_words_in_an_explanation_are_sent_back():
    language = Explanations("Shipping is wrong")
    with pytest.raises(Rejected, match="Korean"):
        language.check("A 최소 change")
    language.check("A 최소 change")  # Only once.


REQUEST = ISSUE.model_copy(update={"request": "make the limit 150", "comments": "talk"})
READ_TEST = ("read_file", {"path": "tests/test_shop.py"})


CLEAR = ("submit", {"wanted": "make the limit 150", "says_what_to_change": True})
NOT_CLEAR = ("submit", {"says_what_to_change": False})


def request_findings(**changes):
    data = {
        "decision": "change_behaviour",
        "notes": "n",
        "reason": "The limit is 100.00",
        "situations": ["A cart of 120.00"],
        "evidence": [{"path": "shop/cart.py", "start_line": 16, "end_line": 16}],
        "proof_test_path": "tests/test_issue_3.py",
        "proof_test_code": "def test_x():\n    assert False",
    }
    return "submit", data | changes


def test_request_becomes_an_investigation(crew):
    agents, model = crew(CLEAR, READ, request_findings())
    found = agents.investigate(REQUEST).value
    assert found.decision == "change_behaviour" and found.proof_test and found.diagnosis
    assert "<request>\nmake the limit 150\n</request>" in model.requests[1][1][1]["content"]


def test_same_behaviour_never_brings_a_test(crew):
    agents, _ = crew(CLEAR, READ, request_findings(decision="keep_behaviour"))
    found = agents.investigate(REQUEST).value
    assert found.proof_test is None and found.diagnosis


def test_a_question_has_no_diagnosis(crew):
    agents, _ = crew(CLEAR, READ, request_findings(decision="unclear"))
    found = agents.investigate(REQUEST).value
    assert not found.diagnosis and not found.proof_test and found.places


def test_a_test_in_the_way_must_really_have_been_read(crew):
    place = {"path": "tests/test_shop.py", "start_line": 8, "end_line": 11}
    wrong = request_findings(decision="tests_must_change")
    right = request_findings(decision="tests_must_change", evidence=[place])
    agents, model = crew(CLEAR, READ, wrong, READ_TEST, right)
    assert agents.investigate(REQUEST).value.places[0].path == "tests/test_shop.py"
    assert "existing test" in str(model.requests[3][1][-1]["content"])


def test_a_missing_proof_is_asked_for_only_once(crew):
    empty = request_findings(proof_test_code="")
    agents, model = crew(CLEAR, READ, empty, empty)
    assert agents.investigate(REQUEST).value.proof_test is None and len(model.requests) == 4


@pytest.mark.parametrize(
    ("answers", "result"),
    [
        ([{"reason": "r", "correct": True, "corrected_code": "x = 1"}], None),
        ([{"reason": "r", "correct": False, "corrected_code": "x = 1"}], "x = 1\n"),
        (
            [
                {"reason": "r", "correct": False},
                {"reason": "r", "correct": False, "corrected_code": "x = ("},
                {"reason": "r", "correct": False, "corrected_code": "x = 1"},
            ],
            "x = 1\n",
        ),
    ],
)
def test_detective_checks_its_test(crew, answers, result):
    agents, _ = crew(*(("submit", answer) for answer in answers))
    proof = FileEdit(path="tests/test_issue_3.py", new_text="x = 2\n")
    found = Investigation.model_construct(
        notes="n", decision="change_behaviour", diagnosis=None, proof_test=proof, places=[]
    )
    checked = agents.check_proof(REQUEST, found, CheckResult(passed=True, details="1 failed"))
    assert (checked.value and checked.value.new_text) == result


def test_a_tool_of_the_repo_does_not_run_in_place_of_the_linter(crew):
    agents, _ = crew()
    root = agents.index.reader.root
    (root / "ruff.py").write_text("open('ran', 'w').close()")
    lint_hints(agents.index, ["shop/cart.py"])
    assert not (root / "ran").exists()


def test_a_vague_request_can_only_lead_to_a_question(crew):
    asks = request_findings(decision="unclear", notes="Which one?")
    agents, model = crew(NOT_CLEAR, READ, request_findings(), asks)
    vague = REQUEST.model_copy(update={"request": "not good", "changes": "+ LIMIT = 1"})
    assert agents.investigate(vague).value.decision == "unclear"
    assert "LIMIT" not in str(model.requests[0][1])  # The first look is without any code.


class Trying:
    """A sandbox that remembers what was tried."""

    def __init__(self, error=None):
        self.tried, self.error = [], error

    def try_code(self, test):
        self.tried.append(test.path)
        if self.error:
            raise self.error
        return "the total is 1500"


def attempt(path="tests/test_try.py", code="def test_x():\n    print(1)"):
    return "try_code", {"path": path, "code": code}


def tool_results(model):
    return [m["content"] for m in model.requests[-1][1] if m["role"] == "tool"]


def test_detective_can_try_code_before_it_answers(crew):
    agents, model = crew(READ, attempt(), findings())
    agents.sandbox = Trying()
    agents.investigate(ISSUE)
    assert agents.sandbox.tried == ["tests/test_try.py"]
    assert "the total is 1500" in tool_results(model)[-1]


def test_tries_are_limited(crew):
    agents, model = crew(READ, *[attempt()] * 5, findings())
    agents.sandbox = Trying()
    agents.investigate(ISSUE)
    assert len(agents.sandbox.tried) == 3 and "No tries are left" in tool_results(model)[-1]


@pytest.mark.parametrize(
    "path", ["shop/cart.py", "tests/test_shop.py", "../test_x.py", ".github/test_x.py"]
)
def test_only_new_test_files_can_be_tried(crew, path):
    agents, model = crew(READ, attempt(path), findings())
    agents.sandbox = Trying()
    agents.investigate(ISSUE)
    assert agents.sandbox.tried == [] and "Not run" in tool_results(model)[-1]


def test_a_failed_try_does_not_stop_the_detective(crew):
    agents, model = crew(READ, attempt(), findings())
    agents.sandbox = Trying(ServiceError("docker is gone"))
    assert agents.investigate(ISSUE).value.proof_test
    assert "docker is gone" in tool_results(model)[-1]


def test_without_a_sandbox_there_is_nothing_to_try(crew):
    agents, _ = crew()
    assert agents._try_tool() == []


def test_code_without_a_test_function_costs_no_try(crew):
    agents, model = crew(READ, *[attempt(code="print(1)")] * 4, attempt(), findings())
    agents.sandbox = Trying()
    agents.investigate(ISSUE)
    assert len(agents.sandbox.tried) == 1 and "Tries left: 2" in tool_results(model)[-1]
    assert "inside a test function" in tool_results(model)[-2]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("import x\n\n\ndef test_a():\n    pass", True),
        ("class TestA:\n    async def test_a(self):\n        pass", True),
        ("test('adds', () => {})", True),
        ("describe('a', () => { it.each([1])('b', () => {}) })", True),
        ("print('test')", False),
        ("latest(1)\nsubmit(2)", False),
    ],
)
def test_finds_test_functions(code, expected):
    assert bool(HAS_TEST.search(code)) is expected
