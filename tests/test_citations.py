import time

import pytest

from fixcrew.citations import outside_code, tidy
from fixcrew.github import safe, with_links

CODE = "```python\n# [a.py:1]\nx = data[self.n:3]\nconnect('db.example.com:5432')\n```\n"


def check(path, start, end):
    known = {"a.py": "src/a.py"} | {p: p for p in ("src/a.py", "app/(auth)/page.tsx")}
    return known.get(path) if end <= 20 else None


def cleaned(text):
    return tidy(text, check)[0]


@pytest.mark.parametrize(
    "written",
    [
        "[a.py:3-5]",
        "[src/a.py:3-5]",
        "`a.py:3-5`",
        "`[a.py:3-5]`",
        "[`a.py:3-5`]",
        "a.py:3-5",
        "a.py:L3-L5",
        "[a.py:3–5]",
        "[[a.py:3-5]]",
        "[[a.py:3-5]]([a.py:3-5])",
        "[[a.py:3-5]](a.py:3-5)",
        "[a.py:3-5](a.py:3-5)",
        "[a.py:3-5](./a.py#L3-L5)",
        "[`a.py:3-5`](https://github.com/x/y/blob/main/a.py#L3-L5)",
        "[a.py:3-5](https://example.com/invented)",
        "[a.py:900](a.py#L3-L5)",
    ],
)
def test_every_spelling_becomes_one_citation(written):
    text, places = tidy(f"Adds up ({written}). See {written}.", check)
    assert text == "Adds up ([src/a.py:3-5]). See [src/a.py:3-5]."
    assert [str(place) for place in places] == ["[src/a.py:3-5]"]


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("[add](a.py:3)", "add [src/a.py:3]"),
        ("[`add`](src/a.py#L3)", "`add` [src/a.py:3]"),
        ("[add](nope.py:3)", "add"),
        ("[a.py:3](adds up)", "[src/a.py:3] (adds up)"),
        ("[a.py:1-2, 5-6; nope.py:9]", "[src/a.py:1-2] [src/a.py:5-6]"),
        ("[page](app/(auth)/page.tsx:3)", "page [app/(auth)/page.tsx:3]"),
        ("Wrong [[nope.py:3]]([nope.py:3]).", "Wrong."),
        ("Wrong (`nope.py:3`), too", "Wrong, too"),
    ],
)
def test_links_to_code(written, expected):
    assert cleaned(written) == expected


@pytest.mark.parametrize(
    "text",
    [
        CODE,
        "1. Run\n\n   " + CODE.replace("\n", "\n   "),
        "Use `items[self.n:5]` and `run(a.py:3)`.",
        "Open http://api.example.com:8080/v1 or example.com:8080, or `db.local:5432`.",
        "[guide](https://example.com/a_(b)) and ![plan](a.png)",
        "At 12:30 the ratio is 1.5:2",
    ],
)
def test_code_samples_and_normal_links_stay_as_they_are(text):
    assert tidy(text, check) == (text, [])
    assert with_links(text, "o/r", "c") == text


def test_double_links_never_reach_github():
    text = with_links(cleaned("Sum ([[a.py:3]]([a.py:3]))"), "o/r", "c")
    assert text == "Sum ([`src/a.py:3`](https://github.com/o/r/blob/c/src/a.py#L3))"


@pytest.mark.parametrize(
    "text",
    [
        "```\n@dev",  # Never closed.
        "> ```\n@dev\n```",  # The quote ends, and with it the code.
        "> ```\n\n> @dev\n> ```",
        "    ```\n@dev\n    ```",
        "text ``` a\n@dev\n```",
        "\\`@dev`",
    ],
)
def test_text_that_only_looks_like_code_pings_nobody(text):
    assert "@dev" not in safe(text)


def test_real_code_can_be_copied():
    for text in (
        "```\n@dev\n```",
        "- a\n\n  ```py\n  @dev\n\n  x\n  ```\n",
        "~~~\n@dev\n~~~",
        "`@dev`",
    ):
        assert safe(text) == text


@pytest.mark.parametrize("piece", ["[", "[a", "`", "a.", "(", "```\n", "[a.py:1", "http://", "> "])
def test_strange_text_is_handled_quickly(piece):
    started = time.monotonic()
    text = piece * 5000
    tidy(text, check)
    assert outside_code(text, lambda part: part) == text
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    "text",
    [
        "[docs](https://example.com/guide#setup)",
        "See https://medium.com/@dev/post#top.",
        "(https://github.com/o/r/blob/c/a.py#L3)",
    ],
)
def test_addresses_keep_working(text):
    assert safe(text) == text


@pytest.mark.parametrize(
    "text",
    ["https://@dev", "https://example.com @dev", "(https://a.com/)@dev", "x-https://a.com/@dev",
     "https://a.com/<b>@dev", "https://a.com@dev"],
)  # fmt: skip
def test_an_address_cannot_hide_a_ping(text):
    assert "@dev" not in safe(text)


def test_a_copied_github_link_becomes_a_clean_one():
    """From a real answer: the model copied the link of the earlier answer with its old commit."""
    old = "https://github.com/o/r/blob/f02d06f/src/a.py#L12-L18"
    text = with_links(safe(cleaned(f"Order [src/a.py:12-18]({old}):")), "o/r", "c")
    assert text == "Order [`src/a.py:12-18`](https://github.com/o/r/blob/c/src/a.py#L12-L18):"
