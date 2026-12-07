import json
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import sqlite_vec

from belay.chunking.model import Chunk

COLUMNS = ("id, collection, source, branch, path, start_line, end_line, symbol, lang, text, sha256, "
           "commit_sha, author, tags, indexed_at, model")
TOKEN = re.compile(r"\w+")


@dataclass(frozen=True)
class ChunkRow:
    id: int
    collection: str
    source: str
    branch: str
    path: str
    start_line: int
    end_line: int
    symbol: str | None
    lang: str
    text: str
    sha256: str
    commit: str
    author: str | None
    tags: list[str]
    indexed_at: str
    model: str

    @property
    def body(self) -> str:
        return self.text.split("\n", 1)[1] if "\n" in self.text else ""


@dataclass(frozen=True)
class SourceState:
    name: str
    branch: str
    commit: str
    indexed_at: str


@dataclass(frozen=True)
class SourceStats:
    name: str
    collection: str
    files: int
    chunks: int
    branch: str
    commit: str
    indexed_at: str


@dataclass(frozen=True)
class FileMeta:
    collection: str
    source: str
    branch: str
    commit: str
    author: str | None
    model: str


class StoreError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fts_query(query: str) -> str:
    tokens = [t for t in TOKEN.findall(query) if len(t) >= 2]
    return " OR ".join(f'"{t}"' for t in tokens)


