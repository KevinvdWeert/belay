import shutil
from datetime import date
from pathlib import Path

from belay.transcripts import iter_sessions

FIXTURES = Path(__file__).parent / "fixtures"


def test_parses_usage_and_tool_results():
    [s] = list(iter_sessions(FIXTURES / "transcripts"))
    assert s.id == "session1" and s.cwd == "/work/demo"
    assert s.turns[0].user_text == "where do we retry failed webhooks?"
    assert s.turns[1].usage.cache_read == 55208
    assert s.turns[1].tool_calls[0].name == "Bash" and s.turns[1].tool_calls[0].result_chars == 1234
    assert s.turns[2].tool_calls[0].input["file_path"].endswith("retry.ts")
    assert s.turns[2].tool_calls[0].result_chars == 1234


def test_assistant_blocks_sharing_an_id_are_one_turn():
    [s] = list(iter_sessions(FIXTURES / "transcripts"))
    assert [t.user_text is not None for t in s.turns] == [True, False, False, False, True, False]


def test_skips_corrupt_and_meta_lines():
    [s] = list(iter_sessions(FIXTURES / "transcripts"))
    assert s.turns[4].user_text == "thanks, that is all"


def test_date_filters(tmp_path):
    shutil.copy(FIXTURES / "transcripts" / "session1.jsonl", tmp_path / "s.jsonl")
    assert len(list(iter_sessions(tmp_path, since=date(2026, 11, 20)))) == 1
    assert list(iter_sessions(tmp_path, since=date(2026, 11, 21))) == []
    assert list(iter_sessions(tmp_path, until=date(2026, 11, 19))) == []


def test_reads_project_subdirectories(tmp_path):
    (tmp_path / "proj").mkdir()
    shutil.copy(FIXTURES / "transcripts" / "session1.jsonl", tmp_path / "proj" / "a.jsonl")
    assert [s.id for s in iter_sessions(tmp_path)] == ["a"]
