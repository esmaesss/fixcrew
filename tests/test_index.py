import shutil
import subprocess
from pathlib import Path

import pytest

from fixcrew.index import RepoIndex
from fixcrew.models import CodeRef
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
