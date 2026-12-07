import subprocess
import threading

import pytest

from belay.cli import format_sources
from belay.config import Config, ServerConfig, SourceConfig
from belay.gitsync import GitAuth
from belay.filters import MAX_LINE
from belay.index import IndexResult, Indexer
from belay.store import Store
from belay.tools import Tools
from conftest import FakeEmbedder


def build(tmp_path, *sources: SourceConfig, server=None):
    cfg = Config(data_dir=tmp_path / "data", sources=list(sources), server=server)
    emb = FakeEmbedder()
    store = Store(cfg.db_path, dim=emb.dim)
    indexer = Indexer(store, emb, cfg)
    indexer.index_all()
    tools = Tools(cfg, store, emb, indexer, threading.Lock(), GitAuth(None, tmp_path / "auth"))
    return tools, store


def code_source(repo) -> SourceConfig:
    return SourceConfig(name=repo.path.name, collection="code", branch="main", path=repo.path, url=None)


def code_repo(make_repo, files: dict[str, str]):
    r = make_repo("api")
    for path, text in files.items():
        r.write(path, text)
    r.commit("1")
    return r


NUMBERED = "".join(f"line {i}\n" for i in range(1, 301))


def test_search_returns_formatted_hits(make_repo, tmp_path):
    r = code_repo(make_repo, {"src/retry.ts": "export function retryWebhook(url: string) {\n  return fetch(url);\n}\n"})
    tools, _ = build(tmp_path, code_source(r))
    out = tools.search("retryWebhook")
    assert "[1] code" in out and "retryWebhook()" in out and "src/retry.ts:1-3" in out


def test_search_clamps_k(make_repo, tmp_path):
    r = code_repo(make_repo, {f"f{i}.py": f"def retry_{i}():\n    return {i}\n" for i in range(15)})
    tools, _ = build(tmp_path, code_source(r))
    assert tools.search("retry", k=50).count("\n[") + 1 <= 10
    assert tools.search("retry", k=0).startswith("[1]")
    assert "[2]" not in tools.search("retry", k=-3)


