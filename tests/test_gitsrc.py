import pytest

from belay.gitsrc import BlobReader, GitError, changed_files, head, list_files


def test_lists_committed_files_not_working_tree(make_repo):
    r = make_repo(); r.write("a.py", "x"); r.commit("1"); r.write("b.py", "y")
    assert list_files(r.path, "main") == ["a.py"]


def test_reads_blob_at_ref(make_repo):
    r = make_repo(); r.write("a.py", "one"); c1 = r.commit("1"); r.write("a.py", "two"); r.commit("2")
    with BlobReader(r.path) as b:
        assert b.read(c1, "a.py") == b"one" and b.read("main", "a.py") == b"two"
        assert b.read("main", "missing.py") is None


def test_reads_blob_containing_newlines_and_binary(make_repo):
    data = b"a\nb\x00missing\nc\n"
    r = make_repo(); r.write_bytes("x.bin", data); r.write("y.txt", "after"); r.commit("1")
    with BlobReader(r.path) as b:
        assert b.read("main", "x.bin") == data and b.read("main", "y.txt") == b"after"


def test_changed_files_reports_rename_as_delete_and_add(make_repo):
    r = make_repo(); r.write("a.py", "x"); c1 = r.commit("1"); r.mv("a.py", "b.py"); c2 = r.commit("2")
    assert sorted(changed_files(r.path, c1, c2)) == ["a.py", "b.py"]


def test_head_returns_full_sha(make_repo):
    r = make_repo(); r.write("a", "x"); c = r.commit("1")
    assert head(r.path, "main") == c and len(c) == 40


def test_head_of_missing_branch_raises(make_repo):
    r = make_repo(); r.write("a", "x"); r.commit("1")
    with pytest.raises(GitError, match="feature/gone"):
        head(r.path, "feature/gone")


def test_head_of_missing_repo_raises(tmp_path):
    with pytest.raises(GitError):
        head(tmp_path / "nope", "main")


def test_paths_with_spaces_and_unicode(make_repo):
    r = make_repo(); r.write("Notes/Één idee.md", "x"); r.commit("1")
    assert list_files(r.path, "main") == ["Notes/Één idee.md"]
