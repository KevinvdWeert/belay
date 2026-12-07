import os
import subprocess
import threading
from pathlib import Path

import pytest

from belay import gitsync
from belay.config import Config, SourceConfig
from belay.gitsrc import GitError
from belay.gitsync import GitAuth, Syncer, ensure_clone, remote_head
from belay.index import Indexer
from belay.store import Store
from conftest import FakeEmbedder

TOKEN = "ghp_SECRETVALUE0123456789"


def remote_source(name: str, remote: Path, tmp_path, branch: str = "main") -> SourceConfig:
    return SourceConfig(name=name, collection="code", branch=branch,
                        path=tmp_path / "data" / "repos" / f"{name}.git", url=str(remote))


def syncer(tmp_path, *sources: SourceConfig) -> Syncer:
    cfg = Config(data_dir=tmp_path / "data", sources=list(sources))
    emb = FakeEmbedder()
    ix = Indexer(Store(cfg.db_path, dim=emb.dim), emb, cfg)
    return Syncer(cfg, ix, threading.Lock(), GitAuth(None, tmp_path / "auth"))


def contents(sy: Syncer) -> str:
    return " ".join(r[0] for r in sy.indexer.store.db.execute("SELECT text FROM chunks"))


def test_first_poll_clones_and_indexes(make_repo, make_remote, tmp_path):
    r = make_repo(); r.write("a.py", "def alpha():\n    return 1\n"); r.commit("1")
    src = remote_source("proj", make_remote(r), tmp_path)
    sy = syncer(tmp_path, src)
    [res] = sy.poll_once()
    assert res.error is None and res.files == 1
    assert src.path.is_dir() and "alpha" in contents(sy)


def test_unchanged_remote_does_not_fetch(make_repo, make_remote, tmp_path, monkeypatch):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    sy = syncer(tmp_path, remote_source("proj", make_remote(r), tmp_path))
    sy.poll_once()
    calls = []
    monkeypatch.setattr(gitsync, "fetch_branch", lambda *a, **k: calls.append(a))
    [res] = sy.poll_once()
    assert res.error is None and res.files == 0 and calls == []


def test_new_commit_is_fetched_and_indexed(make_repo, make_remote, tmp_path):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    remote = make_remote(r)
    sy = syncer(tmp_path, remote_source("proj", remote, tmp_path))
    sy.poll_once()
    r.write("b.py", "def beta():\n    return 2\n"); r.commit("2")
    r._git("push", "-q", str(remote), "main")
    [res] = sy.poll_once()
    assert res.error is None and res.files == 1 and "beta" in contents(sy)


def test_force_push_updates_index(make_repo, make_remote, tmp_path):
    r = make_repo(); r.write("a.py", "def old_version():\n    return 1\n"); r.commit("1")
    remote = make_remote(r)
    sy = syncer(tmp_path, remote_source("proj", remote, tmp_path))
    sy.poll_once()
    assert "old_version" in contents(sy)
    r.write("a.py", "def rewritten():\n    return 2\n")
    r._git("add", "-A"); r._git("commit", "-q", "--amend", "-m", "1b")
    r._git("push", "-q", "--force", str(remote), "main")
    [res] = sy.poll_once()
    assert res.error is None
    assert "rewritten" in contents(sy) and "old_version" not in contents(sy)


def test_missing_branch_errors_others_continue(make_repo, make_remote, tmp_path):
    r = make_repo(); r.write("a.py", "def alpha():\n    return 1\n"); r.commit("1")
    remote = make_remote(r)
    bad = remote_source("bad", remote, tmp_path, branch="nope")
    good = remote_source("good", remote, tmp_path)
    sy = syncer(tmp_path, bad, good)
    results = {x.source: x for x in sy.poll_once()}
    assert results["bad"].error and "nope" in results["bad"].error
    assert results["good"].error is None and results["good"].files == 1


def test_path_only_source_is_indexed(make_repo, tmp_path):
    r = make_repo(); r.write("a.py", "def local():\n    return 1\n"); r.commit("1")
    src = SourceConfig(name="loc", collection="code", branch="main", path=r.path, url=None)
    [res] = syncer(tmp_path, src).poll_once()
    assert res.error is None and res.files == 1


