import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path


@dataclass
class Usage:
    input: int
    cache_read: int
    cache_write: int
    output: int


@dataclass
class ToolCall:
    name: str
    input: dict
    result_chars: int = 0


@dataclass
class Turn:
    user_text: str | None
    usage: Usage | None
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class Session:
    id: str
    cwd: str | None
    turns: list[Turn]


def _result_chars(content) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(len(b.get("text", "")) for b in content if isinstance(b, dict))
    return 0


def _prompt_text(content) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if texts and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return "\n".join(texts)
    return None


def _usage(raw: dict) -> Usage:
    return Usage(raw.get("input_tokens", 0), raw.get("cache_read_input_tokens", 0),
                 raw.get("cache_creation_input_tokens", 0), raw.get("output_tokens", 0))


def parse_session(path: Path) -> tuple[Session, str | None]:
    turns: list[Turn] = []
    by_message: dict[str, Turn] = {}
    by_tool: dict[str, ToolCall] = {}
    cwd = None
    started = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(d, dict) or d.get("isSidechain") or d.get("type") not in ("user", "assistant"):
                continue
            msg = d.get("message")
            if not isinstance(msg, dict):
                continue
            cwd = cwd or d.get("cwd")
            started = started or d.get("timestamp")
            content = msg.get("content")
            if d["type"] == "user":
                if isinstance(content, list):
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in by_tool:
                            by_tool[b["tool_use_id"]].result_chars = _result_chars(b.get("content"))
                text = None if d.get("isMeta") else _prompt_text(content)
                if text is not None:
                    turns.append(Turn(text, None, []))
                continue
            key = msg.get("id") or d.get("uuid") or str(len(turns))
            turn = by_message.get(key)
            if turn is None:
                usage = msg.get("usage")
                turn = Turn(None, _usage(usage) if isinstance(usage, dict) else None, [])
                by_message[key] = turn
                turns.append(turn)
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    call = ToolCall(b.get("name", ""), b.get("input") or {})
                    by_tool[b.get("id", "")] = call
                    turn.tool_calls.append(call)
    return Session(path.stem, cwd, turns), started


def iter_sessions(root: Path = Path("~/.claude/projects").expanduser(), since: date | None = None,
                  until: date | None = None) -> Iterator[Session]:
    files = sorted([*root.glob("*.jsonl"), *root.glob("*/*.jsonl")], key=lambda p: p.stat().st_mtime)
    for path in files:
        session, started = parse_session(path)
        if not session.turns:
            continue
        day = date.fromisoformat(started[:10]) if started else None
        if since and (day is None or day < since):
            continue
        if until and (day is None or day > until):
            continue
        yield session
