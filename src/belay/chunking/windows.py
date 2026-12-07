from belay.chunking.model import Chunk


def window_chunks(path: str, lines: list[str], lang: str, first_line: int = 1, size: int = 60,
                  overlap: int = 10, symbol: str | None = None) -> list[Chunk]:
    header = f"{path} · {symbol}" if symbol else path
    chunks = []
    start = 0
    while start < len(lines):
        part = lines[start:start + size]
        chunks.append(Chunk(path, first_line + start, first_line + start + len(part) - 1, symbol,
                            lang, header + "\n" + "\n".join(part)))
        if start + size >= len(lines):
            break
        start += size - overlap
    return chunks
