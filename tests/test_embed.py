import math

import pytest

from belay.embed import FastEmbedder
from conftest import FakeEmbedder


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def test_fake_embedder_similarity():
    e = FakeEmbedder()
    q = e.embed_query("webhook retry")
    near, far = e.embed_documents(["retry the webhook", "css grid layout"])
    assert cosine(q, near) > cosine(q, far)


@pytest.mark.slow
def test_fastembed_default_model():
    e = FastEmbedder()
    [v] = e.embed_documents(["def handle_refund(order): ..."])
    assert e.dim == 384 and len(v) == 384
    assert len(e.embed_query("refund handling")) == 384
    assert e.embed_documents([]) == []


class RecordingModel:
    def __init__(self):
        self.seen = []

    def embed(self, texts, batch_size=256):
        import numpy as np
        texts = list(texts)
        self.seen.append((texts, batch_size))
        return iter([np.zeros(3) for _ in texts])

    def query_embed(self, query):
        return self.embed([query])


def recording_embedder(model: str) -> FastEmbedder:
    e = FastEmbedder.__new__(FastEmbedder)
    e.name, e._model, e._dim = model, RecordingModel(), None
    return e


def test_documents_embedded_in_small_batches():
    e = recording_embedder("BAAI/bge-small-en-v1.5")
    e.embed_documents(["a", "b"])
    assert e._model.seen[0][1] <= 8


def test_bge_query_gets_retrieval_prefix():
    e = recording_embedder("BAAI/bge-small-en-v1.5")
    e.embed_query("refund handling")
    assert e._model.seen[0][0] == ["Represent this sentence for searching relevant passages: refund handling"]


def test_other_models_query_unchanged():
    e = recording_embedder("sentence-transformers/all-MiniLM-L6-v2")
    e.embed_query("refund handling")
    assert e._model.seen[0][0] == ["refund handling"]
