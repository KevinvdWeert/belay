import re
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


HEADER = re.compile(rb"^[0-9a-f]{40,64} (\S+) (\d+)$")


class BlobReader:
    def __init__(self, repo: Path):
        self.repo = repo
        self.proc: subprocess.Popen | None = None
        self.check: subprocess.Popen | None = None

    def _spawn(self, mode: str) -> subprocess.Popen:
        return subprocess.Popen(["git", "-C", str(self.repo), "cat-file", mode],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def __enter__(self) -> "BlobReader":
        self.proc = self._spawn("--batch")
        return self

    def __exit__(self, *exc) -> None:
        for proc in (self.proc, self.check):
            if proc:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                proc.wait()
        self.proc = self.check = None

    def _ask(self, proc: subprocess.Popen, ref: str, path: str) -> tuple[bytes, int] | None:
        try:
            proc.stdin.write(f"{ref}:{path}\n".encode("utf-8", "surrogateescape"))
            proc.stdin.flush()
        except OSError as e:
            raise GitError(f"git cat-file in {self.repo} stopped: {e}") from e
        line = proc.stdout.readline()
        if not line:
            raise GitError(f"git cat-file in {self.repo} stopped")
        m = HEADER.match(line.rstrip(b"\n"))
        if not m:
            return None
        return m.group(1), int(m.group(2))

    def size(self, ref: str, path: str) -> int | None:
        if self.check is None:
            self.check = self._spawn("--batch-check")
        info = self._ask(self.check, ref, path)
        return info[1] if info and info[0] == b"blob" else None

    def read(self, ref: str, path: str) -> bytes | None:
        assert self.proc, "use BlobReader as a context manager"
        info = self._ask(self.proc, ref, path)
        if info is None:
            return None
        kind, size = info
        data = self.proc.stdout.read(size)
        self.proc.stdout.read(1)
        return data if kind == b"blob" else None
