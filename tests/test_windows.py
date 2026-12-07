from belay.chunking.windows import window_chunks


def test_windows_cover_all_lines_with_overlap():
    cs = window_chunks("a.txt", [f"l{i}" for i in range(1, 131)], "text")
    assert [(c.start_line, c.end_line) for c in cs] == [(1, 60), (51, 110), (101, 130)]


def test_windows_respect_first_line_offset():
    assert window_chunks("a.txt", ["x"] * 5, "text", first_line=200)[0].start_line == 200


def test_window_header_names_symbol():
    c = window_chunks("a.py", ["x"], "python", symbol="f()")[0]
    assert c.text.splitlines()[0] == "a.py · f()" and c.body == "x"


def test_sha_is_stable_and_text_based():
    a, b = window_chunks("a.txt", ["x"], "text")[0], window_chunks("a.txt", ["x"], "text")[0]
    c = window_chunks("a.txt", ["y"], "text")[0]
    assert a.sha256 == b.sha256 != c.sha256
