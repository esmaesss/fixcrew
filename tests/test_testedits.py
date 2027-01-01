import pytest

from fixcrew.models import FileEdit
from fixcrew.reader import RepoReader
from fixcrew.testedits import (
    find_tests,
    locate,
    own_name,
    problem_with,
    remove_tests,
    rename_test,
    renamed_result,
    same_tests,
    used_by,
)

PYTHON = """import pytest

from shop.cart import total

LIMIT = 5


def helper():
    return LIMIT


@pytest.mark.parametrize("n", [1, 2])
def test_sum(n):
    assert total(n) == 45


class TestCart:
    def test_empty(self):
        assert total(0) == 5  # ü


def test_other():
    assert helper() == 5
"""
SCRIPT = """import { total } from "../cart";
const limit = 5;
describe("cart", () => {
  it("adds", () => { expect(total(1)).toBe(45); });
  test('is empty', () => {
    expect(total(0)).toBe(limit);
  });
});
"""


@pytest.mark.parametrize(
    ("name", "result"),
    [
        (
            "tests/test_shop.py::tests.test_shop::test_sum[1-a::b]",
            ("tests/test_shop.py", "test_sum"),
        ),
        (
            "tests/test_shop.py::tests.test_shop.TestCart::test_empty",
            ("tests/test_shop.py", "TestCart.test_empty"),
        ),
        ("test_shop.py::test_sum", ("test_shop.py", "test_sum")),
        (
            "base.py::tests.test_shop.TestCart::test_sum",
            ("base.py", "tests.test_shop.TestCart.test_sum"),
        ),
        ("a/b.test.js::cart adds", ("a/b.test.js", "cart adds")),
    ],
)
def test_names_of_results_are_understood(name, result):
    assert locate(name) == result


def test_parameters_are_one_test():
    names = ["a.py::a::test_x[1]", "a.py::a::test_y", "a.py::a::test_x[2]"]
    assert [locate(name)[1] for name in same_tests(names)] == ["test_x", "test_y"]


def test_finds_tests():
    assert list(find_tests("t.py", PYTHON)) == ["test_sum", "TestCart.test_empty", "test_other"]
    assert list(find_tests("a.test.js", SCRIPT)) == ["cart adds", "cart is empty"]
    ((start, end),) = find_tests("t.py", PYTHON)["test_sum"]
    assert (
        PYTHON.encode()[start:end].startswith(b"@pytest.mark") and find_tests("t.py", "def (") == {}
    )


def change(path, before, old, new, allowed, deleted=()):
    assert before.count(old) == 1
    return problem_with(
        FileEdit(path=path, new_text=before.replace(old, new)), before, allowed, deleted
    )


@pytest.mark.parametrize(
    ("old", "new", "words"),
    [
        ("== 45", "== 46", ""),
        ("import total", "import total, other", ""),
        ("[1, 2]", "[1, 2, 3]", ""),
        ("== 5  # ü", "== 6", "nothing else"),
        ("LIMIT = 5", "LIMIT = 6", "nothing else"),
        ("LIMIT = 5", "pytestmark = pytest.mark.skip", "nothing else"),
        ("    assert total(n) == 45", "    total(n)", "does not check anything"),
        ("def test_sum", "def test_total", "added or renamed"),
        (
            "def test_sum(n):\n    assert total(n) == 45",
            "def sum(n):\n    assert 1",
            "without saying so",
        ),
    ],
)
def test_only_the_allowed_test_may_change_in_python(old, new, words):
    result = change("t.py", PYTHON, old, new, ["test_sum"])
    assert words in result if words else result == ""


@pytest.mark.parametrize(
    ("old", "new", "words"),
    [
        ("toBe(45)", "toBe(46)", ""),
        ("{ total }", "{ total, x }", ""),
        ("toBe(limit)", "toBe(6)", "nothing else"),
        ("limit = 5", "limit = 6", "nothing else"),
        ("expect(total(1)).toBe(45)", "total(1)", "does not check anything"),
        ('it("adds"', 'it("sums"', "added or renamed"),
    ],
)
def test_only_the_allowed_test_may_change_in_javascript(old, new, words):
    result = change("a.test.js", SCRIPT, old, new, ["cart adds"])
    assert words in result if words else result == ""


def test_helpers_may_change_if_every_test_of_the_file_is_in_the_way():
    everything = list(find_tests("t.py", PYTHON))
    assert change("t.py", PYTHON, "LIMIT = 5", "LIMIT = 6", everything) == ""


