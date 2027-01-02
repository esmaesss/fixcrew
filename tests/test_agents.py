import shutil

import pytest
from test_chat import SHOP, FakeModel

from fixcrew.agents import ModelAgents, _diagnosis_text, lint_hints
from fixcrew.config import Settings
from fixcrew.index import RepoIndex
from fixcrew.language import Explanations
from fixcrew.loop import Rejected
from fixcrew.models import (
    CheckResult,
    Clash,
    CoderMemory,
    FileEdit,
    Investigation,
    Issue,
    Plan,
    Undo,
    UndoneLines,
)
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


QUESTION = {"question": "What should change?", "choices": ["The limit is 150", "It is 200"]}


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
    agents, _ = crew(CLEAR, READ, request_findings(decision="unclear", **QUESTION))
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
    asks = request_findings(decision="unclear", **QUESTION)
    agents, model = crew(NOT_CLEAR, READ, request_findings(), asks)
    vague = REQUEST.model_copy(update={"request": "not good", "changes": "+ LIMIT = 1"})
    assert agents.investigate(vague).value.decision == "unclear"
    assert "LIMIT" not in str(model.requests[0][1])  # The first look is without any code.


def in_the_way(path="tests/test_shop.py", **changes):
    ref = {"path": path, "start_line": 11, "end_line": 11}
    data = {
        "reason": "r",
        "in_the_way": True,
        "notes": "It expects 4500",
        "evidence": [ref],
        "tests": [OLD],
    }
    return "submit", data | changes


def judge(agents, *broken):
    tests = CheckResult(passed=False, details="1 failed", broken=list(broken))
    edits = [FileEdit(path="shop/cart.py", new_text="x = 1\n")]
    return agents.test_in_the_way(REQUEST, FOUND, edits, tests).value


OLD = "tests/test_shop.py::tests.test_shop::test_sum_with_shipping"


def test_a_test_in_the_way_is_shown_with_its_lines(crew):
    agents, model = crew(in_the_way())
    conflict = judge(agents, OLD)
    assert conflict.notes == "It expects 4500" and conflict.places[0].start_line == 11
    assert "11:     assert cart.getSum() == 4_500" in str(model.requests[0][1][-1]["content"])


def test_only_a_test_that_fails_counts_as_evidence(crew):
    agents, model = crew(in_the_way("shop/cart.py"), in_the_way(notes=" "), in_the_way())
    assert judge(agents, OLD) and len(model.requests) == 3


def test_a_broken_test_can_be_a_mistake_of_the_change(crew):
    agents, _ = crew(in_the_way(in_the_way=False, notes="", evidence=[]))
    assert judge(agents, OLD) is None


def test_unknown_test_files_are_not_judged(crew):
    agents, model = crew()
    assert judge(agents, "gone.py::test_x") is None and not model.requests


ALLOWED = Issue(
    number=3, title="t", body="b", request="make shipping cost 6.00", may_change_tests=True,
    failing_tests=[OLD], failing_details="assert 4500 == 4400",
)  # fmt: skip


def adapted(old="== 4_500", new="== 4_600", path="tests/test_shop.py", **changes):
    change = {"path": path, "old": old, "new": new}
    names = [{"test": OLD, "still_true": True}]
    return "submit", {"reasoning": "4000 + 600", "changes": [change], "names": names} | changes


def new_name(name, test=OLD):
    return adapted(names=[{"test": test, "still_true": False, "new_name": name}])


def adapt(agents, *names, complaint=""):
    return agents.change_tests(ALLOWED, FOUND, [], list(names) or [OLD], "r", complaint).value


def test_a_test_is_adapted(crew):
    agents, model = crew(adapted())
    changed = adapt(agents, complaint="it still fails")
    (edit,) = changed.edits
    assert "== 4_600" in edit.new_text and changed.deleted == {}
    prompt = model.requests[-1][1][1]["content"]
    assert OLD in prompt and "it still fails" in prompt and "== 4_500" in prompt


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        (adapted("> 10_000", ">= 10_000", "shop/cart.py"), "Only these files may change"),
        (adapted("def test_failed_order", "def test_order"), "added or renamed"),
        (adapted("    assert cart.getSum() == 4_500", "    cart.getSum()"), "check anything"),
        (adapted(changes=[]), "Change or delete"),
        (adapted(changes=[], deleted=[{"name": "x", "reason": "r"}]), "from the list"),
    ],
)
def test_a_wrong_change_of_a_test_must_be_corrected(crew, bad, problem):
    agents, model = crew(bad, adapted())
    assert adapt(agents).edits
    assert problem in model.requests[-1][1][-1]["content"]


