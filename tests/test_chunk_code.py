from pathlib import Path

from belay.chunking import chunk_file
from belay.chunking.code import chunk_code, language_for

FIXTURES = Path(__file__).parent / "fixtures" / "code"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_language_for():
    assert [language_for(p) for p in ["a.php", "a.py", "a.jsx", "a.ts", "a.tsx", "a.scss", "a.txt"]] == \
        ["php", "python", "javascript", "typescript", "tsx", "scss", None]


def test_php_functions_and_class_become_chunks():
    cs = chunk_code("theme/functions.php", read_fixture("sample.php"))
    assert [c.symbol for c in cs if c.symbol] == ["belay_enqueue", "belay_menu", "Belay_Walker"]
    assert any("add_action" in c.body and c.symbol is None for c in cs)
    assert cs[-1].text.splitlines()[0] == "theme/functions.php · Belay_Walker"


def test_python_decorated_function_named():
    assert "handler" in [c.symbol for c in chunk_code("app.py", read_fixture("sample.py"))]


def test_ts_exported_function_named():
    symbols = [c.symbol for c in chunk_code("src/retry.ts", read_fixture("sample.ts"))]
    assert "retryWebhook" in symbols and "backoff" in symbols and "Hook" in symbols


def test_long_definition_is_windowed():
    src = "def big():\n" + "".join(f"    x{i} = {i}\n" for i in range(200))
    cs = chunk_code("big.py", src)
    assert len(cs) == 4 and all(c.symbol == "big" for c in cs) and cs[0].end_line == 60


def test_css_rules_are_packed_by_boundaries():
    cs = chunk_code("style.css", read_fixture("sample.css"))
    assert all(c.end_line - c.start_line + 1 <= 60 for c in cs) and len(cs) == 2


def test_unknown_extension_uses_windows():
    cs = chunk_code("notes.txt", "a\n" * 70)
    assert cs[1].start_line == 51 and cs[0].lang == "txt"


def test_every_line_is_covered():
    for name in ["sample.php", "sample.py", "sample.ts", "sample.css"]:
        src = read_fixture(name)
        cs = chunk_code(name, src)
        covered = {n for c in cs for n in range(c.start_line, c.end_line + 1)}
        nonblank = {i for i, line in enumerate(src.splitlines(), 1) if line.strip()}
        assert nonblank <= covered, name


def test_broken_source_still_chunks():
    assert chunk_code("x.py", "def (((\n" * 5)


def test_chunk_file_dispatches_markdown():
    assert chunk_file("n.md", "# A\nx\n")[0].lang == "markdown"
    assert chunk_file("a.py", "x = 1\n")[0].lang == "python"


def test_code_line_numbers_ignore_form_feed():
    src = "x = 1\x0c\n\n\ndef f():\n    return 2\n"
    [c] = [c for c in chunk_code("a.py", src) if c.symbol == "f"]
    assert c.start_line == 4 and c.body == "def f():\n    return 2"


def test_crlf_lines_are_stripped():
    [c] = chunk_code("a.py", "def f():\r\n    return 2\r\n")
    assert c.body == "def f():\n    return 2"
