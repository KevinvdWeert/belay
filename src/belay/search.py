from fnmatch import fnmatch

from belay.embed import Embedder
from belay.store import ChunkRow, Store

CANDIDATES = 50
RRF_K = 60
NO_CALL_SUFFIX = {"css", "scss", "markdown"}


def rrf(rankings: list[list[int]], k: int = RRF_K) -> list[int]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda i: -scores[i])


def search(store: Store, embedder: Embedder, query: str, k: int = 5, collection: str | None = None,
           source: str | None = None, path: str | None = None, lang: str | None = None) -> list[ChunkRow]:
    keyword = store.fts_search(query, CANDIDATES, collection, source)
    vector = store.vec_search(embedder.embed_query(query), CANDIDATES, collection, source)
    hits = []
    for row in store.get_chunks(rrf([keyword, vector])):
        if path and not fnmatch(row.path, path):
            continue
        if lang and row.lang != lang:
            continue
        hits.append(row)
        if len(hits) == k:
            break
    return hits


def _header(n: int, hit: ChunkRow) -> str:
    parts = [f"[{n}] {hit.collection}", hit.source, f"{hit.path}:{hit.start_line}-{hit.end_line}"]
    if hit.symbol:
        call = hit.collection == "code" and hit.lang not in NO_CALL_SUFFIX
        parts.append(hit.symbol + ("()" if call else ""))
    if hit.collection == "code":
        parts.append(f"{hit.branch}@{hit.commit[:7]}")
    return " · ".join(parts)


def format_hits(hits: list[ChunkRow], cap_tokens: int = 1500) -> str:
    if not hits:
        return "No results."
    budget = cap_tokens * 4
    blocks: list[str] = []
    used = 0
    for n, hit in enumerate(hits, 1):
        sep = 2 if blocks else 0
        header = _header(n, hit)
        block = header + "\n" + hit.body
        if used + sep + len(block) <= budget:
            blocks.append(block)
            used += sep + len(block)
            continue
        lines = hit.body.split("\n")
        for keep in range(len(lines) - 1, -1, -1):
            marker = f"… trimmed at line {hit.start_line + keep}, use read_lines"
            block = "\n".join([header, *lines[:keep], marker])
            if used + sep + len(block) <= budget:
                blocks.append(block)
                break
        break
    return "\n\n".join(blocks)
