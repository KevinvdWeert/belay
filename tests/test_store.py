import pytest

from belay.chunking.model import Chunk
from belay.store import FileMeta, Store

META = FileMeta(collection="code", source="api", branch="main", commit="c1", author=None, model="m")
NOTES = FileMeta(collection="notes", source="vault", branch="main", commit="c1", author="owner", model="m")
V1, V2, V3 = [1.0, 0, 0, 0], [0, 1.0, 0, 0], [0.9, 0.1, 0, 0]


def chunk(word: str, start: int, end: int, symbol: str | None = None, path: str = "x.py") -> Chunk:
    return Chunk(path, start, end, symbol, "python", f"{path}\n{word} body", ["t"])


def seeded_store(tmp_path) -> Store:
    s = Store(tmp_path / "t.db", dim=4)
    a = chunk("handle_refund", 1, 5, "handle_refund")
    b = chunk("retry webhook", 6, 9, "retry")
    s.apply_file("x.py", META, [a, b], {a.sha256: V1, b.sha256: V2})
    return s


def test_apply_file_insert_keep_and_delete(tmp_path):
    s = Store(tmp_path / "t.db", dim=4)
    a, b = chunk("a1", 1, 3), chunk("b1", 4, 6)
    assert s.apply_file("x.py", META, [a, b], {a.sha256: V1, b.sha256: V2}) == (2, 0)
    a_moved = chunk("a1", 10, 12)
    assert s.apply_file("x.py", META, [a_moved], {}) == (0, 1)
    [row] = s.get_chunks(s.fts_search("a1", 10))
    assert (row.start_line, row.end_line) == (10, 12)
    assert s.fts_search("b1", 10) == [] and len(s.vec_search(V2, 10)) == 1


def test_row_fields_roundtrip(tmp_path):
    s = Store(tmp_path / "t.db", dim=4)
    c = chunk("hello", 1, 2, "f")
    s.apply_file("x.py", NOTES, [c], {c.sha256: V1})
    [row] = s.get_chunks(s.fts_search("hello", 5))
    assert (row.collection, row.source, row.author, row.tags, row.model, row.symbol) == \
        ("notes", "vault", "owner", ["t"], "m", "f")
    assert row.body == "hello body" and row.sha256 == c.sha256 and row.indexed_at


def test_known_hashes(tmp_path):
    s = Store(tmp_path / "t.db", dim=4)
    a, b = chunk("a1", 1, 3), chunk("b1", 4, 6)
    s.apply_file("x.py", META, [a, b], {a.sha256: V1, b.sha256: V2})
    assert s.known_hashes("api", "x.py") == {a.sha256, b.sha256}
    assert s.known_hashes("api", "other.py") == set()


def test_duplicate_chunk_text_in_one_file_is_stored_once(tmp_path):
    s = Store(tmp_path / "t.db", dim=4)
    a, again = chunk("same", 1, 2), chunk("same", 5, 6)
    assert s.apply_file("x.py", META, [a, again], {a.sha256: V1}) == (1, 0)


def test_delete_file_removes_fts_and_vec_rows(tmp_path):
    s = seeded_store(tmp_path)
    assert s.delete_file("api", "x.py") == 2
    assert s.fts_search("handle_refund", 10) == [] and s.vec_search(V1, 10) == []


def test_delete_source(tmp_path):
    s = seeded_store(tmp_path)
    s.set_source("api", "main", "c1")
    s.delete_source("api")
    assert s.get_source("api") is None and s.vec_search(V1, 10) == []


@pytest.mark.parametrize("q", ["what's foo()?", '"quoted', "a-b", "*", "AND", "NEAR(x y)", "", "?!"])
def test_fts_query_never_raises(tmp_path, q):
    s = seeded_store(tmp_path)
    s.fts_search(q, 10)


def test_fts_matches_identifier_with_underscore(tmp_path):
    s = seeded_store(tmp_path)
    assert s.get_chunks(s.fts_search("handle_refund", 5))[0].symbol == "handle_refund"


def test_fts_filters_by_collection(tmp_path):
    s = seeded_store(tmp_path)
    c = chunk("retry note", 1, 2, path="n.md")
    s.apply_file("n.md", NOTES, [c], {c.sha256: V3})
    rows = s.get_chunks(s.fts_search("retry", 10, collection="notes"))
    assert [r.path for r in rows] == ["n.md"]


def test_vec_search_orders_by_cosine_and_filters_collection(tmp_path):
    s = seeded_store(tmp_path)
    c = chunk("note", 1, 2, path="n.md")
    s.apply_file("n.md", NOTES, [c], {c.sha256: V3})
    rows = s.get_chunks(s.vec_search(V1, 10))
    assert [r.symbol for r in rows][:2] == ["handle_refund", None]
    assert [r.path for r in s.get_chunks(s.vec_search(V1, 10, collection="notes"))] == ["n.md"]
    assert len(s.vec_search(V1, 10, source="api")) == 2


def test_get_chunks_keeps_order(tmp_path):
    s = seeded_store(tmp_path)
    ids = s.vec_search(V2, 10)
    assert [r.id for r in s.get_chunks(list(reversed(ids)))] == list(reversed(ids))


def test_source_state_roundtrip_and_stats(tmp_path):
    s = seeded_store(tmp_path)
    c = chunk("other", 1, 2, path="y.py")
    s.apply_file("y.py", META, [c], {c.sha256: V3})
    s.set_source("api", "main", "c1")
    st = s.get_source("api")
    assert (st.name, st.branch, st.commit) == ("api", "main", "c1") and st.indexed_at
    [stats] = s.stats()
    assert (stats.name, stats.collection, stats.files, stats.chunks, stats.commit) == ("api", "code", 2, 3, "c1")


def test_reopen_existing_db(tmp_path):
    seeded_store(tmp_path).close()
    s = Store(tmp_path / "t.db", dim=4)
    assert len(s.fts_search("handle_refund", 5)) == 1 and len(s.vec_search(V1, 5)) == 2


def test_reopen_with_other_dim_raises(tmp_path):
    from belay.store import StoreError
    Store(tmp_path / "t.db", dim=4).close()
    with pytest.raises(StoreError, match="dimension"):
        Store(tmp_path / "t.db", dim=8)


def test_open_read_only_without_dim(tmp_path):
    seeded_store(tmp_path).close()
    s = Store(tmp_path / "t.db")
    assert s.dim == 4 and len(s.fts_search("handle_refund", 5)) == 1


def test_source_paths_and_models(tmp_path):
    s = seeded_store(tmp_path)
    assert s.source_paths("api") == {"x.py"} and s.source_models("api") == {"m"}
