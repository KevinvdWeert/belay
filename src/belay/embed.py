from typing import Protocol

from belay.config import Config

BATCH = 4
QUERY_PREFIX = {
    "BAAI/bge-small-en-v1.5": "Represent this sentence for searching relevant passages: ",
}


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedder:
    def __init__(self, model: str = "BAAI/bge-small-en-v1.5", threads: int | None = None):
        from fastembed import TextEmbedding

        self.name = model
        self._model = TextEmbedding(model_name=model, threads=threads)
        self._dim: int | None = None

    @property
    def dim(self) -> int:
        if self._dim is None:
            self._dim = len(self.embed_query("dimension probe"))
        return self._dim

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = [v.tolist() for v in self._model.embed(texts, batch_size=BATCH)]
        if vectors and self._dim is None:
            self._dim = len(vectors[0])
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(QUERY_PREFIX.get(self.name, "") + text))).tolist()


def make_embedder(cfg: Config) -> Embedder:
    return FastEmbedder(cfg.model)
