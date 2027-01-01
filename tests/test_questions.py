"""Questions with numbered choices, and the answers to them."""

import pytest

from fixcrew.language import Texts
from fixcrew.questions import (
    Answer,
    close_question,
    looks_like_answer,
    open_questions,
    read_answer,
    save_question,
)

NEW, OLD = "commit-2", "commit-1"
CHOICES = ["Show the number of pieces", "Show the number of products"]


def comment(number, body):
    return {"id": number, "body": body}


def asks(number, text="What should the cart show?", head=NEW, choices=CHOICES):
    return comment(number, save_question(text, choices, "this is not right", head) + "\ntext")


def answer(words, *comments, head=NEW):
    return read_answer(words, list(comments), head, Texts(False))


@pytest.mark.parametrize(
    "words", ["1", "2 but only for users", "A1", "b2 and more", "1. but", "1)", "12", "1\nbut"]
)
def test_looks_like_an_answer(words):
    assert looks_like_answer(words)


@pytest.mark.parametrize(
    "words", ["6,00 olsun", "10% off", "1.5 is enough", "2-3 items", "limit 150", "", "150 items"]
)
def test_normal_requests_are_no_answers(words):
    assert not looks_like_answer(words) and answer(words, asks(5)) is None


def test_an_answer_carries_the_request_the_question_and_the_choice():
    found = answer("2 but only for users", asks(5))
    assert isinstance(found, Answer) and found.question == 5
    for part in ("this is not right", "What should the cart show?", "but only for users"):
        assert part in found.request
    assert "Answer: 2. Show the number of products" in found.request
    assert found.understood == "Show the number of products (added: but only for users)"
    assert found.subject == found.understood


def test_the_language_follows_the_question():
    turkish = comment(5, save_question("Ne değişsin?", ["Adet", "Ücret"], "bu olmamış", NEW))
    assert "Cevap: 1. Adet" in answer("1", turkish).request
    assert "Bu numarada bir seçenek yok" in answer("3", turkish)


def test_old_choices_are_not_used_after_the_code_changed():
    found = answer("1", asks(5, head=OLD))
    assert "this is not right" in found.request and "do not use them" in found.request
    assert CHOICES[0] not in found.request and "changed after the question" in found.understood
    assert found.question == 5


def test_a_newer_question_wins_over_an_outdated_one():
    found = answer("1", asks(5, "Old?", OLD), asks(6, "New?"))
    assert found.question == 6 and "New?" in found.request


def test_several_open_questions_need_a_letter():
    both = [asks(5, "First?"), asks(6, "Second?")]
    text = answer("1", *both)
    assert "`/fix A1`" in text and "**A.** First?" in text and "**B.** Second?" in text
    assert answer("B1", *both).question == answer("b1", *both).question == 6


def test_a_number_that_fits_only_one_question_needs_no_letter():
    assert answer("3", asks(5), asks(6, choices=["a", "b", "c"])).question == 6


def test_letters_stay_the_same_after_a_question_is_closed():
    comments = [asks(5, "First?"), asks(6, "Second?"), comment(7, close_question(5))]
    ((question),) = open_questions(comments)
    assert (question.label, question.comment) == ("B", 6)
    assert answer("B2", *comments).question == answer("2", *comments).question == 6
    assert "There is no such choice" in answer("A1", *comments)


def test_wrong_numbers_are_explained():
    assert "2. Show the number of products" in answer("7", asks(5))
    assert "0" not in answer("0", asks(5)).split("\n")[0]
    assert "No question with numbers" in answer("1")


@pytest.mark.parametrize(
    ("words", "comments"),
    [
        ("10 pieces should be cheaper", [asks(5)]),
        ("10 pieces should be cheaper", [asks(5, head=OLD)]),
        ("2 pieces should be cheaper", []),
        ("v2 of the address should be used", [asks(5)]),
    ],
)
def test_requests_that_start_with_a_number(words, comments):
    assert answer(words, *comments) is None


def test_a_very_long_request_keeps_its_start_and_its_end():
    long = "first " + "x" * 9000 + " last"
    question = comment(5, save_question("Which?", CHOICES, long, NEW))
    found = answer("1", question)
    assert found.request.startswith("first") and " last\n" in found.request
    assert len(found.request) < 5000 and "Answer: 1." in found.request


def test_label_after_z():
    questions = open_questions([asks(number) for number in range(1, 29)])
    assert [question.label for question in questions][24:] == ["Y", "Z", "AA", "AB"]
