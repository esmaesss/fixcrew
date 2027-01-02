import pytest

from fixcrew.amounts import (
    check_amounts,
    complaint,
    expected,
    facts,
    has_numbers,
    numbers_in,
    read_number,
    trusted,
    unit_missing,
)
from fixcrew.models import Amount

SHOP = '''"""Shipping is free from 100.00 upwards."""
LIMIT = 10_000  # 100.00
FEE = 500
MEMBER = 0.2
'''


def amount(asked, known="", known_in_code=""):
    return Amount(asked=asked, known=known, known_in_code=known_in_code)


LIMIT = amount("150", "100.00", "10_000")
FEE = amount("7.50", "5.00", "500")
PERCENT = amount("yüzde 15", "yüzde 20", "0.2")
TIME = amount("45 minutes", "30 minutes", "1_800")


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("150,00 TL", 150), ("1.500 lira", 1500), ("1,500.50", 1500.5), ("1.500,50", 1500.5),
        ("15_000", 15000), ("0.125", 0.125), ("yüzde 7,5'e", 7.5), ("6.", 6), ("none", None),
    ],
)  # fmt: skip
def test_numbers_are_read_as_people_write_them(text, number):
    assert read_number(text) == number and has_numbers(text) == (number is not None)


@pytest.mark.parametrize(
    ("item", "value"),
    [
        (LIMIT, 15_000),
        (amount("150 TL", "100.00", "10_000"), 15_000),
        (amount("50 kuruş", "5,00 TL", "500"), 50),
        (amount("2 saatte", "30 dakika", "1_800"), 7_200),
        (amount("10 MB", "5 MB", "5_242_880"), 10_485_760),
        (amount("5 tries", "3 tries", "3"), 5),
        # Not clear, so nothing is calculated.
        (amount("yüzde 15", "0.2", "0.2"), None),
        (amount("2 hours", "30", "1_800"), None),
        (amount("50 kuruş", "5,00", "500"), None),
        (amount("2 hours", "5 MB", "5"), None),
        (amount("150", "", ""), None),
        (amount("150", "half", "50"), None),
        (amount("150", "100", "LIMIT"), None),
        (amount("150", "0", "0"), None),
    ],
)
def test_the_number_for_an_amount_is_calculated(item, value):
    assert expected(item) == value


def check(items, old, new, path="shop.py", before=SHOP):
    assert before.count(old) == 1
    return [
        (item.result, item.written)
        for item in check_amounts(items, [(path, before, before.replace(old, new))])
    ]


@pytest.mark.parametrize(
    ("item", "old", "new", "result"),
    [
        (LIMIT, "10_000", "150_000", ("wrong_unit", "150_000")),
        (LIMIT, "10_000", "150", ("wrong_unit", "150")),
        (LIMIT, "10_000", "150.5", ("unknown", "")),
        (LIMIT, "10_000", "15_000", ("right", "15_000")),
        (LIMIT, "10_000", "150 * 100", ("right", "15_000")),
        (LIMIT, "10_000", "150 * CENTS", ("unknown", "")),
        (LIMIT, "10_000", "'15000'", ("right", "15_000")),
        (FEE, "500", "75", ("wrong_unit", "75")),
        (FEE, "500", "750", ("right", "750")),
        (PERCENT, "0.2", "15", ("wrong_unit", "15")),
        (PERCENT, "0.2", "0.15", ("right", "0.15")),
        (PERCENT, "0.2", "1 - 0.85", ("right", "0.15")),
        # Right changes whose numbers are others than those of the request.
        (amount("2 lira", "5 lira", "500"), "500", "700", ("unknown", "")),
        (amount("yüzde 85", "yüzde 20", "0.2"), "0.2", "0.15", ("right", "0.85")),
        (amount("yüzde 10", "yüzde 20", "0.2"), "0.2", "price * 90 // 100", ("unknown", "")),
        # A comment or a sentence is no number of the program.
        (LIMIT, "# 100.00", "# 150 and 150_000", ("unknown", "")),
    ],
)
def test_only_a_slip_of_a_unit_is_wrong(item, old, new, result):
    assert check([item], old, new) == [result]


def test_an_example_that_says_nothing_about_the_unit():
    same = amount("2 lira", "500", "500")
    assert facts([same]) == "" and check([same], "500", "200") == [("unknown", "")]
    tries = amount("5 tries", "3 tries", "3")
    assert check([tries], "3", "5", before="TRIES = 3\n") == [("right", "5")]
    assert check([tries], "3", "50", before="TRIES = 3\n") == [("unknown", "")]


def test_a_missing_unit_is_noticed():
    assert unit_missing(amount("45 minutes", "30", "1_800"))
    assert not unit_missing(TIME) and not unit_missing(LIMIT) and not unit_missing(amount("2 mb"))
    assert not unit_missing(amount("150 TL", "100.00", "10_000"))


def test_times_and_sizes():
    assert check([TIME], "1_800", "45", before="T = 1_800\n") == [("wrong_unit", "45")]
    assert check([TIME], "1_800", "2_700", before="T = 1_800\n") == [("right", "2_700")]
    size = amount("10 MB", "5 MB", "5_242_880")
    assert check([size], "5_242_880", "10_485", before="S = 5_242_880\n")[0][0] == "wrong_unit"


def test_an_amount_that_is_there_already_is_right():
    same = amount("100,00", "100.00", "10_000")
    before = "if total > 10_000:\n    fee = 0\n"
    assert check([same], ">", ">=", before=before) == [("right", "10_000")]


def test_the_number_of_another_amount_is_no_slip():
    both = [amount("10 adet"), amount("yüzde 10", "yüzde 20", "0.2")]
    new = "MEMBER = 0.2\nMANY = 10 if x else y\n"
    assert check(both, "MEMBER = 0.2\n", new) == [("unknown", ""), ("unknown", "")]


@pytest.mark.parametrize(
    ("path", "text", "numbers"),
    [
        ("a.js", "const a = 150 * 100; // 7\nconst b = '12'; const c = 'about 9';",
         {15000, 150, 100, 12}),
        ("a.ts", "const a: number = price * 90;", set()),
        ("a.yaml", "limit: 15_000 # 7\nversion: v8\n", {15000}),
        ("a.html", "<p>150</p>", set()),
        ("a.py", "def (", set()),
        ("a.py", "x = [True, 1.5, 0x10]", {1.5, 16}),
        ("a.py", "x = 1 / 0", set()),
    ],
)  # fmt: skip
def test_numbers_of_a_file(path, text, numbers):
    assert set(numbers_in(path, text)) == numbers


def test_the_model_cannot_make_up_amounts():
    answer = [LIMIT, LIMIT, amount("99", "5", "500"), amount("7.50", "5.00", "555")]
    found = trusted(answer, "limit 150, fee 7,50", [("shop.py", SHOP)])
    assert found == [LIMIT, amount("7.50")]
    twice = [amount("150"), amount("150,00", "100.00", "10_000"), LIMIT]
    assert trusted(twice, "150 or 150,00", [("shop.py", SHOP)]) == [twice[1]]


def test_what_the_agents_are_told():
    assert "100.00 is 10_000 in this code, so 150 is 15_000." in facts([LIMIT, amount("3")])
    assert facts([amount("3")]) == ""
    (wrong,) = check_amounts([LIMIT], [("a.py", "x = 10_000", "x = 150_000")])
    assert "the change writes 150_000" in complaint(wrong) and "so 150 is 15_000" in complaint(
        wrong
    )
