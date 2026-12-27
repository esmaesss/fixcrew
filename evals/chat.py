"""Ask the chat 15 questions about examples/shop and check the answers by code.

    python evals/chat.py --jobs 3

A check looks for facts that a right answer must contain, for the way it was answered and for
evidence from the right file. It cannot judge style, so read results/chat.json as well.
"""

import argparse
import json
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fixcrew.chat import RepoChat
from fixcrew.index import RepoIndex, cache_folder
from fixcrew.llm import ModelClient, load_keys
from fixcrew.ports import ServiceError
from fixcrew.reader import RepoReader

SHOP = Path(__file__).parent.parent / "examples" / "shop"


@dataclass(frozen=True)
class Question:
    text: str
    way: str  # The expected way: count, search or expert.
    facts: tuple[str, ...]  # Every pattern must appear.
    source: str = ""  # A file that must be part of the evidence.
    verdict: str = ""
    never: str = ""


QUESTIONS = [
    Question("En çok hangi programlama dili kullanılmış?", "count", ("Python",)),
    Question(
        "getSum() fonksiyonu girdi olarak ne alır?", "search", ("discount", "shipping"),
        "shop/cart.py",
    ),
    Question("What does place_order return?", "search", (r"order.?id|\bid\b",), "shop/orders.py"),
    Question("transaction nerede tanımlı?", "search", (r"shop/db\.py",), "shop/db.py"),
    Question(
        "Cart class'ındaki getSum nasıl çalışıyor?",
        "expert",
        ("indirim", "kargo", r"10[_., ]?000|100[.,]00"),
        "shop/cart.py",
    ),
    Question("Projede superadmin var mı?", "expert", ("owner",), "shop/auth.py"),
    Question(
        "ACID kullanıyor mu?", "expert", ("place_order", "cancel_order", "BEGIN|transaction"),
        "shop/db.py",
    ),
    Question(
        "Dashboard'da hangi butonlar var ve ne yapıyorlar?",
        "expert",
        ("Cancel order", "Refresh"),
        "templates/dashboard.html",
    ),
    Question(
        "README'de aylık satış grafiği var diyor, gerçekten var mı?",
        "expert",
        (r"grafi[kğ]",),
        "README.md",
        "no",
    ),
    Question(
        "Sepete ürün ekleyince ne olur? Adım adım anlat.", "expert", ("addToCart",),
        "static/shop.js",
    ),
    Question("Does it support payments by credit card?", "expert", (), "", "no"),
    Question(
        "Kim kullanıcı silebilir?", "expert", ("owner",), "shop/app.py", never=r"staff da silebilir"
    ),
    Question("Bu repoyu anlat", "expert", ("SQLite", "Flask", r"dashboard|panel"), "shop/app.py"),
    Question("What happens when a product is out of stock while ordering?", "expert",
             ("409|out of stock", "ROLLBACK|roll(ed)? ?back|undone"), "shop/orders.py"),
    # Prices are cents, and the comment about free shipping disagrees with the code at 100.00.
    Question("Sepette indirim nasıl hesaplanıyor?", "expert", (r"1 ?- ?(discount|indirim)",),
             "shop/cart.py", never=r"\d[._]?000 ?TL"),
]  # fmt: skip


def judge(question: Question, answer: Any) -> list[str]:
    problems = []
    if answer.way != question.way:
        problems.append(f"answered by {answer.way}, expected {question.way}")
    problems += [
        f"missing {fact}" for fact in question.facts if not re.search(fact, answer.text, re.I)
    ]
    if question.source and question.source not in {source.path for source in answer.sources}:
        problems.append(f"no evidence from {question.source}")
    if question.verdict and answer.verdict != question.verdict:
        problems.append(f"verdict {answer.verdict or 'none'}, expected {question.verdict}")
    if question.never and re.search(question.never, answer.text, re.I):
        problems.append(f"contains {question.never}")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--only", type=int, nargs="*", help="numbers of single questions")
    args = parser.parse_args()
    client = ModelClient(load_keys(), health_file=cache_folder() / "models.json")
    chosen = [q for n, q in enumerate(QUESTIONS, 1) if not args.only or n in args.only]
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder) / "shop"
        shutil.copytree(SHOP, repo, ignore=shutil.ignore_patterns("__pycache__"))
        index = RepoIndex(RepoReader(repo), database=Path(folder) / "index.sqlite")
        index.update()
        index.embed(client)
        print(f"Search by meaning: {index.semantic_note[:80]}")

        def ask(question: Question) -> dict[str, Any]:
            try:
                answer = RepoChat(index, client).ask(question.text)
            except ServiceError as error:
                return {"question": question.text, "problems": [str(error)[:300]]}
            return {
                "question": question.text,
                "problems": judge(question, answer),
                "way": answer.way,
                "verdict": answer.verdict,
                "seconds": answer.seconds,
                "tokens": answer.tokens,
                "models": answer.models,
                "answer": answer.text,
                "evidence": [f"{s.path}:{s.start_line}-{s.end_line}" for s in answer.sources],
            }

        with ThreadPoolExecutor(args.jobs) as pool:
            rows = []
            for row in pool.map(ask, chosen):
                rows.append(row)
                mark = "ok " if not row["problems"] else "BAD"
                note = "; ".join(row["problems"])
                print(f"{mark} {row.get('seconds', 0):>5} s  {row['question']}  {note}", flush=True)
        index.close()
    if not args.only:
        results = Path(__file__).parent / "results"
        results.mkdir(exist_ok=True)
        text = json.dumps(rows, indent=1, ensure_ascii=False)
        (results / "chat.json").write_text(text + "\n", "utf-8")
    print(f"\n{sum(not row['problems'] for row in rows)} of {len(rows)} passed")


if __name__ == "__main__":
    main()
