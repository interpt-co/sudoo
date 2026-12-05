"""Tests for sudoo.rag.chunker."""

from __future__ import annotations

import pytest

from sudoo.intelligence.module_parser import (
    FieldDef,
    ManifestData,
    MethodDef,
    ModuleInfo,
    ParameterDef,
)
from sudoo.intelligence.snapshot import ModelSnapshot, ModuleManifest, VersionSnapshot
from sudoo.rag.chunker import OdooChunker


@pytest.fixture
def chunker():
    return OdooChunker(version="18.0")


@pytest.fixture
def sample_model_snapshot():
    return ModelSnapshot(
        name="account.move",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
            "amount_total": FieldDef(
                name="amount_total",
                field_type="Monetary",
                compute="_compute_amount",
                store=True,
            ),
            "state": FieldDef(
                name="state",
                field_type="Selection",
                selection_keys=["draft", "posted", "cancel"],
            ),
        },
        methods={
            "action_post": MethodDef(
                name="action_post",
                parameters=[ParameterDef(name="self")],
                decorators=[],
                source="def action_post(self):\n    self.state = 'posted'",
            ),
        },
        inherit_chain=["account.move"],
        inherits_map={},
        source_modules=["account"],
    )


@pytest.fixture
def sample_module_info():
    from pathlib import Path

    return ModuleInfo(
        name="account",
        path=Path("/odoo/addons/account"),
        manifest=ManifestData(
            name="Invoicing",
            version="18.0.1.0.0",
            depends=["base", "mail"],
            summary="Manage financial and analytic accounting",
            category="Accounting/Accounting",
        ),
        models={},
        views=[],
        security_rules=[],
        migration_scripts=[],
        controllers={},
        data_records=[],
    )


def test_chunk_model_snapshot(chunker, sample_model_snapshot):
    chunks = chunker.chunk_model_snapshot(sample_model_snapshot, module="account")
    assert len(chunks) > 0
    types = {c.chunk_type for c in chunks}
    assert "model_snapshot" in types
    assert all(c.version == "18.0" for c in chunks)
    assert all(c.module == "account" for c in chunks)


def test_chunk_model_produces_field_details(chunker, sample_model_snapshot):
    chunks = chunker.chunk_model_snapshot(sample_model_snapshot, module="account")
    field_chunks = [c for c in chunks if c.chunk_type == "field_detail"]
    assert len(field_chunks) >= 1
    contents = " ".join(c.content for c in field_chunks)
    assert "amount_total" in contents


def test_chunk_model_produces_method_chunks(chunker, sample_model_snapshot):
    chunks = chunker.chunk_model_snapshot(sample_model_snapshot, module="account")
    method_chunks = [c for c in chunks if c.chunk_type in ("method_source", "method_summary")]
    assert len(method_chunks) >= 1
    contents = " ".join(c.content for c in method_chunks)
    assert "action_post" in contents


def test_chunk_module_manifest(chunker, sample_module_info):
    chunks = chunker.chunk_module(sample_module_info)
    manifest_chunks = [c for c in chunks if c.chunk_type == "module_manifest"]
    assert len(manifest_chunks) == 1
    assert "Invoicing" in manifest_chunks[0].content
    assert "base" in manifest_chunks[0].content


def test_chunk_content_not_empty(chunker, sample_model_snapshot):
    chunks = chunker.chunk_model_snapshot(sample_model_snapshot, module="account")
    assert all(len(c.content) > 10 for c in chunks)


def test_chunk_version_snapshot(chunker, sample_model_snapshot):
    """Test chunking a full VersionSnapshot."""
    snapshot = VersionSnapshot(
        version="18.0",
        models={"account.move": sample_model_snapshot},
        views={},
        controllers={},
        data_records={},
        modules={
            "account": ModuleManifest(name="Invoicing", version="18.0.1.0.0", depends=["base"]),
        },
    )
    chunks = chunker.chunk_version_snapshot(snapshot)
    assert len(chunks) > 0
    # Should have at least model chunks + module manifest chunk
    types = {c.chunk_type for c in chunks}
    assert "model_snapshot" in types
    assert "module_manifest" in types
