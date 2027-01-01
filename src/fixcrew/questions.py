"""Questions with numbered choices, and answers to them such as `/fix 1`.

A question is kept in the comment that asks it, so nothing has to be stored elsewhere. The caller
passes only comments of the bot: nobody else can plant a question.
"""

import base64
import json
import re
from dataclasses import dataclass
from typing import Any

from fixcrew.language import Texts, is_turkish

SAVED = re.compile(r"<!-- fixcrew:choices ([\w+/=]+) -->")
CLOSED = re.compile(r"<!-- fixcrew:answered (\d+) -->")
# `1`, `A1` and `2 but only for users`, but not `6,00` or `10%`.
ANSWER = re.compile(r"([A-Za-z]{1,2})?(\d{1,2})(?=\s|$|[.,:;)](?!\S))[.,:;)]?\s*(.*)", re.S)
MAX_REQUEST = 4000


@dataclass(frozen=True)
class Question:
    comment: int
    label: str  # A for the first question in this pull request, B for the second one.
    text: str
    choices: list[str]
    request: str  # What the person had asked for.
    head: str  # The commit that the choices are about.


@dataclass(frozen=True)
class Answer:
    request: str  # For the agents: the first request, the question and the answer.
    understood: str  # For the person, in one line.
    question: int
    subject: str  # What should change, for the title of the commit.


def save_question(text: str, choices: list[str], request: str, head: str) -> str:
    data = {"text": text, "choices": choices, "request": _shorten(request), "head": head}
    packed = base64.b64encode(json.dumps(data).encode()).decode()
    return f"<!-- fixcrew:choices {packed} -->"


def close_question(comment: int) -> str:
    return f"<!-- fixcrew:answered {comment} -->"


def open_questions(comments: list[dict[str, Any]]) -> list[Question]:
    """Oldest first. The labels never move, even if an earlier question is answered."""
    closed = {int(number) for item in comments for number in CLOSED.findall(item["body"] or "")}
    asked = [(item["id"], SAVED.search(item["body"] or "")) for item in comments]
    questions = [
        Question(comment, _label(index), **json.loads(base64.b64decode(found[1])))
        for index, (comment, found) in enumerate(pair for pair in asked if pair[1])
    ]
    return [question for question in questions if question.comment not in closed]


def looks_like_answer(words: str) -> bool:
    return bool(ANSWER.fullmatch(words))


def read_answer(
    words: str, comments: list[dict[str, Any]], head: str, t: Texts
) -> Answer | str | None:
    """The answer in these words, a hint for the person, or None if this is a normal request.

    `t` is used if there is no question whose language could be taken.
    """
    found = ANSWER.fullmatch(words)
    if not found:
        return None
    label, number, more = (found[1] or "").upper(), int(found[2]), found[3].strip()
    questions = open_questions(comments)
    current = [question for question in questions if question.head == head]
    if label and label not in [question.label for question in questions]:
        return None if more or not questions else _no_such_choice(questions, t)
    if label:
        current = [question for question in current if question.label == label]
        questions = [question for question in questions if question.label == label]
    fitting = [question for question in current if 1 <= number <= len(question.choices)]
    if len(fitting) > 1:
        return _which_one(fitting)
    if fitting:
        return _chosen(fitting[0], number, more)
    if not current and questions and (not more or 1 <= number <= len(questions[-1].choices)):
        return _outdated(questions[-1], words)
    if more:
        return None  # Such as `10 pieces or more should be cheaper`.
    return _no_such_choice(current, t)


def _chosen(question: Question, number: int, more: str) -> Answer:
    t = Texts(is_turkish(f"{question.request} {question.text}"))
    choice = question.choices[number - 1]
    lines = [
        question.request,
        "",
        f"{t('FixCrew sordu', 'FixCrew asked')}: {question.text}",
        _numbered(question.choices),
        f"{t('Cevap', 'Answer')}: {number}. {choice}",
    ]
    understood = choice
    if more:
        added = t(
            "Cevaba ek (seçenekle çelişirse bu geçerli)",
            "Added to the answer (this counts if the two differ)",
        )
        lines.append(f"{added}: {more}")
        understood += f" ({t('ek', 'added')}: {more})"
    return Answer("\n".join(lines), understood, question.comment, understood)


def _outdated(question: Question, words: str) -> Answer:
    """The choices may not fit the new code, so the first request is looked at again."""
    t = Texts(is_turkish(f"{question.request} {question.text}"))
    note = t(
        "Sorudan sonra kod değişti. Eski seçeneklerin numaraları geçersiz, onları kullanma. "
        "Kişinin yeni yazdığı",
        "The code changed after the question. The numbers of the old choices are no longer valid, "
        "so do not use them. The person now wrote",
    )
    understood = t(
        "Sorudan sonra bu PR'ın kodu değişti, o yüzden eski seçenekleri kullanmadım ve ilk "
        "isteğine yeniden baktım",
        "The code of this pull request changed after the question, so I did not use the old "
        "choices and looked at your first request again",
    )
    first = " ".join(question.request.split())[:200]
    return Answer(
        f"{question.request}\n\n{note}: {words}", f"{understood}: {first}", question.comment, first
    )


def _which_one(questions: list[Question]) -> str:
    t = Texts(is_turkish(questions[-1].text))
    first = questions[0].label
    title = t(
        f"Birden çok cevapsız soru var. Hangisini cevapladığını harfiyle yaz, ör. `/fix {first}1`",
        f"More than one question is open. Name the one you answer, for example `/fix {first}1`",
    )
    return f"{title}\n\n" + "\n\n".join(
        f"**{question.label}.** {question.text}\n{_numbered(question.choices)}"
        for question in questions
    )


def _no_such_choice(questions: list[Question], t: Texts) -> str:
    if not questions:
        return t(
            "Bu PR'da cevap bekleyen numaralı bir soru yok. İsteğini yaz, örneğin: "
            "`/fix sınır 150 olsun`",
            "No question with numbers is open in this pull request. Write your request, for "
            "example: `/fix make the limit 150`",
        )
    t = Texts(is_turkish(questions[-1].text))
    title = t("Bu numarada bir seçenek yok. Seçenekler", "There is no such choice. The choices are")
    return f"{title}:\n\n" + "\n\n".join(
        f"**{question.label}.** {question.text}\n{_numbered(question.choices)}"
        for question in questions
    )


def _numbered(choices: list[str]) -> str:
    return "\n".join(f"{number}. {choice}" for number, choice in enumerate(choices, 1))


def _label(index: int) -> str:
    return (chr(64 + index // 26) if index >= 26 else "") + chr(65 + index % 26)


def _shorten(text: str) -> str:
    half = MAX_REQUEST // 2
    return text if len(text) <= MAX_REQUEST else f"{text[:half]}\n…\n{text[-half:]}"
