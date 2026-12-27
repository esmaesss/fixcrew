import json
import shutil
from pathlib import Path

import pytest

from fixcrew.chat import NEEDS_EXPERT, ExpertAnswer, RepoChat, choose_way, trim_history
from fixcrew.index import RepoIndex
from fixcrew.llm import Completion, ToolCall
from fixcrew.ports import ServiceError
from fixcrew.reader import RepoReader

SHOP = Path(__file__).parent.parent / "examples" / "shop"


class FakeModel:
    """Plays back answers. A tuple is a tool call, text is text, None means: no model answers."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def chat(self, role, messages, **options):
        self.requests.append((role, [dict(message) for message in messages], options))
        answer = self.answers.pop(0)
        if answer is None:
            raise ServiceError("down")
        if isinstance(answer, tuple):
            call = ToolCall("1", answer[0], json.dumps(answer[1]))
            return Completion("", [call], 10, "fake/model")
        return Completion(answer, [], 10, "fake/model")

    def embed(self, texts, *, model=None):
        raise ServiceError("down")


@pytest.fixture
def index(tmp_path):
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root)
    made = RepoIndex(RepoReader(root), database=tmp_path / "index.sqlite")
    made.update()
    yield made
    made.close()


def expert(answer, evidence, verdict="not_a_yes_no_question", **more):
    refs = [{"path": p, "start_line": a, "end_line": b, "note": ""} for p, a, b in evidence]
    return "submit", {"answer": answer, "verdict": verdict, "evidence": refs, **more}


@pytest.mark.parametrize(
    ("question", "way"),
    [
        ("en çok hangi dil ile yazılmış?", "count"),
        ("Hangi programlama dilleri var?", "count"),
        ("Which language is used most?", "count"),
        ("getSum() fonksiyonu girdi olarak ne alır?", "search"),
        ("What does getSum take as input?", "search"),
        ("place_order nerede tanımlı?", "search"),
        ("Cart class'ındaki getSum nasıl çalışıyor?", "expert"),
        ("ACID kullanıyor mu?", "expert"),
        ("superadmin var mı?", "expert"),
        ("butonları var mı?", "expert"),
        ("bu repoyu anlat", "expert"),
        ("panelde neler var?", "expert"),
        ("dili değiştirme butonu nasıl çalışıyor?", "expert"),
    ],
)
def test_the_right_way_is_chosen(index, question, way):
    assert choose_way(question, index) == way


def test_languages_need_no_model(index):
    answer = RepoChat(index, FakeModel()).ask("en çok hangi dil ile yazılmış?")
    assert "**Python**" in answer.text and answer.tokens == 0


def test_simple_question_is_answered_from_the_passages(index):
    model = FakeModel("`discount` ve `shipping` alır [shop/cart.py:12].")
    answer = RepoChat(index, model).ask("getSum() girdi olarak ne alır?")
    assert answer.way == "search" and "def getSum" in answer.sources[0].code
    assert "def getSum" in model.requests[0][1][-1]["content"]


def test_simple_question_works_while_all_models_are_down(index):
    answer = RepoChat(index, FakeModel(None)).ask("getSum() girdi olarak ne alır?")
    assert "`discount: float = 0.0`" in answer.text and "[shop/cart.py:12-18]" in answer.text


def test_search_hands_hard_questions_to_the_expert(index):
    final = expert("Toplar [shop/cart.py:14]", [("shop/cart.py", 14, 14)])
    model = FakeModel(NEEDS_EXPERT, ("find_symbol", {"name": "getSum"}), final)
    answer = RepoChat(index, model).ask("getSum() ne döndürür?")
    assert answer.way == "expert"
    assert [role for role, _, _ in model.requests] == ["chat", "expert", "expert"]


def test_invented_places_are_removed(index):
    text = "A [shop/cart.py:12] B [shop/cart.py:900] C [nope.py:3] D [shop/cart.py:13, 14-15]"
    answer = RepoChat(index, FakeModel(text)).ask("getSum() girdi olarak ne alır?")
    expected = "A [shop/cart.py:12] B C D [shop/cart.py:13] [shop/cart.py:14-15]"
    assert answer.text == expected


def test_evidence_must_be_something_the_expert_has_read(index):
    unread = expert("Evet", [("static/style.css", 1, 1)], "yes")
    read = expert("Evet", [("shop/db.py", 25, 34)], "yes")
    model = FakeModel(unread, ("read_file", {"path": "shop/db.py"}), read)
    answer = RepoChat(index, model).ask("ACID kullanıyor mu?")
    assert "Read the code first" in model.requests[1][1][-1]["content"]
    assert answer.verdict == "yes" and "BEGIN IMMEDIATE" in answer.sources[0].code


def test_answers_are_tidied_up(index):
    text = (
        "Rollback (db.py:25-34) works, see run(). Wrong (nope.py:3). Also wrong [nope.py:4].\n\n"
        "**Verdict: yes**\n\nfollowed_code: true\n\nmissing: (yok)"
    )
    model = FakeModel(
        ("read_file", {"path": "shop/db.py"}), expert(text, [("shop/db.py", 25, 34)], "yes")
    )
    answer = RepoChat(index, model).ask("ACID kullanıyor mu?")
    assert answer.text.strip() == (
        "Rollback ([shop/db.py:25-34]) works, see run(). Wrong. Also wrong."
    )


def test_words_in_a_foreign_script_are_corrected_once(index):
    read = ("read_file", {"path": "shop/db.py"})
    mixed = expert("Açıklamaによると var", [("shop/db.py", 25, 34)], "yes")
    clean = expert("Açıklamaya göre var", [("shop/db.py", 25, 34)], "yes")
    assert "göre" in RepoChat(index, FakeModel(read, mixed, clean)).ask("ACID kullanıyor mu?").text
    again = RepoChat(index, FakeModel(read, mixed, mixed)).ask("ACID kullanıyor mu?")
    assert "によると" in again.text


def test_no_needs_real_searches(index):
    no = expert("Yok", [("shop/auth.py", 7, 7)], "no")
    look = ("search_text", {"words": "superadmin|root"})
    model = FakeModel(("read_file", {"path": "shop/auth.py"}), no, look, look, no)
    answer = RepoChat(index, model).ask("superadmin var mı?")
    assert "Search for more names" in model.requests[2][1][-1]["content"]
    assert answer.searched == ["superadmin | root"]


def test_secret_files_cannot_be_read(index):
    (index.reader.root / ".env").write_text("KEY=top-secret")
    final = expert("?", [], "unsure")
    model = FakeModel(("read_file", {"path": ".env"}), ("search_text", {"words": "KEY="}), final)
    RepoChat(index, model).ask("gizli anahtar var mı?")
    assert "top-secret" not in json.dumps([messages for _, messages, _ in model.requests])


def test_old_turns_are_forgotten_when_the_budget_is_full():
    turns = [(f"q{n}", "x" * 400) for n in range(10)]
    kept = [message["content"] for message in trim_history(turns, 350) if message["role"] == "user"]
    assert kept == ["q7", "q8", "q9"]


@pytest.mark.parametrize(
    "nothing",
    ["", "Yok", "yok.", "(yok)", "none", "None.", "N/A", "-", "empty", "</missing>", "**Yok**",
     None, "Eksik yok", "Hiçbir şey yok", "Nothing is missing."],
)  # fmt: skip
def test_nothing_missing_is_shown_as_nothing(nothing):
    assert ExpertAnswer(answer="a", verdict="yes", evidence=[], missing=nothing).missing == ""


@pytest.mark.parametrize(
    "gap",
    ["Yok, ama ayar dosyasını okuyamadım", "None of the tests cover refunds", "No tests exist",
     "Yokluk durumu belli değil", "Kupon kodu yok"],
)  # fmt: skip
def test_a_real_gap_is_never_hidden(gap):
    assert ExpertAnswer(answer="a", verdict="yes", evidence=[], missing=gap).missing == gap


def test_answers_keep_their_code_samples(index):
    sample = "```python\nx = data[self.n:3]  # [shop/db.py:30]\n```"
    text = f"See [[shop/db.py:30]]([shop/db.py:30]).\n\n{sample}"
    model = FakeModel(
        ("read_file", {"path": "shop/db.py"}), expert(text, [("shop/db.py", 25, 34)], "yes")
    )
    answer = RepoChat(index, model).ask("ACID kullanıyor mu?")
    assert answer.text == f"See [shop/db.py:30].\n\n{sample}"