class Store:
    def __init__(self, path: Path, dim: int | None = None, threads: bool = False):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.threads = threads
        self.local = threading.local()
        self.owner = threading.get_ident()
        self.main = self._connect()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY, collection TEXT NOT NULL, source TEXT NOT NULL,
                branch TEXT NOT NULL, path TEXT NOT NULL, start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL, symbol TEXT, lang TEXT NOT NULL, text TEXT NOT NULL,
                sha256 TEXT NOT NULL, commit_sha TEXT NOT NULL, author TEXT, tags TEXT NOT NULL,
                indexed_at TEXT NOT NULL, model TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS chunks_source_path ON chunks(source, path);
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                text, symbol, path, content='chunks', content_rowid='id',
                tokenize="unicode61 tokenchars '_'");
            CREATE TABLE IF NOT EXISTS sources (
                name TEXT PRIMARY KEY, branch TEXT NOT NULL, commit_sha TEXT NOT NULL,
                indexed_at TEXT NOT NULL);
        """)
        row = self.db.execute("SELECT value FROM meta WHERE key = 'dim'").fetchone()
        stored = int(row[0]) if row else None
        if stored is not None and dim is not None and stored != dim:
            self.db.close()
            raise StoreError(f"{path} was built with embedding dimension {stored}, the model gives {dim}: "
                             f"delete it and run belay index")
        self.dim = stored or dim
        if self.dim is None:
            return
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO meta VALUES ('dim', ?)", (str(self.dim),))
            self.db.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0("
                            f"embedding float[{self.dim}] distance_metric=cosine, collection text, source text)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, check_same_thread=not self.threads)
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
        return db

    @property
    def db(self) -> sqlite3.Connection:
        if not self.threads or threading.get_ident() == self.owner:
            return self.main
        conn = getattr(self.local, "conn", None)
        if conn is None:
            conn = self.local.conn = self._connect()
        return conn

    def get_source(self, name: str) -> SourceState | None:
        row = self.db.execute("SELECT name, branch, commit_sha, indexed_at FROM sources WHERE name = ?",
                              (name,)).fetchone()
        return SourceState(*row) if row else None

    def set_source(self, name: str, branch: str, commit: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO sources VALUES (?, ?, ?, ?)", (name, branch, commit, _now()))

    def source_names(self) -> set[str]:
        rows = self.db.execute("SELECT name FROM sources UNION SELECT DISTINCT source FROM chunks")
        return {r[0] for r in rows}

    def source_paths(self, name: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT DISTINCT path FROM chunks WHERE source = ?", (name,))}

    def source_models(self, name: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT DISTINCT model FROM chunks WHERE source = ?", (name,))}

    def known_hashes(self, source: str, path: str) -> set[str]:
        rows = self.db.execute("SELECT sha256 FROM chunks WHERE source = ? AND path = ?", (source, path))
        return {r[0] for r in rows}

    def _fts_delete(self, ids: list[int]) -> None:
        for i in ids:
            self.db.execute("INSERT INTO chunks_fts(chunks_fts, rowid, text, symbol, path) "
                            "SELECT 'delete', id, text, symbol, path FROM chunks WHERE id = ?", (i,))

    def _fts_insert(self, ids: list[int]) -> None:
        for i in ids:
            self.db.execute("INSERT INTO chunks_fts(rowid, text, symbol, path) "
                            "SELECT id, text, symbol, path FROM chunks WHERE id = ?", (i,))

    def _delete_ids(self, ids: list[int]) -> None:
        self._fts_delete(ids)
        for i in ids:
            self.db.execute("DELETE FROM chunks_vec WHERE rowid = ?", (i,))
            self.db.execute("DELETE FROM chunks WHERE id = ?", (i,))

    def apply_file(self, path: str, meta: FileMeta, chunks: list[Chunk],
                   vectors: dict[str, list[float]]) -> tuple[int, int]:
        wanted: dict[str, Chunk] = {}
        for c in chunks:
            wanted.setdefault(c.sha256, c)
        existing = {sha: i for i, sha in self.db.execute(
            "SELECT id, sha256 FROM chunks WHERE source = ? AND path = ?", (meta.source, path))}
        now = _now()
        added = 0
        with self.db:
            stale = [i for sha, i in existing.items() if sha not in wanted]
            self._delete_ids(stale)
            for sha, c in wanted.items():
                if sha in existing:
                    i = existing[sha]
                    self._fts_delete([i])
                    self.db.execute(
                        "UPDATE chunks SET start_line = ?, end_line = ?, symbol = ?, commit_sha = ?, branch = ? "
                        "WHERE id = ?", (c.start_line, c.end_line, c.symbol, meta.commit, meta.branch, i))
                    self._fts_insert([i])
                    continue
                cur = self.db.execute(
                    "INSERT INTO chunks (collection, source, branch, path, start_line, end_line, symbol, lang, "
                    "text, sha256, commit_sha, author, tags, indexed_at, model) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (meta.collection, meta.source, meta.branch, path, c.start_line, c.end_line, c.symbol,
                     c.lang, c.text, sha, meta.commit, meta.author, json.dumps(c.tags), now, meta.model))
                i = cur.lastrowid
                self._fts_insert([i])
                self.db.execute("INSERT INTO chunks_vec(rowid, embedding, collection, source) VALUES (?, ?, ?, ?)",
                                (i, sqlite_vec.serialize_float32(vectors[sha]), meta.collection, meta.source))
                added += 1
        return added, len(stale)

    def delete_file(self, source: str, path: str) -> int:
        ids = [r[0] for r in self.db.execute("SELECT id FROM chunks WHERE source = ? AND path = ?", (source, path))]
        with self.db:
            self._delete_ids(ids)
        return len(ids)

    def delete_source(self, name: str) -> None:
        ids = [r[0] for r in self.db.execute("SELECT id FROM chunks WHERE source = ?", (name,))]
        with self.db:
            self._delete_ids(ids)
            self.db.execute("DELETE FROM sources WHERE name = ?", (name,))

    def fts_search(self, query: str, limit: int, collection: str | None = None,
                   source: str | None = None) -> list[int]:
        match = fts_query(query)
        if not match:
            return []
        sql = ("SELECT chunks.id FROM chunks_fts JOIN chunks ON chunks.id = chunks_fts.rowid "
               "WHERE chunks_fts MATCH ?")
        args: list = [match]
        if collection:
            sql += " AND chunks.collection = ?"
            args.append(collection)
        if source:
            sql += " AND chunks.source = ?"
            args.append(source)
        sql += " ORDER BY bm25(chunks_fts) LIMIT ?"
        args.append(limit)
        return [r[0] for r in self.db.execute(sql, args)]

    def vec_search(self, vector: list[float], limit: int, collection: str | None = None,
                   source: str | None = None) -> list[int]:
        sql = "SELECT rowid FROM chunks_vec WHERE embedding MATCH ? AND k = ?"
        args: list = [sqlite_vec.serialize_float32(vector), limit]
        if collection:
            sql += " AND collection = ?"
            args.append(collection)
        if source:
            sql += " AND source = ?"
            args.append(source)
        sql += " ORDER BY distance"
        return [r[0] for r in self.db.execute(sql, args)]

    def get_chunks(self, ids: list[int]) -> list[ChunkRow]:
        if not ids:
            return []
        rows = self.db.execute(f"SELECT {COLUMNS} FROM chunks WHERE id IN ({','.join('?' * len(ids))})", ids)
        by_id = {}
        for r in rows:
            r = list(r)
            r[13] = json.loads(r[13])
            by_id[r[0]] = ChunkRow(*r)
        return [by_id[i] for i in ids if i in by_id]

    def stats(self) -> list[SourceStats]:
        rows = self.db.execute("""
            SELECT s.name, COALESCE(MIN(c.collection), ''), COUNT(DISTINCT c.path), COUNT(c.id),
                   s.branch, s.commit_sha, s.indexed_at
            FROM sources s LEFT JOIN chunks c ON c.source = s.name
            GROUP BY s.name ORDER BY s.name""")
        return [SourceStats(*r) for r in rows]

    def close(self) -> None:
        self.db.close()
