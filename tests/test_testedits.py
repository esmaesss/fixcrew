import pytest

from fixcrew.models import FileEdit
from fixcrew.testedits import find_tests, locate, problem_with, remove_tests, same_tests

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