def test_the_program_writes_the_new_name_of_a_test(crew):
    new = "test_sum_with_shipping_of_6_00"
    agents, _ = crew(new_name(new))
    changed = adapt(agents)
    text = changed.edits[0].new_text
    assert f"def {new}():" in text and "== 4_600" in text
    assert changed.renamed == {OLD: OLD.replace("test_sum_with_shipping", new)}


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        (new_name("test_y", "x"), "exactly from the list"),
        (new_name("shipping"), "must start with test"),
        (new_name("test_failed_order_changes_nothing"), "already a test"),
        (new_name(""), "names needs still_true"),
        (adapted(names=[]), "names needs still_true"),
    ],
)
def test_a_wrong_new_name_must_be_corrected(crew, bad, problem):
    agents, model = crew(bad, adapted())
    assert adapt(agents).renamed == {}
    assert problem in model.requests[-1][1][-1]["content"]


def test_the_old_name_again_is_no_new_name(crew):
    agents, _ = crew(new_name("test_sum_with_shipping"))
    assert adapt(agents).renamed == {}


def test_names_are_asked_for_only_once(crew):
    agents, model = crew(adapted(names=[]), adapted(names=[]))
    assert adapt(agents).edits and len(model.requests) == 2


def test_a_name_that_is_used_elsewhere_stays(crew):
    agents, model = crew(new_name("test_y"), adapted())
    (agents.index.reader.root / "ci.yml").write_text("run: pytest -k test_sum_with_shipping\n")
    agents.index.reader.refresh()
    assert adapt(agents).renamed == {}
    assert "ci.yml:1 uses it" in model.requests[-1][1][-1]["content"]


def test_the_program_deletes_a_test_itself(crew):
    agents, _ = crew(adapted(changes=[], deleted=[{"name": OLD, "reason": "no shipping"}]))
    changed = adapt(agents)
    assert changed.deleted == {OLD: "no shipping"}
    assert "test_sum_with_shipping" not in changed.edits[0].new_text
    assert "test_failed_order" in changed.edits[0].new_text


def test_the_judge_must_name_tests_that_are_broken(crew):
    agents, model = crew(in_the_way(tests=[]), in_the_way(tests=["x"]), in_the_way())
    assert judge(agents, OLD).tests == [OLD] and len(model.requests) == 3


def outdated(**changes):
    failing = [{"name": OLD, "cause": "test"}]
    data = {
        "decision": "only_tests",
        "proof_test_path": "",
        "proof_test_code": "",
        "failing_tests": failing,
    }
    return findings(**data | changes)


@pytest.mark.parametrize(
    ("title", "subject", "expected"),
    [
        ("Shipping costs 6.00", "", "Shipping costs 6.00"),
        ("", "", "make shipping cost 6.00"),
        ("  T ", "", "make shipping cost 6.00"),  # Only the title of the pull request again.
        ("", "Shipping costs 6.00", "Shipping costs 6.00"),  # The choice behind `/fix 1`.
    ],
)
def test_the_title_says_what_changes_now(crew, title, subject, expected):
    agents, _ = crew(CLEAR, READ, findings(decision="change_behaviour", title=title))
    issue = ALLOWED.model_copy(update={"subject": subject, "failing_tests": []})
    assert agents.investigate(issue).value.diagnosis.title == expected


def test_amounts_are_copied_and_checked(crew):
    amounts = [
        {"asked": "6.00", "known": "100.00", "known_in_code": "10_000"},
        {"asked": "7.00", "known": "100.00", "known_in_code": "10_000"},
    ]
    agents, model = crew(("submit", {"amounts": amounts}))
    ref = {"path": "shop/cart.py", "start_line": 16, "end_line": 16}
    facts = {"title": "t", "why_it_is_a_bug": "w", "trigger_scenarios": ["s"], "evidence": [ref]}
    found = Investigation(notes="n", diagnosis=facts)
    (amount,) = agents.read_amounts(ALLOWED, found).value
    assert amount.asked == "6.00"
    assert "make shipping cost 6.00" in model.requests[-1][1][1]["content"]
    told = FOUND.model_copy(update={"amounts": [amount]})
    assert "so 6.00 is 600." in _diagnosis_text(told) and "Units" not in _diagnosis_text(FOUND)


def test_the_cause_of_failing_tests_is_found(crew):
    wrong = [
        outdated(failing_tests=[]),
        outdated(failing_tests=[{"name": OLD, "cause": "code"}]),
        outdated(failing_tests=[{"name": "x", "cause": "test"}]),
        outdated(decision="tests_must_change"),
    ]
    agents, model = crew(CLEAR, READ, *wrong, outdated())
    found = agents.investigate(ALLOWED).value
    assert (found.decision, found.outdated, found.must_pass) == ("only_tests", [OLD], [])
    everything = str(model.requests)
    assert "assert 4500 == 4400" in everything and "not in the list: x" in everything
    assert "only_tests needs" in everything


