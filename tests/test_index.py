from belay.config import Config, SourceConfig
from belay.index import Indexer
from belay.store import Store
from conftest import FakeEmbedder

SRC: SourceConfig


def source(repo, branch: str = "main", collection: str = "code") -> SourceConfig:
    return SourceConfig(name=repo.path.name, collection=collection, branch=branch, path=repo.path, url=None)


def indexer(tmp_path, *sources: SourceConfig, embedder=None) -> Indexer:
    global SRC
    SRC = sources[0]
    cfg = Config(data_dir=tmp_path / "data", sources=list(sources))
    emb = embedder or FakeEmbedder()
    return Indexer(Store(cfg.db_path, dim=emb.dim), emb, cfg)


def paths(ix: Indexer) -> set[str]:
    return {r[0] for r in ix.store.db.execute("SELECT path FROM chunks")}


def test_first_index_then_incremental(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "def f():\n    return 1\n"); r.write("b.py", "def g(): pass\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    assert ix.index_source(SRC).files == 2
    r.write("a.py", "def f():\n    return 2\n"); r.commit("2")
    res = ix.index_source(SRC)
    assert res.files == 1 and res.added == 1 and res.removed == 1


def test_unchanged_commit_is_noop(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    emb = FakeEmbedder()
    ix = indexer(tmp_path, source(r), embedder=emb)
    ix.index_source(SRC)
    calls = emb.calls
    assert ix.index_source(SRC).files == 0 and emb.calls == calls


def test_unchanged_chunks_not_reembedded(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "def f():\n    return 1\n\n\ndef g():\n    return 2\n"); r.commit("1")
    emb = FakeEmbedder()
    ix = indexer(tmp_path, source(r), embedder=emb)
    ix.index_source(SRC)
    r.write("a.py", "def f():\n    return 1\n\n\ndef g():\n    return 3\n"); r.commit("2")
    assert ix.index_source(SRC).added == 1


def test_deleted_file_rows_removed(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.write("b.py", "y = 2\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    r.rm("b.py"); r.commit("2")
    ix.index_source(SRC)
    assert paths(ix) == {"a.py"}


def test_branch_change_reindexes_from_scratch(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    r.branch("dev"); r.write("dev.py", "y = 2\n"); r.rm("a.py"); r.commit("2")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    res = ix.index_source(source(r, branch="dev"))
    assert res.error is None and paths(ix) == {"dev.py"}


def test_full_reindex_rebuilds(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    assert ix.index_source(SRC, full=True).files == 1


def test_secret_chunk_dropped(make_repo, tmp_path, capsys):
    r = make_repo(); r.write("cfg.py", "def ok(): pass\n\nAPI_KEY = 'abcd1234efgh'\n"); r.commit("1")
    res = indexer(tmp_path, source(r)).index_source(SRC)
    err = capsys.readouterr().err
    assert res.secrets_skipped == 1 and "abcd1234efgh" not in err
    assert "secret skipped: repo:cfg.py:3" in err


def test_denied_files_skipped(make_repo, tmp_path):
    r = make_repo(); r.write(".env", "A=1\n"); r.write("wp-config.php", "<?php\n$a = 1;\n"); r.write("ok.php", "<?php\n$b = 2;\n")
    r.commit("1")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    assert paths(ix) == {"ok.php"}


def test_file_becoming_unindexable_is_removed(make_repo, tmp_path):
    r = make_repo(); r.write("a.js", "var a = 1;\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    r.write("a.js", "var a=1;" * 200 + "\n"); r.commit("2")
    ix.index_source(SRC)
    assert paths(ix) == set()


def test_notes_author_and_md_only(make_repo, tmp_path):
    r = make_repo("vault"); r.write("Claude/x.md", "# X\nby claude\n"); r.write("Areas/y.md", "# Y\nby me\n")
    r.write_bytes("img.png", b"\x89PNG\x00"); r.commit("1")
    ix = indexer(tmp_path, source(r, collection="notes"))
    ix.index_source(SRC)
    rows = dict(ix.store.db.execute("SELECT path, author FROM chunks"))
    assert rows == {"Claude/x.md": "claude", "Areas/y.md": "owner"}


def test_code_author_is_null_and_model_stored(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    assert ix.store.db.execute("SELECT author, model, commit_sha FROM chunks").fetchone()[:2] == (None, "fake")


def test_latin1_file_indexed(make_repo, tmp_path):
    r = make_repo(); r.write_bytes("old.php", "<?php // café\nfunction f() {}\n".encode("latin-1")); r.commit("1")
    ix = indexer(tmp_path, source(r))
    assert ix.index_source(SRC).error is None and paths(ix) == {"old.php"}


def test_missing_branch_errors_but_others_index(make_repo, tmp_path):
    good, bad = make_repo("good"), make_repo("bad")
    for x in (good, bad):
        x.write("a.py", "x = 1\n"); x.commit("1")
    results = indexer(tmp_path, source(good), source(bad, branch="feature/gone")).index_all()
    assert results[0].error is None and results[0].files == 1
    assert "feature/gone" in results[1].error and "bad" in results[1].error


def test_missing_path_errors(tmp_path):
    src = SourceConfig(name="gone", collection="code", branch="main", path=tmp_path / "nope", url=None)
    res = indexer(tmp_path, src).index_source(src)
    assert res.error and "gone" in res.error


def test_index_all_filters_names(make_repo, tmp_path):
    a, b = make_repo("a"), make_repo("b")
    for x in (a, b):
        x.write("a.py", "x = 1\n"); x.commit("1")
    results = indexer(tmp_path, source(a), source(b)).index_all(["b"])
    assert [r.source for r in results] == ["b"]


def test_one_bad_file_does_not_abort_other_sources(make_repo, tmp_path, monkeypatch):
    import belay.index
    real = belay.index.chunk_file

    def boom(path, content):
        if path == "bad.py":
            raise RuntimeError("parser exploded")
        return real(path, content)

    monkeypatch.setattr(belay.index, "chunk_file", boom)
    a, b = make_repo("a"), make_repo("b")
    a.write("bad.py", "x = 1\n"); a.commit("1")
    b.write("ok.py", "y = 2\n"); b.commit("1")
    results = indexer(tmp_path, source(a), source(b)).index_all()
    assert "bad.py" in results[0].error and "parser exploded" in results[0].error
    assert results[1].error is None and results[1].files == 1


def test_cheap_checks_happen_before_reading(make_repo, tmp_path, monkeypatch):
    from belay.gitsrc import BlobReader
    read = []
    real = BlobReader.read
    monkeypatch.setattr(BlobReader, "read", lambda self, ref, path: read.append(path) or real(self, ref, path))
    r = make_repo("vault")
    r.write_bytes("img.png", b"\x89PNG" * 10); r.write("big.md", "x\n" * 300_000); r.write(".env.md", "a\n")
    r.write("ok.md", "# A\nb\n"); r.commit("1")
    ix = indexer(tmp_path, source(r, collection="notes"))
    ix.index_source(SRC)
    assert read == ["ok.md"] and paths(ix) == {"ok.md"}


def test_missing_old_commit_recovers(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "def f():\n    return 1\n\n\ndef g():\n    return 2\n"); r.write("b.py", "y = 2\n")
    r.commit("1")
    emb = FakeEmbedder()
    ix = indexer(tmp_path, source(r), embedder=emb)
    ix.index_source(SRC)
    ix.store.set_source(SRC.name, "main", "0" * 40)
    r.rm("b.py"); r.write("a.py", "def f():\n    return 1\n\n\ndef g():\n    return 3\n"); r.commit("2")
    res = ix.index_source(SRC)
    assert res.error is None and paths(ix) == {"a.py"} and res.added == 1


def test_model_change_requires_reindex(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    r.write("a.py", "x = 2\n"); r.commit("2")
    other = FakeEmbedder(); other.name = "other"
    ix2 = Indexer(ix.store, other, ix.cfg)
    res = ix2.index_source(SRC)
    assert res.error and "reindex" in res.error
    assert ix2.index_source(SRC, full=True).error is None


def test_index_all_prunes_removed_sources(make_repo, tmp_path):
    a, b = make_repo("a"), make_repo("b")
    for x in (a, b):
        x.write("a.py", "x = 1\n"); x.commit("1")
    ix = indexer(tmp_path, source(a), source(b))
    ix.index_all()
    Indexer(ix.store, ix.embedder, Config(data_dir=tmp_path / "data", sources=[source(a)])).index_all()
    assert [s.name for s in ix.store.stats()] == ["a"]
    assert {r[0] for r in ix.store.db.execute("SELECT DISTINCT source FROM chunks")} == {"a"}


def test_newly_denied_files_are_removed_on_next_index(make_repo, tmp_path):
    r = make_repo(); r.write("LICENSE", "MIT license text\n"); r.write("a.py", "x = 1\n"); r.commit("1")
    ix = indexer(tmp_path, source(r))
    ix.index_source(SRC)
    ix.cfg = Config(data_dir=ix.cfg.data_dir, deny=["LICENSE*"], sources=ix.cfg.sources)
    res = ix.index_source(SRC)
    assert paths(ix) == {"a.py"} and res.removed == 1
