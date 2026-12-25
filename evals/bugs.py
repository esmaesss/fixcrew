"""20 small Python bugs of different kinds.

The crew sees the files and the issue. `hidden_test` is only used to judge the result, and
`fix` (old text, new text) proves that the hidden test can pass.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Bug:
    name: str
    title: str
    body: str
    code: str
    fix: tuple[str, str]
    hidden_test: str
    visible_test: str
    module: str = "app.py"
    more: dict[str, str] = field(default_factory=dict)

    @property
    def files(self) -> dict[str, str]:
        return {self.module: self.code, "tests/test_app.py": self.visible_test, **self.more}


BUGS = [
    Bug(
        "pagination",
        "Last page is missing",
        "With 25 items and 10 per page I only get 2 pages.",
        "def page_count(items, per_page):\n    return items // per_page\n\n\n"
        "def page(values, number, per_page=10):\n    start = (number - 1) * per_page\n"
        "    return values[start:start + per_page]\n",
        ("items // per_page", "-(-items // per_page)"),
        "from app import page_count\n\n\ndef test_hidden():\n    assert page_count(25, 10) == 3\n"
        "    assert page_count(20, 10) == 2\n    assert page_count(0, 10) == 0\n",
        "from app import page, page_count\n\n\ndef test_pages():\n    assert page_count(20, 10) == 2\n"
        "    assert page(list(range(25)), 3) == [20, 21, 22, 23, 24]\n",
    ),
    Bug(
        "shared-default",
        "Tags of one note appear in another note",
        "I create two notes without tags, add a tag to the first and the second has it too.",
        "class Note:\n    def __init__(self, text, tags=[]):\n        self.text = text\n"
        "        self.tags = tags\n\n    def tag(self, name):\n        if name not in self.tags:\n"
        "            self.tags.append(name)\n",
        (
            "tags=[]):\n        self.text = text\n        self.tags = tags",
            "tags=None):\n        self.text = text\n        self.tags = list(tags or [])",
        ),
        "from app import Note\n\n\ndef test_hidden():\n    a, b = Note('a'), Note('b')\n"
        "    a.tag('x')\n    assert b.tags == [] and a.tags == ['x']\n"
        "    assert Note('c', ['y']).tags == ['y']\n",
        "from app import Note\n\n\ndef test_tag_once():\n    note = Note('a', [])\n    note.tag('x')\n"
        "    note.tag('x')\n    assert note.tags == ['x']\n",
    ),
    Bug(
        "leap-year",
        "Year 1900 is treated as a leap year",
        "days_in_month(1900, 2) returns 29 but February 1900 had 28 days. 2000 is correct.",
        "DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]\n\n\n"
        "def is_leap(year):\n    return year % 4 == 0\n\n\ndef days_in_month(year, month):\n"
        "    if month == 2 and is_leap(year):\n        return 29\n    return DAYS[month - 1]\n",
        ("year % 4 == 0", "year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)"),
        "from app import days_in_month\n\n\ndef test_hidden():\n"
        "    assert [days_in_month(y, 2) for y in (1900, 2000, 2023, 2024, 2100)] == "
        "[28, 29, 28, 29, 28]\n",
        "from app import days_in_month\n\n\ndef test_days():\n    assert days_in_month(2024, 2) == 29\n"
        "    assert days_in_month(2023, 4) == 30\n",
    ),
    Bug(
        "remove-while-looping",
        "Some expired sessions stay in the list",
        "When two expired sessions are next to each other, cleanup only removes the first one.",
        "def cleanup(sessions, now):\n    for session in sessions:\n"
        "        if session['expires'] <= now:\n            sessions.remove(session)\n"
        "    return sessions\n",
        ("for session in sessions:", "for session in list(sessions):"),
        "from app import cleanup\n\n\ndef test_hidden():\n"
        "    old = [{'id': 1, 'expires': 1}, {'id': 2, 'expires': 1}, {'id': 3, 'expires': 9}]\n"
        "    assert [s['id'] for s in cleanup(old, 5)] == [3]\n",
        "from app import cleanup\n\n\ndef test_one():\n    assert cleanup([{'expires': 1}], 5) == []\n"
        "    assert len(cleanup([{'expires': 9}], 5)) == 1\n",
    ),
    Bug(
        "csv-quotes",
        "Import breaks when a name contains a comma",
        'The line `1,"Doe, Jane",30` gives four columns instead of three.',
        "def read_rows(text):\n    rows = []\n    for line in text.strip().splitlines():\n"
        "        rows.append(line.split(','))\n    return rows\n",
        (
            "    rows = []\n    for line in text.strip().splitlines():\n"
            "        rows.append(line.split(','))\n    return rows\n",
            "    import csv\n    return list(csv.reader(text.strip().splitlines()))\n",
        ),
        "from app import read_rows\n\n\ndef test_hidden():\n"
        "    assert read_rows('1,\"Doe, Jane\",30\\n2,Bo,4') == "
        "[['1', 'Doe, Jane', '30'], ['2', 'Bo', '4']]\n",
        "from app import read_rows\n\n\ndef test_plain():\n    assert read_rows('a,b\\nc,d') == "
        "[['a', 'b'], ['c', 'd']]\n",
    ),
    Bug(
        "swallowed-zero",
        "Discount of 0 is replaced by the default",
        "price(100, discount=0) returns 90. I expect 100, because I asked for no discount.",
        "DEFAULT = 10\n\n\ndef price(amount, discount=None):\n    percent = discount or DEFAULT\n"
        "    return amount * (100 - percent) / 100\n",
        ("discount or DEFAULT", "DEFAULT if discount is None else discount"),
        "from app import price\n\n\ndef test_hidden():\n    assert price(100, discount=0) == 100\n"
        "    assert price(100) == 90 and price(100, 25) == 75\n",
        "from app import price\n\n\ndef test_default():\n    assert price(100) == 90\n",
    ),
    Bug(
        "late-binding",
        "All generated buttons do the same",
        "make_handlers(['a', 'b']) gives two functions, but both return 'clicked b'.",
        "def make_handlers(names):\n    handlers = []\n    for name in names:\n"
        "        handlers.append(lambda: f'clicked {name}')\n    return handlers\n",
        ("lambda: f", "lambda name=name: f"),
        "from app import make_handlers\n\n\ndef test_hidden():\n"
        "    assert [h() for h in make_handlers(['a', 'b', 'c'])] == "
        "['clicked a', 'clicked b', 'clicked c']\n",
        "from app import make_handlers\n\n\ndef test_one():\n"
        "    assert make_handlers(['x'])[0]() == 'clicked x'\n",
    ),
    Bug(
        "binary-search",
        "Search never finds the last element",
        "find([1, 3, 5], 5) returns -1.",
        "def find(values, wanted):\n    low, high = 0, len(values) - 1\n    while low < high:\n"
        "        middle = (low + high) // 2\n        if values[middle] == wanted:\n"
        "            return middle\n        if values[middle] < wanted:\n            low = middle + 1\n"
        "        else:\n            high = middle - 1\n    return -1\n",
        ("while low < high", "while low <= high"),
        "from app import find\n\n\ndef test_hidden():\n    for size in range(8):\n"
        "        values = list(range(0, size * 2, 2))\n"
        "        assert [find(values, v) for v in values] == list(range(size))\n"
        "        assert find(values, 1) == -1\n",
        "from app import find\n\n\ndef test_middle():\n    assert find([1, 3, 5], 3) == 1\n"
        "    assert find([], 3) == -1\n",
    ),
    Bug(
        "path-escape",
        "Security: download can leave the folder",
        "read_upload('../secret.txt') returns a file outside of the uploads folder. It should "
        "raise PermissionError. Normal names and sub folders must keep working.",
        "from pathlib import Path\n\n\ndef read_upload(folder, name):\n"
        "    path = Path(folder) / name\n    return path.read_text()\n",
        (
            "    path = Path(folder) / name\n",
            "    path = (Path(folder) / name).resolve()\n"
            "    if not path.is_relative_to(Path(folder).resolve()):\n"
            "        raise PermissionError(name)\n",
        ),
        "import pytest\n\nfrom app import read_upload\n\n\ndef test_hidden(tmp_path):\n"
        "    (tmp_path / 'up' / 'sub').mkdir(parents=True)\n    (tmp_path / 'up2').mkdir()\n"
        "    (tmp_path / 'secret.txt').write_text('s')\n    (tmp_path / 'up2' / 'x').write_text('s')\n"
        "    (tmp_path / 'up' / 'sub' / 'a').write_text('ok')\n"
        "    assert read_upload(tmp_path / 'up', 'sub/a') == 'ok'\n"
        "    for bad in ('../secret.txt', '../up2/x', str(tmp_path / 'secret.txt')):\n"
        "        with pytest.raises(PermissionError):\n            read_upload(tmp_path / 'up', bad)\n",
        "from app import read_upload\n\n\ndef test_read(tmp_path):\n"
        "    (tmp_path / 'a.txt').write_text('hi')\n    assert read_upload(tmp_path, 'a.txt') == 'hi'\n",
    ),
    Bug(
        "sql-injection",
        "Search fails for names with an apostrophe",
        'find_user(db, "O\'Brien") raises sqlite3.OperationalError.',
        "def find_user(db, name):\n"
        "    return db.execute(f\"SELECT id FROM users WHERE name = '{name}'\").fetchall()\n",
        (
            "f\"SELECT id FROM users WHERE name = '{name}'\"",
            '"SELECT id FROM users WHERE name = ?", (name,)',
        ),
        "import sqlite3\n\nfrom app import find_user\n\n\ndef test_hidden():\n"
        "    db = sqlite3.connect(':memory:')\n    db.execute('CREATE TABLE users(id, name)')\n"
        "    db.execute('INSERT INTO users VALUES(1, ?)', (\"O'Brien\",))\n"
        '    assert find_user(db, "O\'Brien") == [(1,)]\n'
        "    assert find_user(db, \"' OR '1'='1\") == []\n",
        "import sqlite3\n\nfrom app import find_user\n\n\ndef test_find():\n"
        "    db = sqlite3.connect(':memory:')\n    db.execute('CREATE TABLE users(id, name)')\n"
        "    db.execute(\"INSERT INTO users VALUES(1, 'Ada')\")\n"
        "    assert find_user(db, 'Ada') == [(1,)]\n",
    ),
    Bug(
        "cache-key",
        "Currency is ignored after the first call",
        "convert(10, 'EUR') and then convert(10, 'GBP') return the same number.",
        "RATES = {'EUR': 2, 'GBP': 3}\n_cache = {}\n\n\ndef convert(amount, currency):\n"
        "    if amount not in _cache:\n        _cache[amount] = amount * RATES[currency]\n"
        "    return _cache[amount]\n",
        (
            "    if amount not in _cache:\n        _cache[amount] = amount * RATES[currency]\n"
            "    return _cache[amount]\n",
            "    key = (amount, currency)\n    if key not in _cache:\n"
            "        _cache[key] = amount * RATES[currency]\n    return _cache[key]\n",
        ),
        "from app import convert\n\n\ndef test_hidden():\n"
        "    assert [convert(10, 'EUR'), convert(10, 'GBP'), convert(10, 'EUR')] == [20, 30, 20]\n",
        "from app import convert\n\n\ndef test_eur():\n    assert convert(7, 'EUR') == 14\n",
    ),
    Bug(
        "shallow-copy",
        "Changing a copied config changes the original",
        "copy = with_debug(config) also switches on debug in config itself.",
        "def with_debug(config):\n    result = dict(config)\n    result['log']['debug'] = True\n"
        "    return result\n",
        ("result = dict(config)", "result = {**config, 'log': dict(config['log'])}"),
        "from app import with_debug\n\n\ndef test_hidden():\n"
        "    config = {'log': {'debug': False, 'file': 'x'}, 'a': 1}\n"
        "    assert with_debug(config) == {'log': {'debug': True, 'file': 'x'}, 'a': 1}\n"
        "    assert config['log']['debug'] is False\n",
        "from app import with_debug\n\n\ndef test_debug():\n"
        "    assert with_debug({'log': {}})['log']['debug'] is True\n",
    ),
    Bug(
        "sort-numbers",
        "Versions are sorted wrongly",
        "newest(['1.9', '1.10']) returns 1.9, but 1.10 is newer.",
        "def newest(versions):\n    return max(versions)\n",
        ("max(versions)", "max(versions, key=lambda v: [int(p) for p in v.split('.')])"),
        "from app import newest\n\n\ndef test_hidden():\n    assert newest(['1.9', '1.10']) == '1.10'\n"
        "    assert newest(['2.0', '10.0', '9.9.9']) == '10.0'\n",
        "from app import newest\n\n\ndef test_newest():\n    assert newest(['1.0', '1.2']) == '1.2'\n",
    ),
    Bug(
        "generator-twice",
        "Average is always an error for generators",
        "average(x for x in [1, 2, 3]) raises ZeroDivisionError. Lists work.",
        "def average(numbers):\n    total = sum(numbers)\n    count = len(list(numbers))\n"
        "    return total / count\n",
        ("    total = sum", "    numbers = list(numbers)\n    total = sum"),
        "from app import average\n\n\ndef test_hidden():\n    assert average(x for x in [1, 2, 3]) == 2\n"
        "    assert average([1, 2]) == 1.5\n",
        "from app import average\n\n\ndef test_list():\n    assert average([1, 2, 3]) == 2\n",
    ),
    Bug(
        "two-files",
        "Users with upper case mail addresses cannot log in",
        "I registered as Ada@Example.com. Logging in with ada@example.com fails, and so does "
        "Ada@Example.com. Mail addresses should not depend on upper or lower case.",
        "from store import Store\n\nstore = Store()\n\n\ndef register(mail, password):\n"
        "    store.save(mail, password)\n\n\ndef login(mail, password):\n"
        "    return store.load(mail.lower()) == password\n",
        ("store.save(mail, password)", "store.save(mail.lower(), password)"),
        "from app import login, register\n\n\ndef test_hidden():\n"
        "    register('Ada@Example.com', 'pw')\n    assert login('ada@example.com', 'pw')\n"
        "    assert login('Ada@Example.com', 'pw')\n    assert not login('ada@example.com', 'no')\n",
        "from app import login, register\n\n\ndef test_login():\n    register('bo@example.com', 'pw')\n"
        "    assert login('bo@example.com', 'pw')\n",
        more={
            "store.py": "class Store:\n    def __init__(self):\n        self._data = {}\n\n"
            "    def save(self, key, value):\n        self._data[key] = value\n\n"
            "    def load(self, key):\n        return self._data.get(key)\n"
        },
    ),
    Bug(
        "rollback",
        "Money disappears when a transfer fails",
        "transfer to an unknown account raises KeyError, but the money is already gone from the "
        "first account. The error is fine, the balances should stay the same.",
        "def transfer(accounts, source, target, amount):\n    if accounts[source] < amount:\n"
        "        raise ValueError('not enough money')\n    accounts[source] -= amount\n"
        "    accounts[target] += amount\n",
        (
            "    accounts[source] -= amount\n",
            "    accounts[target]\n    accounts[source] -= amount\n",
        ),
        "import pytest\n\nfrom app import transfer\n\n\ndef test_hidden():\n"
        "    accounts = {'a': 10, 'b': 0}\n    with pytest.raises(KeyError):\n"
        "        transfer(accounts, 'a', 'x', 5)\n    assert accounts == {'a': 10, 'b': 0}\n"
        "    transfer(accounts, 'a', 'b', 5)\n    assert accounts == {'a': 5, 'b': 5}\n",
        "import pytest\n\nfrom app import transfer\n\n\ndef test_transfer():\n"
        "    accounts = {'a': 10, 'b': 0}\n    transfer(accounts, 'a', 'b', 4)\n"
        "    assert accounts == {'a': 6, 'b': 4}\n    with pytest.raises(ValueError):\n"
        "        transfer(accounts, 'a', 'b', 100)\n",
    ),
    Bug(
        "float-money",
        "Invoice total is off by a cent",
        "total(['0.10', '0.20']) should be the text 0.30, and total(['1.005']) should be 1.01 "
        "(we always round half up).",
        "def total(prices):\n    return f'{sum(float(p) for p in prices):.2f}'\n",
        (
            "    return f'{sum(float(p) for p in prices):.2f}'\n",
            "    from decimal import ROUND_HALF_UP, Decimal\n\n"
            "    value = sum((Decimal(p) for p in prices), Decimal(0))\n"
            "    return str(value.quantize(Decimal('0.01'), ROUND_HALF_UP))\n",
        ),
        "from app import total\n\n\ndef test_hidden():\n    assert total(['0.10', '0.20']) == '0.30'\n"
        "    assert total(['1.005']) == '1.01' and total(['2.675']) == '2.68'\n"
        "    assert total([]) == '0.00'\n",
        "from app import total\n\n\ndef test_total():\n    assert total(['1.00', '2.50']) == '3.50'\n",
    ),
    Bug(
        "recursion-cycle",
        "Crash when two folders link to each other",
        "size('a') raises RecursionError if a contains b and b links back to a. Every folder "
        "should be counted once.",
        "def size(folders, name):\n    folder = folders[name]\n"
        "    return folder['size'] + sum(size(folders, child) for child in folder['children'])\n",
        (
            "def size(folders, name):\n    folder = folders[name]\n"
            "    return folder['size'] + sum(size(folders, child) for child in folder['children'])\n",
            "def size(folders, name):\n    seen, todo = set(), [name]\n    while todo:\n"
            "        current = todo.pop()\n        if current not in seen:\n"
            "            seen.add(current)\n            todo += folders[current]['children']\n"
            "    return sum(folders[item]['size'] for item in seen)\n",
        ),
        "from app import size\n\n\ndef test_hidden():\n"
        "    data = {'a': {'size': 1, 'children': ['b', 'c']}, 'b': {'size': 2, 'children': ['a']},"
        " 'c': {'size': 4, 'children': ['b']}}\n    assert size(data, 'a') == 7\n"
        "    assert size(data, 'a') == 7\n",
        "from app import size\n\n\ndef test_size():\n"
        "    data = {'a': {'size': 1, 'children': ['b']}, 'b': {'size': 2, 'children': []}}\n"
        "    assert size(data, 'a') == 3\n",
    ),
    Bug(
        "unicode",
        "Slugs lose Turkish letters",
        "slug('Işık Çağrı') returns 'k-ar' or similar. I expect 'isik-cagri'.",
        "import re\n\n\ndef slug(title):\n    text = re.sub(r'[^a-z0-9]+', '-', title.lower())\n"
        "    return text.strip('-')\n",
        (
            "title.lower())",
            "title.translate(str.maketrans('ıİşŞçÇğĞöÖüÜ', 'iisSccggoouu')).lower())",
        ),
        "from app import slug\n\n\ndef test_hidden():\n    assert slug('Işık Çağrı') == 'isik-cagri'\n"
        "    assert slug('Öğün Üşüdü!') == 'ogun-usudu'\n    assert slug('Hello, World') == "
        "'hello-world'\n",
        "from app import slug\n\n\ndef test_slug():\n    assert slug('Hello, World!') == 'hello-world'\n",
    ),
    Bug(
        "off-by-one-day",
        "Bookings that touch are reported as a conflict",
        "A booking until 12 and one from 12 overlap according to conflicts(). The end is "
        "exclusive, so this is allowed.",
        "def conflicts(first, second):\n    return first[0] <= second[1] and second[0] <= first[1]\n",
        (
            "first[0] <= second[1] and second[0] <= first[1]",
            "first[0] < second[1] and second[0] < first[1]",
        ),
        "from app import conflicts\n\n\ndef test_hidden():\n    assert not conflicts((10, 12), (12, 14))\n"
        "    assert not conflicts((12, 14), (10, 12))\n    assert conflicts((10, 12), (11, 14))\n"
        "    assert conflicts((10, 20), (12, 13))\n",
        "from app import conflicts\n\n\ndef test_conflict():\n    assert conflicts((1, 5), (2, 3))\n"
        "    assert not conflicts((1, 2), (5, 6))\n",
    ),
]