def test_tests_that_cannot_be_found_are_not_changed():
    assert "cannot tell" in change("t.py", PYTHON, "== 45", "== 46", ["test_made_up"])
    each = SCRIPT.replace('it("adds"', "it(`adds ${limit}`")
    assert "cannot tell" in change("a.test.js", each, "toBe(45)", "toBe(46)", ["cart adds 5"])


@pytest.mark.parametrize(
    ("path", "text", "name"), [("t.py", PYTHON, "test_sum"), ("a.test.js", SCRIPT, "cart adds")]
)
def test_deleting(path, text, name):
    left = remove_tests(path, text, [name])
    assert (
        name not in find_tests(path, left)
        and len(find_tests(path, left)) == len(find_tests(path, text)) - 1
    )
    edit = FileEdit(path=path, new_text=left)
    assert problem_with(edit, text, [name], [name]) == ""
    assert "without saying so" in problem_with(edit, text, [name], [])
    others = [other for other in find_tests(path, text) if other != name]
    assert "may not be deleted" in problem_with(edit, text, others, [name])
    whole = FileEdit(path=path, new_text=None)
    everything = list(find_tests(path, text))
    assert remove_tests(path, text, everything) is None
    assert problem_with(whole, text, everything, everything) == ""
    assert problem_with(whole, text, [name], [name]) != ""


@pytest.mark.parametrize(
    ("path", "text", "test", "title", "line", "now"),
    [
        ("t.py", PYTHON, "test_sum", "test_total", "def test_total(n):", "test_total"),
        (
            "t.py", PYTHON, "TestCart.test_empty", "test_ücret",
            "    def test_ücret(self):", "TestCart.test_ücret",
        ),
        ("a.test.js", SCRIPT, "cart adds", "sums 6.00", 'it("sums 6.00", () =>', "cart sums 6.00"),
        ("a.test.js", SCRIPT, "cart is empty", "has none", "test('has none'", "cart has none"),
    ],
)  # fmt: skip
def test_renaming_changes_only_the_definition(path, text, test, title, line, now):
    renamed, found = rename_test(path, text, test, title)
    assert line in renamed and found == now and now in find_tests(path, renamed)
    assert rename_test(path, renamed, now, own_name(path, text, test)) == (text, test)


@pytest.mark.parametrize(
    ("path", "text", "test", "title", "words"),
    [
        ("t.py", PYTHON, "test_sum", "total", "start with test"),
        ("t.py", PYTHON, "test_sum", "test_x(): pass #", "start with test"),
        ("t.py", PYTHON, "test_sum", "test_other", "already a test"),
        ("t.py", PYTHON, "test_gone", "test_x", "cannot tell"),
        ("t.py", PYTHON + "\nagain = test_sum\n", "test_sum", "test_x", "another place"),
        ("a.test.js", SCRIPT, "cart adds", 'x", () => {}); it("y', "without quotes"),
        ("a.test.js", SCRIPT, "cart adds", "is empty", "already a test"),
        ("a.test.js", SCRIPT, "cart adds", " ", "without quotes"),
    ],
)
def test_bad_new_names_are_refused(path, text, test, title, words):
    with pytest.raises(ValueError, match=words):
        rename_test(path, text, test, title)


def test_the_results_use_the_new_name():
    name = "tests/t.py::tests.t.TestCart::test_x[1-a::b]"
    assert renamed_result(name, "TestCart.test_y") == "tests/t.py::tests.t.TestCart::test_y"
    assert locate(renamed_result(name, "TestCart.test_y")) == ("tests/t.py", "TestCart.test_y")
    assert renamed_result("test_a.py::test_x", "test_y") == "test_a.py::test_y"
    assert renamed_result("a.test.js::cart adds", "cart sums") == "a.test.js::cart sums"


def test_finds_who_else_uses_a_name(tmp_path):
    reader = RepoReader(tmp_path)
    (tmp_path / "t.py").write_text("def test_sum():\n    pass\n")
    (tmp_path / "other.py").write_text("def test_sum():\n    test_sum_all = 1\n")
    assert used_by(reader, "t.py", "test_sum") == ""
    (tmp_path / "ci.yml").write_text("run: |\n  pytest -k test_sum\n")
    reader.refresh()
    assert used_by(reader, "t.py", "test_sum") == "ci.yml:2"
    (tmp_path / "a.snap").write_text("exports[`cart adds 1`] = `45`;\n")
    reader.refresh()
    assert used_by(reader, "a.test.js", "cart adds") == "a.snap:1"
