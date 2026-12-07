import os
import subprocess
import sys
import threading
from pathlib import Path

from belay.config import Config, ServerConfig, SourceConfig
from belay.gitsrc import GitError, head
from belay.index import Indexer, IndexResult

ASKPASS = """#!/bin/sh
case "$1" in
Username*) echo x-access-token ;;
*) echo "$BELAY_GIT_TOKEN" ;;
esac
"""


class GitAuth:
    def __init__(self, token_file: Path | None, workdir: Path):
        self.workdir = Path(workdir)
        self.token = ""
        self.script: Path | None = None
        if token_file:
            try:
                self.token = Path(token_file).read_text().strip()
            except OSError as e:
                raise GitError(f"cannot read token file {token_file}: {e.strerror}") from e
            if not self.token:
                raise GitError(f"{token_file}: token file is empty")
        if self.token:
            self.workdir.mkdir(parents=True, exist_ok=True)
            tmp = self.workdir / f".askpass.{os.getpid()}.tmp"
            tmp.write_text(ASKPASS)
            tmp.chmod(0o700)
            self.script = self.workdir / "askpass.sh"
            os.replace(tmp, self.script)

    def env(self) -> dict[str, str]:
        env = {"GIT_TERMINAL_PROMPT": "0"}
        if self.script:
            env["GIT_ASKPASS"] = str(self.script)
            env["BELAY_GIT_TOKEN"] = self.token
        return env

    def scrub(self, text: str) -> str:
        return text.replace(self.token, "***") if self.token else text


def _git(auth: GitAuth, *args: str, input: bytes | None = None, env: dict[str, str] | None = None) -> str:
    try:
        proc = subprocess.run(["git", "-c", "credential.helper=", *args], capture_output=True, input=input,
                              env={**os.environ, **auth.env(), **(env or {})})
    except OSError as e:
        raise GitError(auth.scrub(f"git: {e}")) from e
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(auth.scrub(f"git {' '.join(args)}: {msg}"))
    return proc.stdout.decode("utf-8", "replace")


def remote_head(url: str, branch: str, auth: GitAuth) -> str:
    out = _git(auth, "ls-remote", url, f"refs/heads/{branch}").split()
    if not out:
        raise GitError(auth.scrub(f"{url}: branch {branch} not found on remote"))
    return out[0]


def ensure_clone(src: SourceConfig, auth: GitAuth) -> None:
    if src.path.exists():
        return
    src.path.parent.mkdir(parents=True, exist_ok=True)
    _git(auth, "clone", "--bare", "--single-branch", "--branch", src.branch, src.url, str(src.path))


def fetch_branch(src: SourceConfig, auth: GitAuth) -> str:
    _git(auth, "-C", str(src.path), "fetch", src.url, f"+refs/heads/{src.branch}:refs/heads/{src.branch}")
    return head(src.path, src.branch)


def _local_head(src: SourceConfig) -> str | None:
    try:
        return head(src.path, src.branch)
    except GitError:
        return None


class Syncer:
    def __init__(self, cfg: Config, indexer: Indexer, lock: threading.Lock, auth: GitAuth):
        self.cfg = cfg
        self.indexer = indexer
        self.lock = lock
        self.auth = auth

    def _sync(self, src: SourceConfig) -> None:
        with self.lock:
            ensure_clone(src, self.auth)
        if remote_head(src.url, src.branch, self.auth) != _local_head(src):
            with self.lock:
                fetch_branch(src, self.auth)

    def poll_once(self) -> list[IndexResult]:
        results = []
        for src in self.cfg.sources:
            if src.url:
                try:
                    self._sync(src)
                except GitError as e:
                    results.append(IndexResult(src.name, error=self.auth.scrub(f"{src.name}: {e}")))
                    continue
            with self.lock:
                results.append(self.indexer.index_source(src))
        return results

    def run_forever(self, stop: threading.Event) -> None:
        interval = (self.cfg.server or ServerConfig(base_url="")).poll_interval
        while not stop.is_set():
            try:
                for res in self.poll_once():
                    if res.error:
                        print(f"sync failed: {res.error}", file=sys.stderr)
                    elif res.files or res.added or res.removed:
                        print(f"synced {res.source}: {res.files} files, +{res.added} -{res.removed}",
                              file=sys.stderr)
            except Exception as e:
                print(f"sync error: {self.auth.scrub(str(e))}", file=sys.stderr)
            stop.wait(interval)
