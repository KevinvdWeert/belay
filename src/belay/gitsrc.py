import subprocess
from pathlib import Path


class GitError(Exception):
    pass


def _git(repo: Path, *args: str) -> bytes:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    except OSError as e:
        raise GitError(f"{repo}: {e}") from e
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(f"git {' '.join(args)} in {repo}: {msg}")
    return proc.stdout


def head(repo: Path, ref: str) -> str:
    if not Path(repo).is_dir():
        raise GitError(f"{repo}: not a directory")
    try:
        return _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip()
    except GitError as e:
        raise GitError(f"{repo}: ref {ref} not found") from e


def _split(out: bytes) -> list[str]:
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def list_files(repo: Path, ref: str) -> list[str]:
    return _split(_git(repo, "ls-tree", "-r", "-z", "--name-only", ref))


def changed_files(repo: Path, old: str, new: str) -> list[str]:
    return _split(_git(repo, "diff", "--name-only", "-z", "--no-renames", old, new))


class BlobReader:
    def __init__(self, repo: Path):
        self.repo = repo
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> "BlobReader":
        self.proc = subprocess.Popen(["git", "-C", str(self.repo), "cat-file", "--batch"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        return self

    def __exit__(self, *exc) -> None:
        if self.proc:
            self.proc.stdin.close()
            self.proc.wait()
            self.proc = None

    def read(self, ref: str, path: str) -> bytes | None:
        assert self.proc, "use BlobReader as a context manager"
        self.proc.stdin.write(f"{ref}:{path}\n".encode("utf-8", "surrogateescape"))
        self.proc.stdin.flush()
        header = self.proc.stdout.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            if len(header) == 3:
                self.proc.stdout.read(int(header[2]) + 1)
            return None
        data = self.proc.stdout.read(int(header[2]))
        self.proc.stdout.read(1)
        return data
