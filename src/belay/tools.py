import threading

from belay import notes
from belay.chunking.model import split_lines
from belay.cli import format_sources
from belay.config import Config, ServerConfig, notes_source_of
from belay.embed import Embedder
from belay.filters import find_secret, is_denied
from belay.gitsrc import BlobReader
from belay.gitsync import GitAuth
from belay.index import Indexer
from belay.search import format_hits, search
from belay.store import Store

MAX_LINES = 200
MAX_K = 10
REDACTED = "[redacted: possible secret]"


def _error(e: Exception) -> str:
    return "Error: " + " ".join(str(e).split())


class Tools:
    def __init__(self, cfg: Config, reader: Store, embedder: Embedder, indexer: Indexer,
                 write_lock: threading.Lock, auth: GitAuth):
        self.cfg = cfg
        self.reader = reader
        self.embedder = embedder
        self.indexer = indexer
        self.write_lock = write_lock
        self.auth = auth

    def search(self, query: str, collection: str | None = None, source: str | None = None,
               path: str | None = None, k: int = 5) -> str:
        try:
            hits = search(self.reader, self.embedder, query, k=max(1, min(k, MAX_K)), collection=collection,
                          source=source, path=path)
            return format_hits(hits, self.cfg.response_cap_tokens)
        except Exception as e:
            return _error(e)

    def read_lines(self, source: str, path: str, start: int, end: int) -> str:
        try:
            return self._read_lines(source, path, start, end)
        except Exception as e:
            return _error(e)

    def _read_lines(self, source: str, path: str, start: int, end: int) -> str:
        src = next((s for s in self.cfg.sources if s.name == source), None)
        state = self.reader.get_source(source)
        if src is None or src.path is None or state is None:
            return f"Error: source {source!r} is unknown or not indexed"
        if is_denied(path, self.cfg.deny):
            return f"Error: {path} is not readable"
        with BlobReader(src.path) as blobs:
            data = blobs.read(state.commit, path)
        if data is None:
            return f"Error: {path} not found in {source}"
        if b"\x00" in data:
            return f"Error: {path} is a binary file"
        try:
            lines = split_lines(data.decode("utf-8"))
        except UnicodeDecodeError:
            return f"Error: {path} is a binary file"
        start = max(start, 1)
        end = min(end, len(lines), start + MAX_LINES - 1)
        if start > end:
            return f"Error: {path} has {len(lines)} lines, nothing in the requested range"
        header = f"{source} · {path}:{start}-{end} · {state.branch}@{state.commit[:7]}"
        body = [REDACTED if find_secret(line) else line for line in lines[start - 1:end]]
        return "\n".join([header, *body])

    def save_note(self, title: str, body: str, tags: list[str] | None = None,
                  links: list[str] | None = None) -> str:
        try:
            src = notes_source_of(self.cfg)
            author = (self.cfg.server or ServerConfig(base_url="")).git_author
            with self.write_lock:
                path = notes.save_note(src, self.auth, author, title, body, tags or [], links or [])
                self.indexer.index_source(src)
            return f"Saved {path}"
        except Exception as e:
            return _error(e)

    def sources(self) -> str:
        try:
            stats = self.reader.stats()
            return format_sources(stats) if stats else "No sources indexed yet."
        except Exception as e:
            return _error(e)
