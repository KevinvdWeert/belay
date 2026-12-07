import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from belay.config import Config
from belay.embed import Embedder
from belay.gitsrc import GitError, list_files
from belay.search import search
from belay.store import Store
from belay.transcripts import Session

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
MIN_PROMPT = 20
MAX_EDITED = 5
NOISE_PREFIXES = ("<", "[Request interrupted", "This session is being continued", "Caveat:")
PASTED = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)
IMAGE = re.compile(r"\[Image #\d+\]")


@dataclass
class EvalItem:
    q: str
    expect: list[str]
    source: str | None = None


@dataclass
class EvalResult:
    recall: float
    total: int
    misses: list[tuple[EvalItem, list[str]]] = field(default_factory=list)


def load_eval(path: Path) -> list[EvalItem]:
    raw = yaml.safe_load(Path(path).read_text()) or []
    return [EvalItem(str(r["q"]), [str(e) for e in r["expect"]], r.get("source")) for r in raw]


def save_eval(path: Path, items: list[EvalItem]) -> None:
    data = [{"q": i.q, "expect": i.expect, **({"source": i.source} if i.source else {})} for i in items]
    Path(path).write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100))


def run_eval(store: Store, embedder: Embedder, items: list[EvalItem], k: int = 5) -> EvalResult:
    misses = []
    for item in items:
        hits = search(store, embedder, item.q, k=k)
        if not any(h.path in item.expect and (item.source is None or h.source == item.source) for h in hits):
            misses.append((item, [h.path for h in hits]))
    total = len(items)
    return EvalResult((total - len(misses)) / total if total else 0.0, total, misses)


def clean_prompt(text: str) -> str | None:
    text = text.strip()
    if text.startswith(NOISE_PREFIXES) and not text.startswith("<pasted_content"):
        return None
    text = IMAGE.sub("", PASTED.sub("", text)).strip()
    return text if len(text) > MIN_PROMPT else None


def draft_eval(sessions: Iterable[Session], cfg: Config, limit: int = 40) -> list[EvalItem]:
    sources = sorted((s for s in cfg.sources if s.path), key=lambda s: len(str(s.path.resolve())), reverse=True)
    indexed: dict[str, set[str]] = {}

    def locate(path: Path) -> tuple[str, str] | None:
        resolved = path.resolve()
        for src in sources:
            try:
                rel = resolved.relative_to(src.path.resolve()).as_posix()
            except ValueError:
                continue
            if src.name not in indexed:
                try:
                    indexed[src.name] = set(list_files(src.path, src.branch))
                except GitError:
                    indexed[src.name] = set()
            return (src.name, rel) if rel in indexed[src.name] else None
        return None

    items: list[EvalItem] = []
    for session in sessions:
        cwd = Path(session.cwd or "/")
        prompt: str | None = None
        edited: list[tuple[str, str]] = []
        for turn in [*session.turns, None]:
            if turn is None or turn.user_text is not None:
                if prompt:
                    if 0 < len(edited) <= MAX_EDITED:
                        name = Counter(src for src, _ in edited).most_common(1)[0][0]
                        items.append(EvalItem(prompt, [rel for src, rel in edited if src == name], name))
                    break
                prompt = clean_prompt(turn.user_text) if turn else None
                continue
            for call in turn.tool_calls:
                fp = call.input.get("file_path") or call.input.get("notebook_path")
                if not prompt or call.name not in EDIT_TOOLS or not isinstance(fp, str):
                    continue
                hit = locate(cwd / fp)
                if hit and hit not in edited:
                    edited.append(hit)
    return list(reversed(items))[:limit]