def test_search_error_is_one_line(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.py": "x = 1\n"})
    tools, store = build(tmp_path, code_source(r))
    store.close()
    out = tools.search("x")
    assert out.startswith("Error:") and "\n" not in out


def test_read_lines_range_and_header(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.txt": NUMBERED})
    tools, store = build(tmp_path, code_source(r))
    commit = store.get_source("api").commit
    assert tools.read_lines("api", "a.txt", 3, 5) == f"api · a.txt:3-5 · main@{commit[:7]}\nline 3\nline 4\nline 5"


def test_read_lines_clamps_to_file(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.txt": "one\ntwo\r\nthree\n"})
    tools, _ = build(tmp_path, code_source(r))
    out = tools.read_lines("api", "a.txt", 0, 99).splitlines()
    assert out[0].split(" · ")[1] == "a.txt:1-3"
    assert out[1:] == ["one", "two", "three"]


def test_read_lines_caps_at_200(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.txt": NUMBERED})
    tools, _ = build(tmp_path, code_source(r))
    out = tools.read_lines("api", "a.txt", 10, 300).splitlines()
    assert out[0].split(" · ")[1] == "a.txt:10-209"
    assert len(out) == 201 and out[-1] == "line 209"


def test_read_lines_refuses_denied_path(make_repo, tmp_path):
    r = code_repo(make_repo, {".env": "A=1\n", "a.txt": "x\n"})
    tools, _ = build(tmp_path, code_source(r))
    assert tools.read_lines("api", ".env", 1, 5).startswith("Error:")


def test_read_lines_refuses_configured_deny(make_repo, tmp_path):
    r = code_repo(make_repo, {"notes.txt": "x\n"})
    tools, _ = build(tmp_path, code_source(r))
    tools.cfg = Config(data_dir=tools.cfg.data_dir, sources=tools.cfg.sources, deny=["notes.txt"])
    assert tools.read_lines("api", "notes.txt", 1, 5).startswith("Error:")


def test_read_lines_redacts_secret_lines(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.py": 'x = 1\nAPI_KEY = "abcdefgh12345678"\ny = 2\n'})
    tools, _ = build(tmp_path, code_source(r))
    out = tools.read_lines("api", "a.py", 1, 3)
    assert "abcdefgh12345678" not in out
    assert out.splitlines()[1:] == ["x = 1", "[redacted: possible secret]", "y = 2"]


def test_read_lines_errors(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.txt": "one\ntwo\n", "b.bin": "ab\x00cd"})
    r.write_bytes("c.txt", b"\xff\xfe\xfa")
    r.commit("2")
    tools, _ = build(tmp_path, code_source(r))
    assert tools.read_lines("nope", "a.txt", 1, 2).startswith("Error:")
    assert tools.read_lines("api", "missing.txt", 1, 2).startswith("Error:")
    assert tools.read_lines("api", "b.bin", 1, 2).startswith("Error:")
    assert tools.read_lines("api", "c.txt", 1, 2).startswith("Error:")
    assert tools.read_lines("api", "a.txt", 5, 9).startswith("Error:")
    assert tools.read_lines("api", "a.txt", 2, 1).startswith("Error:")


def test_read_lines_unindexed_source(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.txt": "x\n"})
    tools, store = build(tmp_path, code_source(r))
    store.delete_source("api")
    out = tools.read_lines("api", "a.txt", 1, 1)
    assert out.startswith("Error:") and "not indexed" in out


def notes_setup(make_repo, make_remote, tmp_path):
    r = make_repo("vault")
    r.write("README.md", "hello\n")
    r.commit("1")
    remote = make_remote(r)
    clone = tmp_path / "data" / "repos" / "vault.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(remote), str(clone)], check=True, capture_output=True)
    return SourceConfig(name="vault", collection="notes", branch="main", path=clone, url=str(remote)), remote


def test_save_note_is_searchable_immediately(make_repo, make_remote, tmp_path):
    src, remote = notes_setup(make_repo, make_remote, tmp_path)
    tools, store = build(tmp_path, src)
    out = tools.save_note("Webhook retries", "Use exponential backoff for webhook retries.", ["ops"], ["Other"])
    assert out.startswith("Saved Claude/") and out.endswith("-webhook-retries.md")
    path = out.removeprefix("Saved ")
    shown = subprocess.run(["git", "-C", str(remote), "show", f"main:{path}"], check=True, capture_output=True,
                           text=True).stdout
    assert "exponential backoff" in shown
    log = subprocess.run(["git", "-C", str(remote), "log", "-1", "--format=%an <%ae>"], check=True,
                         capture_output=True, text=True).stdout.strip()
    assert log == ServerConfig(base_url="").git_author
    assert path in tools.search("exponential backoff", collection="notes")
    row = store.db.execute("SELECT DISTINCT author FROM chunks WHERE path = ?", (path,)).fetchall()
    assert row == [("claude",)]


def test_save_note_error_hides_body(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.txt": "x\n"})
    tools, _ = build(tmp_path, code_source(r))
    out = tools.save_note("T", "secret body text")
    assert out.startswith("Error:") and "\n" not in out and "secret body text" not in out


def test_sources_lists_counts(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.py": "x = 1\n", "b.py": "y = 2\n"})
    tools, store = build(tmp_path, code_source(r))
    out = tools.sources()
    assert out == format_sources(store.stats())
    assert out.splitlines()[1].split()[:4] == ["api", "code", "2", "2"]


def test_sources_empty(tmp_path):
    tools, _ = build(tmp_path)
    assert tools.sources() == "No sources indexed yet."


def test_threaded_store_usable_from_other_thread(tmp_path):
    store = Store(tmp_path / "t.db", dim=8, threads=True)
    result = []
    t = threading.Thread(target=lambda: result.append(store.stats()))
    t.start()
    t.join()
    assert result == [[]]
    plain = Store(tmp_path / "p.db", dim=8)
    errors = []

    def use():
        try:
            plain.stats()
        except Exception as e:
            errors.append(e)

    t = threading.Thread(target=use)
    t.start()
    t.join()
    assert errors


@pytest.mark.parametrize("path", ["x.pem\n", "x.pem\r", "x.pem\x00", "/x.txt", "../x.txt", "a/../x.txt", "./x.txt",
                                  "a//x.txt", "a/./x.txt", ""])
def test_read_lines_rejects_unsafe_paths(make_repo, tmp_path, path):
    r = code_repo(make_repo, {"x.pem": "KEY\n", "x.txt": "ok\n"})
    tools, _ = build(tmp_path, code_source(r))
    out = tools.read_lines("api", path, 1, 5)
    assert out.startswith("Error:") and "KEY" not in out


def test_read_lines_cuts_long_line(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.md": "a" * 5000 + "\nshort\n"})
    tools, _ = build(tmp_path, code_source(r))
    out = tools.read_lines("api", "a.md", 1, 2).splitlines()
    assert out[1] == "a" * MAX_LINE + "…" and out[2] == "short"


def test_read_lines_truncates_total_body(make_repo, tmp_path):
    r = code_repo(make_repo, {"a.md": "".join(f"{i:03d}" + "x" * 497 + "\n" for i in range(300))})
    tools, _ = build(tmp_path, code_source(r))
    lines = tools.read_lines("api", "a.md", 1, 200).splitlines()
    assert lines[0].split(" · ")[1] == "a.md:1-47"
    assert len(lines) == 49 and lines[-1] == "[truncated: continue with start=48]"
    assert len("\n".join(lines[1:-1])) <= 24000
    assert lines[-2].startswith("046")


def test_save_note_reports_index_failure(make_repo, make_remote, tmp_path, monkeypatch):
    src, _ = notes_setup(make_repo, make_remote, tmp_path)
    tools, _ = build(tmp_path, src)
    monkeypatch.setattr(tools.indexer, "index_source", lambda s, full=False: IndexResult(s.name, error="boom"))
    out = tools.save_note("Late note", "body")
    assert out.startswith("Saved Claude/") and out.endswith(" (not yet searchable: boom)")


def test_concurrent_reads_while_indexing(make_repo, tmp_path):
    r = code_repo(make_repo, {"src/retry.py": "def retry_webhook():\n    return 1\n" * 3})
    src = code_source(r)
    cfg = Config(data_dir=tmp_path / "data", sources=[src])
    emb = FakeEmbedder()
    writer = Store(cfg.db_path, dim=emb.dim, threads=True)
    indexer = Indexer(writer, emb, cfg)
    indexer.index_all()
    reader = Store(cfg.db_path, threads=True)
    lock = threading.Lock()
    tools = Tools(cfg, reader, emb, indexer, lock, GitAuth(None, tmp_path / "auth"))
    outputs, errors = [], []
    start = threading.Barrier(9)

    def read():
        start.wait()
        try:
            for _ in range(20):
                outputs.append(tools.search("retry_webhook"))
                outputs.append(tools.read_lines(src.name, "src/retry.py", 1, 2))
        except Exception as e:
            errors.append(e)

    def write():
        start.wait()
        try:
            for i in range(5):
                r.write(f"src/new{i}.py", f"def added_{i}():\n    return {i}\n")
                r.commit(f"c{i}")
                with lock:
                    indexer.index_source(src)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=read) for _ in range(8)] + [threading.Thread(target=write)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(outputs) == 8 * 40
    assert not [o for o in outputs if o.startswith("Error:")]
