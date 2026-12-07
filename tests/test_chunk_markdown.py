from belay.chunking.markdown import chunk_markdown

NOTE = """---
tags: [webhooks, api]
---
Intro line about [[Idempotency]].

# Webhooks
Retry logic.

## Retries
```bash
# not a heading
curl -X POST
```
Double firing happens when...
"""


def test_markdown_splits_on_headings_outside_fences():
    cs = chunk_markdown("Areas/api.md", NOTE)
    assert [c.symbol for c in cs] == ["api", "Webhooks", "Webhooks > Retries"]
    assert cs[2].start_line == 9 and cs[2].end_line == 14
    assert "# not a heading" in cs[2].body


def test_markdown_tags_include_frontmatter_and_links():
    assert set(chunk_markdown("Areas/api.md", NOTE)[0].tags) == {"webhooks", "api", "link:Idempotency"}


def test_markdown_comma_string_tags_and_title():
    cs = chunk_markdown("a.md", "---\ntitle: Notes\ntags: x, y\n---\nbody\n")
    assert cs[0].symbol == "Notes" and set(cs[0].tags) == {"x", "y"}


def test_markdown_header_line_has_title_path():
    assert chunk_markdown("Areas/api.md", NOTE)[2].text.splitlines()[0] == "api > Webhooks > Retries"


def test_markdown_level_four_heading_stays_in_parent():
    cs = chunk_markdown("a.md", "# A\nx\n#### deep\ny\n")
    assert [c.symbol for c in cs] == ["A"]


def test_empty_note_has_no_chunks():
    assert chunk_markdown("a.md", "") == []
