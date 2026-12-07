import sys
from dataclasses import dataclass

from belay.chunking import chunk_file
from belay.config import Config, SourceConfig
from belay.embed import Embedder
from belay.filters import MAX_BYTES, find_secret, is_denied, is_indexable
from belay.gitsrc import BlobReader, GitError, changed_files, head, list_files
from belay.store import FileMeta, Store


@dataclass
class IndexResult:
    source: str
    files: int = 0
    added: int = 0
    removed: int = 0
    secrets_skipped: int = 0
    error: str | None = None


class Indexer:
    def __init__(self, store: Store, embedder: Embedder, cfg: Config):
        self.store = store
        self.embedder = embedder
        self.cfg = cfg

    def index_all(self, names: list[str] | None = None, full: bool = False) -> list[IndexResult]:
        known = {s.name for s in self.cfg.sources}
        if names is None:
            for stale in self.store.source_names() - known:
                self.store.delete_source(stale)
        results = [IndexResult(n, error=f"{n}: no such source in config") for n in names or [] if n not in known]
        return results + [self.index_source(s, full) for s in self.cfg.sources if names is None or s.name in names]

    def index_source(self, src: SourceConfig, full: bool = False) -> IndexResult:
        res = IndexResult(src.name)
        if src.path is None:
            res.error = f"{src.name}: no local path configured"
            return res
        current = None
        try:
            new = head(src.path, src.branch)
            state = self.store.get_source(src.name)
            if full or state is None or state.branch != src.branch:
                self.store.delete_source(src.name)
                todo = list_files(src.path, new)
            else:
                for path in self.store.source_paths(src.name):
                    if is_denied(path, self.cfg.deny):
                        res.removed += self.store.delete_file(src.name, path)
                if state.commit == new:
                    return res
                other = self.store.source_models(src.name) - {self.embedder.name}
                if other:
                    res.error = (f"{src.name} was indexed with {', '.join(sorted(other))}, not "
                                 f"{self.embedder.name}: run belay reindex --source {src.name}")
                    return res
                try:
                    todo = changed_files(src.path, state.commit, new)
                except GitError:
                    todo = sorted(self.store.source_paths(src.name) | set(list_files(src.path, new)))
            with BlobReader(src.path) as blobs:
                for current in todo:
                    self._index_file(src, new, current, blobs, res)
        except GitError as e:
            res.error = f"{src.name} (branch {src.branch}, path {src.path}): {e}"
            return res
        except Exception as e:
            res.error = f"{src.name}: {current or 'indexing'}: {type(e).__name__}: {e}"
            return res
        self.store.set_source(src.name, src.branch, new)
        return res

    def _index_file(self, src: SourceConfig, commit: str, path: str, blobs: BlobReader, res: IndexResult) -> None:
        if src.collection == "notes" and not path.lower().endswith(".md"):
            return
        res.files += 1
        if is_denied(path, self.cfg.deny):
            res.removed += self.store.delete_file(src.name, path)
            return
        size = blobs.size(commit, path)
        data = blobs.read(commit, path) if size is not None and size <= MAX_BYTES else None
        if data is None or not is_indexable(path, data, self.cfg.deny):
            res.removed += self.store.delete_file(src.name, path)
            return
        chunks = []
        for chunk in chunk_file(path, data.decode("utf-8", errors="replace")):
            n = find_secret(chunk.body)
            if n is None:
                chunks.append(chunk)
                continue
            res.secrets_skipped += 1
            print(f"secret skipped: {src.name}:{path}:{chunk.start_line + n - 1}", file=sys.stderr)
        known = self.store.known_hashes(src.name, path)
        new = {c.sha256: c for c in chunks if c.sha256 not in known}
        shas = list(new)
        vectors = dict(zip(shas, self.embedder.embed_documents([new[s].text for s in shas]))) if shas else {}
        if src.collection == "notes":
            author = "claude" if path.startswith("Claude/") else "owner"
        else:
            author = None
        meta = FileMeta(src.collection, src.name, src.branch, commit, author, self.embedder.name)
        added, removed = self.store.apply_file(path, meta, chunks, vectors)
        res.added += added
        res.removed += removed
