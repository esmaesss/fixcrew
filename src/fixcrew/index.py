"""A searchable index of one repo in a local SQLite file.

Combines exact names, words (SQLite FTS5) and, when an embedding model answers, meaning.
Only changed files are read again.
"""

import hashlib
import os
import re
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

import numpy as np

from fixcrew.llm import ModelClient
from fixcrew.parsing import Chunk, Fact, Symbol, parse_file
from fixcrew.ports import ServiceError
from fixcrew.reader import LANGUAGES, RepoReader
from fixcrew.workflows import workflow_summary

VERSION = "4"  # Change this when the parser or the tables change: old indexes are rebuilt.
EMBED_BATCH = 48
QUOTA_WINDOW = 61  # Seconds. The free quota of Gemini counts texts per minute.
EMBED_CHARS = 5000

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, digest TEXT, lines INTEGER);
CREATE TABLE IF NOT EXISTS symbols(
    name TEXT, qualified TEXT, kind TEXT, path TEXT, start INTEGER, end INTEGER,
    signature TEXT, doc TEXT, params TEXT, returns TEXT);
CREATE INDEX IF NOT EXISTS symbol_names ON symbols(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS facts(kind TEXT, name TEXT, path TEXT, line INTEGER, detail TEXT);
CREATE INDEX IF NOT EXISTS fact_names ON facts(kind, name);
CREATE TABLE IF NOT EXISTS chunks(
    id INTEGER PRIMARY KEY, path TEXT, start INTEGER, end INTEGER, name TEXT, text TEXT,
    digest TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(path, name, text, content='');
CREATE TABLE IF NOT EXISTS vectors(digest TEXT, model TEXT, data BLOB, PRIMARY KEY(digest, model));
"""


def cache_folder() -> Path:
    base = os.environ.get("FIXCREW_CACHE") or os.environ.get("XDG_CACHE_HOME")
    return Path(base) / "fixcrew" if base else Path.home() / ".cache" / "fixcrew"


def split_words(text: str) -> str:
    """Add the parts of names: `getSum` is also found as "get sum"."""
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).replace("_", " ")
    return f"{text}\n{parts}" if parts != text else text


def _later(path: str) -> int:
    """The daily quota can end before the work does, so the code itself comes first."""
    if PurePosixPath(path).suffix.lower() not in LANGUAGES:
        return 2
    return int(bool(re.search(r"(^|[/_.])(tests?|spec|__tests__)([/_.]|$)", path)))


class RepoIndex:
    def __init__(self, reader: RepoReader, *, database: Path | None = None) -> None:
        self.reader = reader
        if database is None:
            name = hashlib.sha256(str(reader.root).encode()).hexdigest()[:16]
            database = cache_folder() / f"{name}.sqlite"
        database.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            database, check_same_thread=False, isolation_level=None, timeout=60
        )
        self._matrix: tuple[str, list[int], np.ndarray] | None = None
        self.semantic_note = "not built yet"
        self.updated = False  # Whether files changed since this index was opened.
        with self._writing():
            if self._version() != VERSION:
                tables = ("meta", "files", "symbols", "facts", "chunks", "words", "vectors")
                for table in tables:
                    self._db.execute(f"DROP TABLE IF EXISTS {table}")
                for statement in SCHEMA.split(";"):
                    self._db.execute(statement)
                self._db.execute("INSERT INTO meta VALUES('version', ?)", (VERSION,))

    @contextmanager
    def _writing(self) -> Iterator[None]:
        """One writer at a time, also when two FixCrew processes use the same index."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _version(self) -> str | None:
        try:
            row = self._db.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        except sqlite3.OperationalError:
            return None
        return row[0] if row else None

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _all(self, sql: str, *values: object) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    def update(self) -> int:
        """Bring the index in line with the files on disk. Returns how many files changed."""
        self.reader.refresh()
        current = {}
        for path in self.reader.files:
            data = (self.reader.root / path).read_bytes()
            current[path] = hashlib.sha256(data).hexdigest()
        with self._writing():
            known = dict(self._all("SELECT path, digest FROM files"))
            changed = [path for path, digest in current.items() if known.get(path) != digest]
            removed = [path for path in known if path not in current]
            for path in (*removed, *changed):
                self._forget(path)
            for path in changed:
                self._add(path, current[path])
        if changed or removed:
            self._matrix = None
            self.updated = True
        return len(changed) + len(removed)

    def _forget(self, path: str) -> None:
        rows = self._db.execute(
            "SELECT id, path, name, text FROM chunks WHERE path=?", (path,)
        ).fetchall()
        for number, chunk_path, name, text in rows:
            self._db.execute(
                "INSERT INTO words(words, rowid, path, name, text) VALUES('delete', ?, ?, ?, ?)",
                (number, split_words(chunk_path), split_words(name), split_words(text)),
            )
        for table in ("files", "symbols", "facts", "chunks"):
            self._db.execute(f"DELETE FROM {table} WHERE path=?", (path,))

    def _add(self, path: str, digest: str) -> None:
        text = self.reader.text(path)
        try:
            parsed = parse_file(path, text)
        except (RecursionError, ValueError):
            return  # A strange file must not stop the rest. It stays readable by path.
        self._db.execute(
            "INSERT INTO files VALUES(?, ?, ?)", (path, digest, len(text.splitlines()))
        )
        self._db.executemany(
            "INSERT INTO symbols VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (s.name, s.qualified, s.kind, s.path, s.start, s.end, s.signature, s.doc,
                 "\x1f".join(s.params), s.returns)
                for s in parsed.symbols
            ],
        )  # fmt: skip
        self._db.executemany(
            "INSERT INTO facts VALUES(?, ?, ?, ?, ?)",
            [(f.kind, f.name, f.path, f.line, f.detail) for f in parsed.facts],
        )
        for chunk in parsed.chunks:
            content = f"{chunk.path} {chunk.name}\n{chunk.text}"[:EMBED_CHARS]
            cursor = self._db.execute(
                "INSERT INTO chunks(path, start, end, name, text, digest) VALUES(?, ?, ?, ?, ?, ?)",
                (chunk.path, chunk.start, chunk.end, chunk.name, chunk.text,
                 hashlib.sha256(content.encode()).hexdigest()),
            )  # fmt: skip
            self._db.execute(
                "INSERT INTO words(rowid, path, name, text) VALUES(?, ?, ?, ?)",
                (cursor.lastrowid, split_words(chunk.path), split_words(chunk.name),
                 split_words(chunk.text)),
            )  # fmt: skip

    def _missing(self) -> int:
        """How many pieces have no meaning vector yet."""
        return self._all(
            "SELECT count(DISTINCT digest) FROM chunks WHERE digest NOT IN (SELECT digest FROM "
            "vectors WHERE model = (SELECT value FROM meta WHERE key='embedding'))"
        )[0][0]

    def fingerprint(self) -> tuple:
        """Differs if meaning vectors were added or removed."""
        return self._all("SELECT count(*), coalesce(sum(rowid), 0) FROM vectors")[0]

    def compact(self) -> int:
        """Forget the vectors of code that is gone, so that a stored index does not only grow."""
        with self._writing():
            gone = self._db.execute(
                "DELETE FROM vectors WHERE digest NOT IN (SELECT digest FROM chunks)"
            ).rowcount
        if gone:
            with self._lock:
                self._db.execute("VACUUM")
        return gone

    def embed_patiently(
        self,
        client: ModelClient,
        *,
        seconds: float,
        say: Callable[[str], None] = lambda line: None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> int:
        """Like `embed`, but wait whenever a quota is used up. Returns how many are missing."""
        end = clock() + seconds
        batch = EMBED_BATCH
        failures = 0  # In a row, without any progress.
        left = self._missing()
        while not self.embed(client, batch=batch, keep_going=lambda: clock() < end):
            before, left = left, self._missing()
            if left < before:
                failures = 0
            else:
                failures += 1
                batch = max(4, batch // 2)  # Perhaps so much text at once is the problem.
            out_of_time = clock() + QUOTA_WINDOW >= end
            if failures == 5 or out_of_time or "daily quota" in self.semantic_note:
                break
            say(f"{left} pieces left, waiting for the quota")
            sleep(QUOTA_WINDOW)
        return self._missing()

    def embed(
        self,
        client: ModelClient,
        progress: Callable[[int, int], None] = lambda done, total: None,
        *,
        at_most: int | None = None,
        batch: int = EMBED_BATCH,
        keep_going: Callable[[], bool] = lambda: True,
    ) -> bool:
        """Add meaning vectors for new pieces. The index still works if this fails.

        With more than `at_most` new pieces nothing is sent. Then the quota is left for questions.
        """
        chunks = self._all("SELECT digest, path, name, text FROM chunks GROUP BY digest")
        row = self._all("SELECT value FROM meta WHERE key='embedding'")
        model = row[0][0] if row else None
        have = {d for (d,) in self._all("SELECT digest FROM vectors WHERE model=?", model or "")}
        missing = sorted(
            (item for item in chunks if item[0] not in have), key=lambda item: _later(item[1])
        )
        if at_most is not None and len(missing) > at_most:
            self.semantic_note = f"incomplete: {len(missing)} of {len(chunks)} pieces are missing"
            return False
        try:
            for start in range(0, len(missing), batch):
                if not keep_going():
                    self.semantic_note = "incomplete: out of time"
                    return False
                part = missing[start : start + batch]
                texts = [f"{path} {name}\n{text}"[:EMBED_CHARS] for _, path, name, text in part]
                vectors, used = client.embed(texts, model=model)
                model = used
                with self._writing():
                    self._db.execute("INSERT OR REPLACE INTO meta VALUES('embedding', ?)", (used,))
                    self._db.executemany(
                        "INSERT OR REPLACE INTO vectors VALUES(?, ?, ?)",
                        [
                            (item[0], used, np.asarray(vector, dtype=np.float32).tobytes())
                            for item, vector in zip(part, vectors, strict=True)
                        ],
                    )
                self._matrix = None
                progress(min(start + batch, len(missing)), len(missing))
        except ServiceError as error:
            self.semantic_note = f"incomplete: {error}"
            return False
        self.semantic_note = f"ready ({model})" if model else "empty repo"
        return True

    def symbols(self, name: str, limit: int = 20) -> list[Symbol]:
        """Find definitions by name, `Class.method`, or a part of the name."""
        name = name.strip().strip("`").removesuffix("()")
        short = name.rsplit(".", 1)[-1]
        columns = "name, qualified, kind, path, start, end, signature, doc, params, returns"
        rows: list[tuple] = []
        for condition, value in (
            ("qualified = ?1", name),
            ("qualified = ?1 COLLATE NOCASE OR qualified LIKE '%.' || ?1", name),
            ("name = ?1 COLLATE NOCASE", short),
            ("name LIKE '%' || ?1 || '%'", short),
        ):
            sql = f"SELECT {columns} FROM symbols WHERE {condition} ORDER BY path, start LIMIT ?2"
            rows = self._all(sql, value, limit)
            if rows:
                break
        return [
            Symbol(*row[:8], params=tuple(p for p in row[8].split("\x1f") if p), returns=row[9])
            for row in rows
        ]

    def symbol_names(self) -> set[str]:
        return {name for (name,) in self._all("SELECT DISTINCT name FROM symbols")}

    def enclosing(self, path: str, line: int) -> str:
        rows = self._all(
            "SELECT qualified FROM symbols WHERE path=? AND start<=? AND end>=? "
            "ORDER BY end - start LIMIT 1",
            path,
            line,
            line,
        )
        return rows[0][0] if rows else ""

    def facts(self, *kinds: str, name: str | None = None, limit: int = 200) -> list[Fact]:
        marks = ",".join("?" * len(kinds))
        extra, values = ("AND name = ? COLLATE NOCASE", (name,)) if name else ("", ())
        rows = self._all(
            f"SELECT kind, name, path, line, detail FROM facts WHERE kind IN ({marks}) {extra} "
            "ORDER BY path, line LIMIT ?",
            *kinds,
            *values,
            limit,
        )
        return [Fact(*row) for row in rows]

    def _by_words(self, query: str, limit: int) -> list[int]:
        terms = {term for term in re.findall(r"\w{2,}", split_words(query).lower())}
        if not terms:
            return []
        # Longer words also match their endings: "admin" finds "administrator".
        match = " OR ".join(f'"{t}"*' if len(t) > 3 else f'"{t}"' for t in sorted(terms)[:40])
        return [
            number
            for (number,) in self._all(
                "SELECT rowid FROM words WHERE words MATCH ? ORDER BY bm25(words, 3, 6, 1) LIMIT ?",
                match,
                limit,
            )
        ]

    def _by_meaning(self, query: str, client: ModelClient, limit: int) -> list[int]:
        if self._matrix is None:
            row = self._all("SELECT value FROM meta WHERE key='embedding'")
            if not row:
                return []
            model = row[0][0]
            rows = self._all(
                "SELECT c.id, v.data FROM chunks c JOIN vectors v "
                "ON v.digest = c.digest AND v.model = ?",
                model,
            )
            if not rows:
                return []
            matrix = np.stack([np.frombuffer(data, dtype=np.float32) for _, data in rows])
            matrix = matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)
            self._matrix = (model, [number for number, _ in rows], matrix)
        model, numbers, matrix = self._matrix
        try:
            vectors, _ = client.embed([query], model=model)
        except ServiceError:
            return []
        vector = np.asarray(vectors[0], dtype=np.float32)
        scores = matrix @ (vector / max(float(np.linalg.norm(vector)), 1e-9))
        return [numbers[i] for i in np.argsort(-scores)[:limit]]

    def search(self, query: str, client: ModelClient | None = None, limit: int = 8) -> list[Chunk]:
        """Merge the word and meaning rankings (reciprocal rank fusion)."""
        rankings = [self._by_words(query, 40)]
        if client:
            rankings.append(self._by_meaning(query, client, 40))
        scores: Counter[int] = Counter()
        for ranking in rankings:
            for position, number in enumerate(ranking):
                scores[number] += 1 / (60 + position)
        result = []
        for number, _ in scores.most_common(limit):
            row = self._all("SELECT path, start, end, name, text FROM chunks WHERE id=?", number)
            if row:
                result.append(Chunk(*row[0]))
        return result

    def project_map(self) -> str:
        """An overview built from facts in the code, not written by a model."""
        reader = self.reader
        parts = ["Languages (files, lines):"]
        parts += [f"  {name}: {files}, {lines}" for name, files, lines in reader.languages()[:8]]
        folders = Counter("/".join(path.split("/")[:-1][:2]) or "." for path in reader.files)
        parts.append("Folders (files):")
        parts += [f"  {name}: {count}" for name, count in sorted(folders.items())[:40]]
        manifests = {
            "pyproject.toml", "requirements.txt", "package.json", "setup.py", "manage.py",
            "dockerfile", "docker-compose.yml", "compose.yml", "readme.md", "pom.xml",
            "go.mod", "cargo.toml", "main.py", "app.py", "index.js", "server.js", "index.html",
        }  # fmt: skip
        starts = [path for path in reader.files if path.split("/")[-1].lower() in manifests]
        parts.append("Entry points and manifests: " + ", ".join(starts[:25]))
        if workflows := workflow_summary(reader):
            parts.append(f"GitHub Actions (read the file before you cite it):\n{workflows}")
        routes = self.facts("route", limit=60)
        if routes:
            parts.append("Routes:")
            parts += [f"  {r.detail} {r.name} ({r.path}:{r.line})" for r in routes]
        classes = self._all(
            "SELECT qualified, path, start FROM symbols WHERE kind='class' ORDER BY path LIMIT 60"
        )
        if classes:
            parts.append("Classes: " + ", ".join(f"{n} ({p}:{s})" for n, p, s in classes))
        counts = Counter(fact.kind for fact in self.facts(*UI_KINDS, limit=5000))
        if counts:
            listed = ", ".join(f"{kind} {count}" for kind, count in counts.most_common())
            parts.append(f"UI elements: {listed}")
        return "\n".join(parts)


UI_KINDS = (
    "button", "form", "input", "select", "textarea", "a", "link", "dialog", "modal", "table",
    "nav",
)  # fmt: skip
