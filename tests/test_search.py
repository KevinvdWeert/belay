import pytest

from belay.chunking.model import Chunk
from belay.search import format_hits, rrf, search
from belay.store import ChunkRow, FileMeta, Store
from conftest import FakeEmbedder

CODE = FileMeta("code", "api-server", "dev", "a1b2c3d4e5f6", None, "fake")
NOTES = FileMeta("notes", "vault", "main", "0000000aaaa", "owner", "fake")


def row(**kw) -> ChunkRow:
    base = dict(id=1, collection="code", source="api-server", branch="dev", path="src/webhooks/retry.ts",
                start_line=110, end_line=145, symbol="retryWebhook", lang="typescript",
                text="src/webhooks/retry.ts · retryWebhook\nexport async function retryWebhook() {}", sha256="x",
                commit="a1b2c3d4e5f6", author=None, tags=[], indexed_at="now", model="fake")
    base.update(kw)
    return ChunkRow(**base)


def big_row(lines: int) -> ChunkRow:
    body = "\n".join(f"line {i} " + "x" * 40 for i in range(lines))
    return row(start_line=1, end_line=lines, text="big.py\n" + body)


@pytest.fixture
def seeded(tmp_path):
    emb = FakeEmbedder(dim=16)
    s = Store(tmp_path / "t.db", dim=emb.dim)
    items = [
        (CODE, Chunk("src/refund.py", 1, 9, "handle_refund", "python",
                     "src/refund.py · handle_refund\ndef handle_refund(order):\n    money back to customer", [])),
        (CODE, Chunk("src/style.css", 1, 4, None, "css", "src/style.css\n.grid { display: grid }", [])),
        (CODE, Chunk("src/mail.ts", 1, 5, "sendMail", "typescript",
                     "src/mail.ts · sendMail\nfunction sendMail(to) { smtp }", [])),
        (NOTES, Chunk("Areas/refunds.md", 1, 3, "Refunds", "markdown",
                      "refunds > Refunds\nmoney back policy for customer orders", [])),
    ]
    for meta, c in items:
        [v] = emb.embed_documents([c.text])
        s.apply_file(c.path, meta, [c], {c.sha256: v})
    return s, emb


def test_rrf_rewards_agreement():
    assert rrf([[1, 2, 3], [3, 1, 4]])[:2] == [1, 3]


def test_rrf_ties_broken_by_first_appearance():
    assert rrf([[5], [6]]) == [5, 6]


def test_search_combines_keyword_and_vector(seeded):
    s, emb = seeded
    assert search(s, emb, "handle_refund")[0].path == "src/refund.py"
    assert "src/refund.py" in [h.path for h in search(s, emb, "customer money back", collection="code")]


def test_search_collection_filter(seeded):
    s, emb = seeded
    assert {h.collection for h in search(s, emb, "money back customer", collection="notes")} == {"notes"}


def test_path_and_lang_filters(seeded):
    s, emb = seeded
    assert {h.path for h in search(s, emb, "grid sendMail handle_refund", path="src/*.ts")} == {"src/mail.ts"}
    assert {h.lang for h in search(s, emb, "grid sendMail handle_refund", lang="css")} == {"css"}


def test_search_respects_k(seeded):
    s, emb = seeded
    assert len(search(s, emb, "grid sendMail handle_refund refunds", k=2)) == 2


def test_format_header_and_body():
    out = format_hits([row()], 1500)
    assert out.startswith("[1] code · api-server · src/webhooks/retry.ts:110-145 · retryWebhook() · dev@a1b2c3d\n")
    assert out.endswith("export async function retryWebhook() {}")


def test_format_notes_and_missing_symbol():
    note = row(collection="notes", source="vault", path="Areas/api.md", start_line=9, end_line=14,
               symbol="Webhooks > Retries", lang="markdown", text="api > Webhooks > Retries\nbody")
    css = row(id=2, symbol=None, lang="css", path="a.css", start_line=1, end_line=2, text="a.css\n.a{}")
    lines = format_hits([note, css], 1500).split("\n")
    assert lines[0] == "[1] notes · vault · Areas/api.md:9-14 · Webhooks > Retries"
    assert lines[3] == "[2] code · api-server · a.css:1-2 · dev@a1b2c3d"


def test_format_respects_cap():
    out = format_hits([big_row(lines=400)] * 3, 1500)
    assert len(out) // 4 <= 1500 and "use read_lines" in out
    first = out.split("\n\n[2] ")[0]
    trimmed_at = int(first.split("trimmed at line ")[1].split(",")[0])
    assert f"line {trimmed_at - 2} " in first and f"line {trimmed_at - 1} " not in first


def test_no_results():
    assert format_hits([], 1500) == "No results."


def test_format_shows_every_hit_within_cap():
    rows = [big_row(lines=400) for _ in range(5)]
    out = format_hits(rows, 1500)
    assert len(out) // 4 <= 1500
    assert all(f"[{n}] " in out for n in range(1, 6))


def test_format_short_hits_leave_room_for_long_one():
    small = row(text="a.py\nx = 1")
    out = format_hits([small, small, big_row(lines=400)], 1500)
    assert len(out) > 5000 and len(out) // 4 <= 1500
