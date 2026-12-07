import hashlib
import re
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


class FakeEmbedder:
    def __init__(self, dim: int = 8):
        self.name = "fake"
        self.dim = dim
        self.calls = 0

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for word in re.findall(r"\w+", text.lower()):
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0
        if not any(v):
            v[0] = 1.0
        return v

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


@pytest.fixture
def make_remote(tmp_path):
    def factory(repo: RepoHelper, name: str = "remote") -> Path:
        remote = tmp_path / f"{name}.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(repo.path), str(remote)], check=True,
                       capture_output=True)
        return remote
    return factory


@pytest.fixture
def anyio_backend():
    return "asyncio"
