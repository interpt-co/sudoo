"""Tests for sudoo.rag.indexer."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from sudoo.intelligence.module_parser import FieldDef, MethodDef, ParameterDef
from sudoo.intelligence.snapshot import ModelSnapshot, ModuleManifest, VersionSnapshot
from sudoo.rag.indexer import OdooRAGIndexer


@pytest.fixture
def mock_snapshot():
    return VersionSnapshot(
        version="18.0",
        models={
            "account.move": ModelSnapshot(
                name="account.move",
                fields={
                    "name": FieldDef(name="name", field_type="Char"),
                    "amount_total": FieldDef(name="amount_total", field_type="Monetary", compute="_compute_amount"),
                },
                methods={
                    "action_post": MethodDef(
                        name="action_post",
                        parameters=[ParameterDef(name="self")],
                        source="def action_post(self): pass",
                    ),
                },
                inherit_chain=["account.move"],
                inherits_map={},
                source_modules=["account"],
            ),
        },
        views={},
        controllers={},
        data_records={},
        modules={
            "account": ModuleManifest(name="Invoicing", version="18.0.1.0.0", depends=["base"]),
        },
    )


def test_indexer_index_snapshot(tmp_path, mock_snapshot):
    indexer = OdooRAGIndexer(rag_base_path=tmp_path)
    with patch.object(indexer._embedder, "embed", return_value=[[0.1] * 768] * 100):
        stats = indexer.index_snapshot(mock_snapshot, version="18.0")
    assert stats.version == "18.0"
    assert stats.num_chunks > 0


def test_indexer_creates_version_db(tmp_path, mock_snapshot):
    indexer = OdooRAGIndexer(rag_base_path=tmp_path)
    with patch.object(indexer._embedder, "embed", return_value=[[0.1] * 768] * 100):
        indexer.index_snapshot(mock_snapshot, version="18.0")
    assert indexer._store.version_exists("18.0")
