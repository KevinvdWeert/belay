import subprocess
from datetime import date
from pathlib import Path

import pytest
import yaml

from belay import notes
from belay.config import SourceConfig
from belay.gitsrc import GitError
from belay.gitsync import GitAuth
from belay.notes import render_note, save_note, slugify

DAY = date(2026, 12, 7)
AUTHOR = "Claude <claude@example.com>"


@pytest.mark.parametrize("title,slug", [("Webhook retries", "webhook-retries"), ("../../etc/passwd", "etc-passwd"),
    ("", "note"), ("Één idee 🚀", "een-idee"), ("x" * 300, "x" * 60), ("a" * 59 + " b", "a" * 59)])
def test_slugify(title, slug):
    assert slugify(title) == slug


def test_render_note_frontmatter():
    text = render_note("Title", "Body text", ["a", "b"], ["Other note"], DAY)
    _, fm, rest = text.split("---\n", 2)
    meta = yaml.safe_load(fm)
    assert meta == {"type": "note", "date": DAY, "tags": ["a", "b"], "author": "claude"}
    assert "# Title" in rest and "Body text" in rest and "Links: [[Other note]]" in rest
    assert "Links:" not in render_note("T", "B", [], [], DAY)


def setup(make_repo, make_remote, tmp_path):
    r = make_repo()
    r.write("README.md", "hello\n")
    r.write("Claude/old.md", "old\n")
    r.commit("1")
    remote = make_remote(r)
    src = SourceConfig(name="vault", collection="notes", branch="main",
                       path=tmp_path / "data" / "repos" / "vault.git", url=str(remote))
    return r, remote, src, GitAuth(None, tmp_path / "auth")


def tree(remote: Path, ref: str = "main") -> dict[str, str]:
    out = subprocess.run(["git", "-C", str(remote), "ls-tree", "-r", ref], check=True, capture_output=True,
                         text=True).stdout.splitlines()
    return {line.split("\t")[1]: line.split()[2] for line in out}


def show(remote: Path, path: str) -> str:
    return subprocess.run(["git", "-C", str(remote), "show", f"main:{path}"], check=True, capture_output=True,
                          text=True).stdout


def test_save_note_pushes_new_file_only(make_repo, make_remote, tmp_path):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    before = tree(remote)
    path = save_note(src, auth, AUTHOR, "X", "body", day=DAY)
    assert path == "Claude/2026-12-07-x.md"
    after = tree(remote)
    assert set(after) - set(before) == {path}
    assert all(after[p] == before[p] for p in before)
    assert "body" in show(remote, path)
    log = subprocess.run(["git", "-C", str(remote), "log", "-1", "--format=%an <%ae>|%cn <%ce>|%s", "main"],
                         check=True, capture_output=True, text=True).stdout.strip()
    assert log == f"{AUTHOR}|{AUTHOR}|Add note {path}"
    local = subprocess.run(["git", "-C", str(src.path), "rev-parse", "main"], capture_output=True, text=True)
    remote_rev = subprocess.run(["git", "-C", str(remote), "rev-parse", "main"], capture_output=True, text=True)
    assert local.stdout == remote_rev.stdout


def test_save_note_never_overwrites(make_repo, make_remote, tmp_path):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    p1 = save_note(src, auth, AUTHOR, "X", "first", day=DAY)
    p2 = save_note(src, auth, AUTHOR, "X", "second", day=DAY)
    p3 = save_note(src, auth, AUTHOR, "X", "third", day=DAY)
    assert (p1, p2, p3) == ("Claude/2026-12-07-x.md", "Claude/2026-12-07-x-2.md", "Claude/2026-12-07-x-3.md")
    assert "first" in show(remote, p1) and "second" in show(remote, p2)


