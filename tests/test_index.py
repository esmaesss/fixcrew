import shutil
import subprocess
from pathlib import Path

import pytest

from fixcrew.index import RepoIndex
from fixcrew.models import CodeRef
from fixcrew.ports import ServiceError
from fixcrew.reader import RepoReader

SHOP = Path(__file__).parent.parent / "examples" / "shop"


@pytest.fixture
def shop(tmp_path):
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root)
    index = RepoIndex(RepoReader(root), database=tmp_path / "index.sqlite")
    index.update()
    yield index
    index.close()


def test_method_is_found_with_its_inputs(shop):
    (symbol,) = shop.symbols("getSum()")
    assert symbol.qualified == "Cart.getSum" and symbol.returns == "int"
    assert symbol.params == ("discount: float = 0.0", "shipping: int = 500")
    assert shop.symbols("Cart.getSum") == shop.symbols("cart.getsum") == [symbol]


def test_words_inside_names_are_searchable(shop):
    assert "cancel" in shop.search("cancel order")[0].text.lower()
    assert any(chunk.path == "shop/auth.py" for chunk in shop.search("role required"))
    assert shop.search('") OR * NEAR(') is not None


def test_facts_cover_routes_buttons_and_calls(shop):
    routes = {(fact.detail, fact.name) for fact in shop.facts("route")}
    assert ("GET", "/dashboard") in routes and ("DELETE", "/api/users/<int:user_id>") in routes
    buttons = {fact.name: fact.detail for fact in shop.facts("button")}
    assert "cancelOrder" in buttons["Cancel order"] and "Refresh" in buttons
    (call,) = [f for f in shop.facts("call", name="place_order") if f.path == "shop/app.py"]
    assert shop.enclosing(call.path, call.line) == "create_order"


def test_only_changed_files_are_read_again(shop):
    root = shop.reader.root
    assert shop.update() == 0
    (root / "shop/cart.py").write_text("def brand_new(a, b): pass\n")
    (root / "README.md").unlink()
    assert shop.update() == 2
    assert not shop.symbols("getSum") and shop.symbols("brand_new")
    assert not [chunk for chunk in shop.search("monthly sales chart") if chunk.path == "README.md"]


def test_every_line_of_code_is_in_a_chunk(shop):
    for path in shop.reader.files:
        covered = set()
        for start, end in shop._all("SELECT start, end FROM chunks WHERE path=?", path):
            covered |= set(range(start, end + 1))
        lines = shop.reader.lines(path)
        assert not [n for n, line in enumerate(lines, 1) if line.strip() and n not in covered]


def test_two_programs_can_create_the_same_index(shop, tmp_path):
    other = RepoIndex(shop.reader, database=tmp_path / "index.sqlite")
    assert other.update() == 0 and other.symbols("getSum")
    other.close()


def test_languages_are_counted(shop):
    assert shop.reader.languages()[0][0] == "Python"
    assert "Routes:" in shop.project_map()


def test_reader_hides_secrets_ignored_files_and_links(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", root], check=True)
    for name, text in {
        ".env": "KEY=1", ".gitignore": "ignored.txt\n", "ignored.txt": "x", "ok.py": "a = 1\n",
        "package-lock.json": "{}", "data.bin": "a\0b",
    }.items():  # fmt: skip
        (root / name).write_text(text)
    (tmp_path / "outside.txt").write_text("secret")
    (root / "link.txt").symlink_to(tmp_path / "outside.txt")
    reader = RepoReader(root)
    assert reader.files == [".gitignore", "ok.py"]
    for path in (".env", "link.txt", "../outside.txt", "/etc/passwd"):
        with pytest.raises(KeyError):
            reader.text(path)
    assert reader.valid_ref(CodeRef(path="ok.py", start_line=1, end_line=1))
    assert not reader.valid_ref(CodeRef(path="ok.py", start_line=1, end_line=2))


class Embedder:
    """Like the free plan: a number of texts per minute, and nothing after `daily`."""

    def __init__(self, per_minute=1000, daily=10**6, biggest=1000):
        self.per_minute, self.daily, self.biggest = per_minute, daily, biggest
        self.now = 0.0
        self.sent = []
        self.used = 0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.used = 0

    def embed(self, texts, *, model=None):
        self.now += 1
        if len(self.sent) + len(texts) > self.daily:
            raise ServiceError("daily quota used up. HTTP 429")
        if self.used + len(texts) > self.per_minute or len(texts) > self.biggest:
            raise ServiceError("HTTP 429")
        self.used += len(texts)
        self.sent += texts
        return [[float(len(text)), 1.0] for text in texts], "fake/embedder"

    def fill(self, index, seconds=1500):
        return index.embed_patiently(self, seconds=seconds, clock=self.clock, sleep=self.sleep)


@pytest.fixture
def big(tmp_path):
    root = tmp_path / "big"
    root.mkdir()
    for number in range(150):
        (root / f"m{number}.py").write_text(f"def f{number}():\n    return {number}\n")
    index = RepoIndex(RepoReader(root), database=tmp_path / "big.sqlite")
    index.update()
    yield index
    index.close()


def test_quota_per_minute_is_waited_for(big):
    model = Embedder(per_minute=50)
    assert model.fill(big) == 0 and big.semantic_note.startswith("ready")
    assert len(model.sent) == len(set(model.sent)) >= 150  # Nothing is sent twice.
    assert model.now < 5 * 61


def test_too_much_text_at_once_is_split(big):
    assert Embedder(biggest=10).fill(big) == 0


@pytest.mark.parametrize("model", [Embedder(daily=48), Embedder(per_minute=0)])
def test_an_index_that_cannot_be_finished_stops_and_keeps_its_part(big, model):
    total = big._missing()
    assert model.fill(big) == total - len(model.sent)
    assert model.now < 6 * 61
    assert Embedder().fill(big) == 0


def test_time_limit_is_kept(big):
    model = Embedder(per_minute=48)
    assert model.fill(big, seconds=100) > 0 and model.now <= 100


def test_a_question_does_not_use_up_the_quota(big):
    model = Embedder()
    assert not big.embed(model, at_most=60) and not model.sent
    model.fill(big)
    assert big.embed(model, at_most=60)


def test_vectors_of_deleted_code_are_removed(big):
    model = Embedder()
    model.fill(big)
    (big.reader.root / "m1.py").unlink()
    (big.reader.root / "m2.py").write_text("def other():\n    return 'new'\n")
    big.update()
    assert big.compact() >= 2 and big.compact() == 0
    sent = len(model.sent)
    assert model.fill(big) == 0 and len(model.sent) - sent == big_changes(model, sent)


def big_changes(model, sent):
    return sum("m2.py" in text for text in model.sent[sent:])


def test_code_comes_before_tests_and_documents(tmp_path):
    for name in ("a_notes.md", "data.json", "test_a.py", "zz.py", "src/contest.py", "ui/x.test.ts"):
        (tmp_path / "r" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "r" / name).write_text("def one():\n    return 1\n")
    index = RepoIndex(RepoReader(tmp_path / "r"), database=tmp_path / "i.sqlite")
    index.update()
    model = Embedder()
    index.embed(model)
    order = list(dict.fromkeys(text.split()[0] for text in model.sent))
    assert set(order[:2]) == {"zz.py", "src/contest.py"}
    assert set(order[2:4]) == {"test_a.py", "ui/x.test.ts"}
    index.close()
