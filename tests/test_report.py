import shutil
from datetime import date
from pathlib import Path

import belay.cli
from belay.cli import main
from belay.report import build_report
from belay.transcripts import Session, ToolCall, Turn, Usage, iter_sessions

FIXTURES = Path(__file__).parent / "fixtures"


def rows_of(sessions) -> dict[str, str]:
    return {r.label: r.value for r in build_report(sessions)}


def test_report_values_from_fixture():
    rows = rows_of(iter_sessions(FIXTURES / "transcripts"))
    assert list(rows) == ["Sessions", "Context before first message (median)",
                          "Peak context per session (median / max)", "Cache-read tokens", "Output tokens",
                          "Exploration calls", "Belay search calls"]
    assert rows["Sessions"] == "1"
    assert rows["Context before first message (median)"] == "55,208"
    assert rows["Peak context per session (median / max)"] == "60,051 / 60,051"
    assert rows["Cache-read tokens"] == "232,208"
    assert rows["Output tokens"] == "200"
    assert rows["Exploration calls"] == "2 calls, ~617 tokens"
    assert rows["Belay search calls"] == "0 calls, ~0 tokens"


def test_exploration_and_belay_classification():
    calls = [ToolCall("Bash", {"command": "cd /x && rg foo"}, 40), ToolCall("Bash", {"command": "npm test"}, 400),
             ToolCall("Bash", {"command": "cd src; ls -la"}, 8), ToolCall("Glob", {}, 4),
             ToolCall("mcp__belay__search", {}, 100), ToolCall("Edit", {}, 50)]
    s = Session("s", None, [Turn("q", None, []), Turn(None, Usage(1, 2, 3, 4), calls)])
    rows = rows_of([s])
    assert rows["Exploration calls"] == "3 calls, ~13 tokens"
    assert rows["Belay search calls"] == "1 calls, ~25 tokens"


def test_report_date_filter(tmp_path, capsys, monkeypatch):
    shutil.copy(FIXTURES / "transcripts" / "session1.jsonl", tmp_path / "s.jsonl")
    real = iter_sessions
    monkeypatch.setattr(belay.cli, "iter_sessions", lambda **kw: real(tmp_path, **kw))
    assert main(["report", "--since", "2026-11-21"]) == 0
    assert "Sessions" in capsys.readouterr().out
    assert rows_of(iter_sessions(tmp_path, since=date(2026, 11, 21)))["Sessions"] == "0"
    main(["report", "--until", "2026-11-20"])
    out = capsys.readouterr().out
    assert "55,208" in out


def test_report_empty():
    rows = rows_of([])
    assert rows["Sessions"] == "0" and rows["Context before first message (median)"] == "0"
