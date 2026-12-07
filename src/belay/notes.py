import re
import tempfile
import unicodedata
from datetime import date
from pathlib import Path

import yaml

from belay.config import SourceConfig
from belay.gitsrc import GitError
from belay.gitsync import GitAuth, _git, ensure_clone, fetch_branch

RETRIES = 3


def slugify(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:60].rstrip("-")
    return slug or "note"


def render_note(title: str, body: str, tags: list[str], links: list[str], day: date) -> str:
    meta = yaml.safe_dump({"type": "note", "date": day, "tags": list(tags), "author": "claude"},
                          default_flow_style=False, sort_keys=False, allow_unicode=True)
    heading = " ".join(title.split())
    text = f"---\n{meta}---\n\n# {heading}\n\n{body.strip()}\n"
    if links:
        text += "\nLinks: " + " ".join(f"[[{link}]]" for link in links) + "\n"
    return text


def _free_path(src: SourceConfig, auth: GitAuth, head: str, day: date, slug: str) -> str:
    n = 1
    while True:
        suffix = "" if n == 1 else f"-{n}"
        path = f"Claude/{day.isoformat()}-{slug}{suffix}.md"
        if not _git(auth, "-C", str(src.path), "ls-tree", "--name-only", head, "--", path).strip():
            return path
        n += 1


def _identity(author: str) -> dict[str, str]:
    m = re.fullmatch(r"\s*(.*?)\s*<([^<>]*)>\s*", author)
    name, email = (m.group(1), m.group(2)) if m else (author.strip(), "")
    return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}


def _commit(src: SourceConfig, auth: GitAuth, head: str, author: str, path: str, text: str) -> str:
    repo = ["-C", str(src.path)]
    blob = _git(auth, *repo, "hash-object", "-w", "--stdin", input=text.encode()).strip()
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        _git(auth, *repo, "read-tree", head, env=env)
        _git(auth, *repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
        tree = _git(auth, *repo, "write-tree", env=env).strip()
    return _git(auth, *repo, "commit-tree", tree, "-p", head, "-m", f"Add note {path}",
                env=_identity(author)).strip()


def _push(src: SourceConfig, auth: GitAuth, commit: str) -> None:
    _git(auth, "-C", str(src.path), "push", src.url, f"{commit}:refs/heads/{src.branch}",
         env={"LC_ALL": "C"})


def _rejected(e: GitError) -> bool:
    msg = str(e)
    return "[rejected]" in msg or "non-fast-forward" in msg or "fetch first" in msg


def save_note(src: SourceConfig, auth: GitAuth, author: str, title: str, body: str,
              tags: list[str] = [], links: list[str] = [], day: date | None = None) -> str:
    if not src.url:
        raise GitError(f"{src.name}: no url to push to")
    day = day or date.today()
    text = render_note(title, body, tags, links, day)
    slug = slugify(title)
    ensure_clone(src, auth)
    head = fetch_branch(src, auth)
    for attempt in range(RETRIES + 1):
        path = _free_path(src, auth, head, day, slug)
        commit = _commit(src, auth, head, author, path, text)
        try:
            _push(src, auth, commit)
        except GitError as e:
            if not _rejected(e):
                raise
            if attempt == RETRIES:
                raise GitError(auth.scrub(f"{src.name}: push rejected after {RETRIES} retries: {e}")) from e
            head = fetch_branch(src, auth)
            continue
        try:
            _git(auth, "-C", str(src.path), "update-ref", f"refs/heads/{src.branch}", commit, head)
        except GitError:
            pass
        return path
    raise AssertionError("unreachable")