def test_askpass_never_contains_token(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text(TOKEN + "\n")
    env = GitAuth(token_file, tmp_path / "auth").env()
    assert "SECRETVALUE" not in Path(env["GIT_ASKPASS"]).read_text()
    assert os.stat(env["GIT_ASKPASS"]).st_mode & 0o777 == 0o700
    assert env["BELAY_GIT_TOKEN"] == TOKEN and env["GIT_TERMINAL_PROMPT"] == "0"
    out = subprocess.run([env["GIT_ASKPASS"], "Password for 'https://example.com': "], env=env,
                         capture_output=True, text=True).stdout.strip()
    assert out == TOKEN
    user = subprocess.run([env["GIT_ASKPASS"], "Username for 'https://example.com': "], env=env,
                          capture_output=True, text=True).stdout.strip()
    assert user == "x-access-token"


def test_no_token_env_only_disables_prompts(tmp_path):
    assert GitAuth(None, tmp_path).env() == {"GIT_TERMINAL_PROMPT": "0"}


def test_git_errors_are_scrubbed(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text(TOKEN)
    auth = GitAuth(token_file, tmp_path / "auth")
    url = str(tmp_path / "missing" / TOKEN)
    with pytest.raises(GitError) as e:
        remote_head(url, "main", auth)
    assert TOKEN not in str(e.value) and "***" in str(e.value)
    src = SourceConfig(name="x", collection="code", branch="main", path=tmp_path / "x.git", url=url)
    with pytest.raises(GitError) as e:
        ensure_clone(src, auth)
    assert TOKEN not in str(e.value) and "***" in str(e.value)
    assert auth.scrub(f"fatal: {TOKEN}") == "fatal: ***"


def test_askpass_written_once_and_not_rewritten(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text(TOKEN)
    auth = GitAuth(token_file, tmp_path / "auth")
    first = auth.env()
    script = Path(first["GIT_ASKPASS"])
    before = script.stat()
    second = auth.env()
    after = script.stat()
    assert first == second
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)
    assert after.st_mode & 0o777 == 0o700 and "SECRETVALUE" not in script.read_text()
    assert [p.name for p in script.parent.iterdir()] == ["askpass.sh"]


def test_every_git_call_disables_credential_helper(tmp_path, monkeypatch):
    seen = []

    def fake_run(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=b"abc\trefs/heads/main\n", stderr=b"")

    monkeypatch.setattr(gitsync.subprocess, "run", fake_run)
    auth = GitAuth(None, tmp_path)
    src = SourceConfig(name="x", collection="code", branch="main", path=tmp_path / "x.git", url="https://example.com/r")
    remote_head(src.url, "main", auth)
    ensure_clone(src, auth)
    monkeypatch.setattr(gitsync, "head", lambda *a: "abc")
    gitsync.fetch_branch(src, auth)
    assert len(seen) == 3
    assert all(a[:3] == ["git", "-c", "credential.helper="] for a in seen)


def test_poll_clone_and_fetch_run_under_lock(make_repo, make_remote, tmp_path, monkeypatch):
    r = make_repo(); r.write("a.py", "x = 1\n"); r.commit("1")
    remote = make_remote(r)
    sy = syncer(tmp_path, remote_source("proj", remote, tmp_path))
    held = []
    real_clone, real_fetch = gitsync.ensure_clone, gitsync.fetch_branch

    def clone(*a, **k):
        held.append(("clone", sy.lock.locked()))
        return real_clone(*a, **k)

    def fetch(*a, **k):
        held.append(("fetch", sy.lock.locked()))
        return real_fetch(*a, **k)

    monkeypatch.setattr(gitsync, "ensure_clone", clone)
    monkeypatch.setattr(gitsync, "fetch_branch", fetch)
    sy.poll_once()
    r.write("b.py", "y = 2\n"); r.commit("2")
    r._git("push", "-q", str(remote), "main")
    sy.poll_once()
    assert ("fetch", True) in held
    assert held and all(locked for _, locked in held)


@pytest.mark.parametrize("content", ["", "  \n\t\n"])
def test_empty_token_file_is_rejected(tmp_path, content):
    token_file = tmp_path / "token"
    token_file.write_text(content)
    with pytest.raises(GitError) as e:
        GitAuth(token_file, tmp_path / "auth")
    assert str(e.value) == f"{token_file}: token file is empty"
