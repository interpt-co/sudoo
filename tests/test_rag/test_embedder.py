"""Tests for sudoo.rag.embedder."""

from __future__ import annotations

import pytest

from sudoo.rag.embedder import OdooEmbedder


@pytest.fixture(scope="module")
def embedder():
    return OdooEmbedder()


def test_embed_single(embedder):
    vectors = embedder.embed(["Model account.move: journal entries"])
    assert len(vectors) == 1
    assert len(vectors[0]) == 768  # nomic-embed-text dimension


def test_embed_batch(embedder):
    texts = [
        "Field amount_total on account.move",
        "Method action_post on account.move",
        "View account_move_form inherits base form",
    ]
    vectors = embedder.embed(texts)
    assert len(vectors) == 3
    assert all(len(v) == 768 for v in vectors)


def test_embed_empty_list(embedder):
    vectors = embedder.embed([])
    assert vectors == []


def test_embed_deterministic(embedder):
    text = ["Model account.move: journal entries"]
    v1 = embedder.embed(text)
    v2 = embedder.embed(text)
    assert v1[0][:5] == v2[0][:5]  # same input → same output
