import re
from pathlib import PurePosixPath

import yaml

from belay.chunking.model import Chunk

HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
WIKILINK = re.compile(r"\[\[([^\]|#]+)")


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
    raw = meta.get("tags") or []
    if isinstance(raw, str):
        raw = raw.split(",")
    tags = [str(t).strip() for t in raw if str(t).strip()]
    for link in WIKILINK.findall(content):
        tag = f"link:{link.strip()}"
        if tag not in tags:
            tags.append(tag)
    return tags


def chunk_markdown(path: str, content: str) -> list[Chunk]:
    lines = content.splitlines()
    meta, body_start = _frontmatter(lines)
    title = str(meta.get("title") or PurePosixPath(path).stem)
    tags = _tags(meta, content)

    sections: list[tuple[str | None, int]] = [(None, body_start)]
    stack: list[tuple[int, str]] = []
    fence = None
    for i in range(body_start, len(lines)):
        stripped = lines[i].lstrip()
        if fence:
            if stripped.startswith(fence):
                fence = None
            continue
        if stripped.startswith(("```", "~~~")):
            fence = stripped[:3]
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
        body = "\n".join(lines[start:end])
        chunks.append(Chunk(path, start + 1, end, symbol or title, "markdown", header + "\n" + body, tags))
    return chunks