def test_the_critic_checks_changed_tests(crew):
    from fixcrew.agents import CHECK_CHANGED_TESTS

    for issue, wanted in ((ALLOWED, True), (REQUEST, False)):
        agents, model = crew(("submit", {"passed": True, "details": "fine"}))
        try:
            agents.review(issue, FOUND, [], CheckResult(passed=True, details="ok"))
        except Exception:  # The answer may be refused. Only the question matters here.
            pass
        assert (CHECK_CHANGED_TESTS in str(model.requests[0][1][0]["content"])) == wanted


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"question": ""}, "one sentence"),
        ({"question": "x" * 201}, "one sentence"),
        ({"choices": ["Only one"]}, "2 to 4 different"),
        ({"choices": ["Same", "same"]}, "2 to 4 different"),
        ({"choices": ["a", "b", "c", "d", "e"]}, "2 to 4 different"),
        ({"choices": ["1. The limit is 150", "It is 200"]}, "Leave out the numbers"),
        ({"choices": ["It is 150", "x" * 201]}, "one line"),
        ({"question": "Is shop/cart.py:16 wrong?"}, "must not name lines"),
    ],
)
def test_a_question_that_nobody_can_answer_is_corrected(crew, changes, problem):
    bad = request_findings(decision="unclear", **QUESTION | changes)
    good = request_findings(decision="unclear", **QUESTION)
    agents, model = crew(NOT_CLEAR, READ, bad, good)
    found = agents.investigate(REQUEST).value
    assert (found.question, found.choices) == (QUESTION["question"], QUESTION["choices"])
    assert problem in model.requests[-1][1][-1]["content"]


GAP = Undo(
    title="Shipping",
    subject="Cost 6",
    later=["[fixcrew] Rename"],
    clashes=[Clash(number=1, path="a.py", before="A = 5\n", written="A = 6\n", now="B = 6\n")],
    files={"a.py": "# top\n<<< CLASH 1 >>>\n\nx = 1\n"},
)


def lines(text, number=1, removed="cost 6"):
    clashes = [{"number": number, "text": text}]
    return "submit", {"clashes": clashes, "removed": removed, "kept": "the name"}


def test_only_the_lines_of_a_clash_are_written(crew):
    agents, model = crew(lines("B = 5"))
    done = agents.take_back(GAP, "the name was lost").value
    assert done.texts == {1: "B = 5\n"} and done.removed == "cost 6"
    prompt = model.requests[-1][1][1]["content"]
    assert all(part in prompt for part in ("A = 5", "A = 6", "B = 6", "Rename", "was lost"))


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        (lines("B = 5", number=2), "exactly once"),
        (lines("# top\nB = 5"), "only the lines"),
        (lines("B = 5\n\nx = 1"), "only the lines"),
        (lines("<<< CLASH 1 >>>"), "only the lines"),
        (lines("B = ("), "syntax error"),
        (lines("B = 5", removed="What <undone> did"), "does not know the word"),
    ],
)
def test_wrong_lines_for_a_clash_must_be_corrected(crew, bad, problem):
    agents, model = crew(bad, lines("B = 5\n"))
    assert agents.take_back(GAP, "").value.texts == {1: "B = 5\n"}
    assert problem in model.requests[-1][1][-1]["content"]


def test_a_number_of_the_undone_change_is_questioned_once(crew):
    undo = GAP.model_copy(deep=True)
    clash = undo.clashes[0]
    clash.before, clash.written, clash.now = "A = 500\n", "A = 600\n", "B = 600\n"
    agents, model = crew(lines("B = 600"), lines("B = 500"))
    assert agents.take_back(undo, "").value.texts == {1: "B = 500\n"}
    assert "600 came in with" in model.requests[-1][1][-1]["content"]
    agents, _ = crew(lines("B = 600"), lines("B = 600"))
    assert agents.take_back(undo, "").value.texts == {1: "B = 600\n"}


def test_short_turkish_titles_get_a_turkish_explanation(crew):
    agents, model = crew(lines("B = 5"), lines("B = 5", removed="Kargo ücreti 6,00 değil artık"))
    undo = GAP.model_copy(update={"subject": "Kargo 6,00 olsun", "turkish": True})
    assert "Kargo" in agents.take_back(undo, "").value.removed
    assert "not in Turkish" in model.requests[-1][1][-1]["content"]


def test_no_line_may_be_left_in_a_clash(crew):
    agents, _ = crew(lines(""))
    assert agents.take_back(GAP, "").value.texts == {1: ""}


def test_the_critic_sees_the_solved_lines(crew):
    agents, model = crew(("submit", {"approved": False, "reason": "the name is lost"}))
    solved = UndoneLines(texts={1: "A = 5\n"}, removed="r", kept="k")
    verdict = agents.check_undo(GAP, solved, []).value
    assert not verdict.passed and verdict.details == "the name is lost"
    assert "as Coder left them\nA = 5" in model.requests[-1][1][1]["content"]
