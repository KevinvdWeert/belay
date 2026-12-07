from belay.chunking.code import chunk_code
from belay.chunking.markdown import chunk_markdown
from belay.chunking.model import Chunk


def chunk_file(path: str, content: str) -> list[Chunk]:
    if path.lower().endswith(".md"):
        return chunk_markdown(path, content)
    return chunk_code(path, content)