def test_save_note_retries_when_remote_moved(make_repo, make_remote, tmp_path, monkeypatch):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    real_push = notes._push
    calls = []

    def moved_push(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            r.write("foreign.md", "foreign\n")
            r.commit("foreign")
            r._git("push", "-q", str(remote), "main")
        return real_push(*a, **k)

    monkeypatch.setattr(notes, "_push", moved_push)
    path = save_note(src, auth, AUTHOR, "X", "body", day=DAY)
    assert len(calls) == 2
    files = tree(remote)
    assert "foreign.md" in files and path in files


def test_save_note_retry_rechecks_name(make_repo, make_remote, tmp_path, monkeypatch):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    real_push = notes._push
    calls = []

    def moved_push(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            r.write("Claude/2026-12-07-x.md", "theirs\n")
            r.commit("same name")
            r._git("push", "-q", str(remote), "main")
        return real_push(*a, **k)

    monkeypatch.setattr(notes, "_push", moved_push)
    path = save_note(src, auth, AUTHOR, "X", "mine", day=DAY)
    assert path == "Claude/2026-12-07-x-2.md"
    assert show(remote, "Claude/2026-12-07-x.md") == "theirs\n"


def test_save_note_gives_up_after_retries(make_repo, make_remote, tmp_path, monkeypatch):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    real_push = notes._push
    calls = []

    def always_moved(*a, **k):
        calls.append(1)
        r.write(f"f{len(calls)}.md", "x\n")
        r.commit("foreign")
        r._git("push", "-q", str(remote), "main")
        return real_push(*a, **k)

    monkeypatch.setattr(notes, "_push", always_moved)
    with pytest.raises(GitError):
        save_note(src, auth, AUTHOR, "X", "body", day=DAY)
    assert len(calls) == 4


def test_save_note_other_push_failure_raises_immediately(make_repo, make_remote, tmp_path, monkeypatch):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    calls = []

    def denied(*a, **k):
        calls.append(1)
        raise GitError("remote: permission denied")

    monkeypatch.setattr(notes, "_push", denied)
    with pytest.raises(GitError, match="permission denied"):
        save_note(src, auth, AUTHOR, "X", "body", day=DAY)
    assert len(calls) == 1


def test_save_note_succeeds_when_local_ref_update_fails(make_repo, make_remote, tmp_path, monkeypatch):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    real_git = notes._git

    def flaky(auth, *args, **kw):
        if "update-ref" in args:
            raise GitError("cannot lock ref")
        return real_git(auth, *args, **kw)

    monkeypatch.setattr(notes, "_git", flaky)
    path = save_note(src, auth, AUTHOR, "X", "body", day=DAY)
    assert path in tree(remote)


def test_push_runs_with_c_locale(make_repo, make_remote, tmp_path, monkeypatch):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    real_git = notes._git
    envs = []

    def spy(auth, *args, **kw):
        if "push" in args:
            envs.append(kw.get("env"))
        return real_git(auth, *args, **kw)

    monkeypatch.setattr(notes, "_git", spy)
    save_note(src, auth, AUTHOR, "X", "body", day=DAY)
    assert envs == [{"LC_ALL": "C"}]


def test_save_note_without_url(tmp_path):
    src = SourceConfig(name="vault", collection="notes", branch="main", path=tmp_path / "v.git", url=None)
    with pytest.raises(GitError, match="vault: no url to push to"):
        save_note(src, GitAuth(None, tmp_path / "auth"), AUTHOR, "X", "b", day=DAY)


@pytest.mark.parametrize("title", ["../../etc/passwd", "Claude/../x", "", "x" * 300, "🚀🚀", "a\nb\x00c"])
def test_save_note_hostile_title_stays_in_claude_folder(make_repo, make_remote, tmp_path, title):
    r, remote, src, auth = setup(make_repo, make_remote, tmp_path)
    before = tree(remote)
    path = save_note(src, auth, AUTHOR, title, "body", day=DAY)
    assert path.startswith("Claude/2026-12-07-") and path.endswith(".md")
    name = path[len("Claude/"):]
    assert "/" not in name and ".." not in name and all(c.isascii() and (c.isalnum() or c in "-.") for c in name)
    assert set(tree(remote)) - set(before) == {path}
