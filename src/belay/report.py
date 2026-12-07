import re
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import median

from belay.transcripts import Session, ToolCall

EXPLORE_COMMANDS = {"grep", "rg", "cat", "find", "ls", "head", "tail", "sed", "awk", "tree", "wc"}
EXPLORE_TOOLS = {"Read", "Grep", "Glob"}
CD_PREFIX = re.compile(r"^\s*cd\s+[^;&]*(?:&&|;)\s*")


@dataclass
class ReportRow:
    label: str
    value: str


def _n(x: float) -> str:
    return f"{int(x):,}"


def is_exploration(call: ToolCall) -> bool:
    if call.name in EXPLORE_TOOLS:
        return True
    if call.name != "Bash":
        return False
    command = CD_PREFIX.sub("", str(call.input.get("command", "")), count=1).split()
    return bool(command) and command[0] in EXPLORE_COMMANDS


def is_belay_search(call: ToolCall) -> bool:
    return call.name.endswith("belay__search")


def build_report(sessions: Iterable[Session]) -> list[ReportRow]:
    count = 0
    first: list[int] = []
    peaks: list[int] = []
    cache_read = output = 0
    explore = [0, 0]
    belay = [0, 0]
    for s in sessions:
        count += 1
        contexts = []
        for turn in s.turns:
            if turn.usage:
                u = turn.usage
                contexts.append(u.input + u.cache_read + u.cache_write)
                cache_read += u.cache_read
                output += u.output
            for call in turn.tool_calls:
                bucket = explore if is_exploration(call) else belay if is_belay_search(call) else None
                if bucket is not None:
                    bucket[0] += 1
                    bucket[1] += call.result_chars
        if contexts:
            first.append(contexts[0])
            peaks.append(max(contexts))
    return [
        ReportRow("Sessions", _n(count)),
        ReportRow("Context before first message (median)", _n(median(first)) if first else "0"),
        ReportRow("Peak context per session (median / max)",
                  f"{_n(median(peaks))} / {_n(max(peaks))}" if peaks else "0 / 0"),
        ReportRow("Cache-read tokens", _n(cache_read)),
        ReportRow("Output tokens", _n(output)),
        ReportRow("Exploration calls", f"{_n(explore[0])} calls, ~{_n(explore[1] // 4)} tokens"),
        ReportRow("Belay search calls", f"{_n(belay[0])} calls, ~{_n(belay[1] // 4)} tokens"),
    ]
