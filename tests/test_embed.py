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
