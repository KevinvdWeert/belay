import re
from pathlib import PurePosixPath

import yaml

from belay.chunking.model import Chunk, split_lines
from belay.chunking.windows import window_chunks

HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
WIKILINK = re.compile(r"\[\[([^\]|#]+)")
FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}(?=[^`]*$)|~{3,})")
MAX_SECTION = 120


def _frontmatter(lines: list[str]) -> tuple[dict, int]:
    if not lines or lines[0].strip() != "---":
        return {}, 0
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            try:
                meta = yaml.safe_load("\n".join(lines[1:i]))
            except yaml.YAMLError:
                meta = None
            return (meta if isinstance(meta, dict) else {}), i + 1
    return {}, 0


def _tags(meta: dict, content: str) -> list[str]:
    raw = meta.get("tags")
    if isinstance(raw, str):
        raw = raw.split(",")
    elif not isinstance(raw, list):
        raw = [] if raw is None else [raw]
    tags = [str(t).strip() for t in raw if t is not None and str(t).strip()]
    for link in WIKILINK.findall(content):
        tag = f"link:{link.strip()}"
        if tag not in tags:
            tags.append(tag)
    return tags


def chunk_markdown(path: str, content: str) -> list[Chunk]:
    lines = split_lines(content)
    meta, body_start = _frontmatter(lines)
    title = str(meta.get("title") or PurePosixPath(path).stem)
    tags = _tags(meta, content)

    sections: list[tuple[str | None, int]] = [(None, body_start)]
    stack: list[tuple[int, str]] = []
    fence: str | None = None
    for i in range(body_start, len(lines)):
        if fence:
            if re.match(rf"^ {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}\s*$", lines[i]):
                fence = None
            continue
        opened = FENCE_OPEN.match(lines[i])
        if opened:
            fence = opened.group(1)
            continue
        m = HEADING.match(lines[i])
        if m:
            level = len(m.group(1))
            stack = [s for s in stack if s[0] < level] + [(level, m.group(2))]
            sections.append((" > ".join(s[1] for s in stack), i))

    chunks = []
    for n, (symbol, start) in enumerate(sections):
        end = sections[n + 1][1] if n + 1 < len(sections) else len(lines)
        while start < end and not lines[start].strip():
            start += 1
        while end > start and not lines[end - 1].strip():
            end -= 1
        if start >= end:
            continue
        header = f"{title} > {symbol}" if symbol else title
        if end - start > MAX_SECTION:
            chunks += window_chunks(path, lines[start:end], "markdown", first_line=start + 1,
                                    symbol=symbol or title, header=header, tags=tags)
            continue
        body = "\n".join(lines[start:end])
        chunks.append(Chunk(path, start + 1, end, symbol or title, "markdown", header + "\n" + body, tags))
    return chunks
