import subprocess
from pathlib import Path

import pytest


class RepoHelper:
    def __init__(self, path: Path):
        self.path = path
        path.mkdir(parents=True)
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.name", "Test")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "commit.gpgsign", "false")

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.path), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def write(self, path: str, text: str) -> None:
        self.write_bytes(path, text.encode())

    def write_bytes(self, path: str, data: bytes) -> None:
        p = self.path / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def mv(self, old: str, new: str) -> None:
        self._git("mv", old, new)

    def rm(self, path: str) -> None:
        self._git("rm", "-q", path)

    def commit(self, msg: str) -> str:
        self._git("add", "-A")
        self._git("commit", "-q", "-m", msg)
        return self._git("rev-parse", "HEAD")

    def branch(self, name: str) -> None:
        self._git("switch", "-q", "-c", name)


@pytest.fixture
def make_repo(tmp_path):
    def factory(name: str = "repo") -> RepoHelper:
        return RepoHelper(tmp_path / name)
    return factory
