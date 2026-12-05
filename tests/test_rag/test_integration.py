"""Integration tests for the full RAG pipeline."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from sudoo.intelligence.module_parser import FieldDef, MethodDef, ParameterDef
from sudoo.intelligence.snapshot import ModelSnapshot, VersionSnapshot
from sudoo.rag.embedder import OdooEmbedder
from sudoo.rag.indexer import OdooRAGIndexer
from sudoo.rag.query import OdooRAGQuery
from sudoo.rag.store import OdooRAGStore


@pytest.fixture
def mock_snapshot():
    return VersionSnapshot(
        version="18.0",
        models={
            "account.move": ModelSnapshot(
                name="account.move",
                fields={
                    "name": FieldDef(name="name", field_type="Char", string="Number"),
                    "state": FieldDef(name="state", field_type="Selection", selection_keys=["draft", "posted"]),
                    "amount_total": FieldDef(
                        name="amount_total", field_type="Monetary", compute="_compute_amount", store=True
                    ),
                    "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                },
                methods={
                    "action_post": MethodDef(
                        name="action_post",
                        parameters=[ParameterDef(name="self")],
                        source="def action_post(self):\n    self.state = 'posted'",
                    ),
                },
                inherit_chain=["account.move"],
                inherits_map={},
                source_modules=["account"],
            ),
            "res.partner": ModelSnapshot(
                name="res.partner",
                fields={"name": FieldDef(name="name", field_type="Char")},
                methods={},
                inherit_chain=["res.partner"],
                inherits_map={},
                source_modules=["base"],
            ),
        },
        views={},
        controllers={},
        data_records={},
        modules={},
    )


def test_full_pipeline_with_mock_embeddings(tmp_path, mock_snapshot):
    """Test the full index → query pipeline using fake embeddings."""
    fake_embedder = MagicMock(spec=OdooEmbedder)
    call_count = {"n": 0}

    def fake_embed(texts, is_query=False):
        results = []
        for t in texts:
            call_count["n"] += 1
            vec = [0.0] * 768
            for i, c in enumerate(t[:768]):
                vec[i % 768] += ord(c) / 1000.0
            results.append(vec)
        return results

    fake_embedder.embed.side_effect = fake_embed
    fake_embedder.embed_query.side_effect = lambda q: fake_embed([q], is_query=True)[0]

    # Index
    indexer = OdooRAGIndexer(rag_base_path=tmp_path, embedder=fake_embedder)
    stats = indexer.index_snapshot(mock_snapshot, version="18.0")
    assert stats.num_chunks > 0

    # Query
    store = OdooRAGStore(base_path=tmp_path)
    query_engine = OdooRAGQuery(store=store, embedder=fake_embedder)
    results = query_engine.search("invoice posting", version="18.0", limit=5)
    assert len(results) > 0
    assert all(r.chunk.version == "18.0" for r in results)


def test_query_with_module_filter(tmp_path, mock_snapshot):
    """Test filtering by module."""
    fake_embedder = MagicMock(spec=OdooEmbedder)
    fake_embedder.embed.return_value = [[0.1] * 768] * 100
    fake_embedder.embed_query.return_value = [0.1] * 768

    indexer = OdooRAGIndexer(rag_base_path=tmp_path, embedder=fake_embedder)
    indexer.index_snapshot(mock_snapshot, version="18.0")

    store = OdooRAGStore(base_path=tmp_path)
    query_engine = OdooRAGQuery(store=store, embedder=fake_embedder)
    results = query_engine.search("partner", version="18.0", limit=10, module="base")
    assert all(r.chunk.module == "base" for r in results)
