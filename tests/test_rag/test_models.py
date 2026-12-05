"""Tests for sudoo.rag.models dataclasses."""

from __future__ import annotations

import pytest

from sudoo.rag.models import CHUNK_TYPES, Chunk, IndexStats, SearchResult, _generate_chunk_id


class TestGenerateChunkId:
    """Tests for the _generate_chunk_id helper."""

    def test_with_model(self):
        """ID includes module, model (dots replaced), chunk_type, and name."""
        chunk_id = _generate_chunk_id("sale", "sale.order", "field_detail", "partner_id")
        assert chunk_id == "sale__sale_order__field_detail__partner_id"

    def test_without_model(self):
        """ID skips model segment when model is None."""
        chunk_id = _generate_chunk_id("sale", None, "module_manifest", "sale")
        assert chunk_id == "sale__module_manifest__sale"

    def test_name_dots_replaced(self):
        """Dots in name are replaced with underscores."""
        chunk_id = _generate_chunk_id("base", "res.partner", "method_source", "res.partner.write")
        assert chunk_id == "base__res_partner__method_source__res_partner_write"


class TestChunk:
    """Tests for the Chunk dataclass."""

    def test_creation_with_explicit_id(self):
        """Chunk stores an explicitly provided id without overwriting it."""
        chunk = Chunk(
            version="17.0",
            module="sale",
            model="sale.order",
            chunk_type="field_detail",
            source_file="sale/models/sale_order.py",
            name="partner_id",
            content="Many2one field pointing to res.partner",
            id="custom_id",
        )
        assert chunk.id == "custom_id"
        assert chunk.version == "17.0"
        assert chunk.module == "sale"
        assert chunk.model == "sale.order"
        assert chunk.chunk_type == "field_detail"
        assert chunk.source_file == "sale/models/sale_order.py"
        assert chunk.name == "partner_id"
        assert chunk.content == "Many2one field pointing to res.partner"

    def test_auto_id_generation(self):
        """Chunk auto-generates its id via __post_init__ when id is not provided."""
        chunk = Chunk(
            version="17.0",
            module="sale",
            model="sale.order",
            chunk_type="field_detail",
            source_file="sale/models/sale_order.py",
            name="partner_id",
            content="Many2one field pointing to res.partner",
        )
        assert chunk.id == "sale__sale_order__field_detail__partner_id"

    def test_auto_id_generation_without_model(self):
        """Auto-generated id skips model segment when model=None."""
        chunk = Chunk(
            version="17.0",
            module="sale",
            model=None,
            chunk_type="module_manifest",
            source_file="sale/__manifest__.py",
            name="sale",
            content="Sale module manifest",
        )
        assert chunk.id == "sale__module_manifest__sale"

    def test_empty_id_string_triggers_auto_generation(self):
        """Passing id='' (the default) still triggers auto-generation."""
        chunk = Chunk(
            version="18.0",
            module="stock",
            model="stock.move",
            chunk_type="method_source",
            source_file="stock/models/stock_move.py",
            name="_action_done",
            content="def _action_done(self): ...",
            id="",
        )
        assert chunk.id != ""
        assert chunk.id == "stock__stock_move__method_source___action_done"


class TestChunkTypes:
    """Tests for the CHUNK_TYPES constant."""

    def test_chunk_types_list(self):
        """CHUNK_TYPES contains all expected type strings."""
        expected = [
            "model_snapshot",
            "field_detail",
            "method_source",
            "method_summary",
            "call_graph",
            "data_flow",
            "type_info",
            "view_structure",
            "module_manifest",
            "version_diff",
            "raw_code",
        ]
        assert expected == CHUNK_TYPES

    def test_chunk_types_non_empty(self):
        """CHUNK_TYPES is not empty."""
        assert len(CHUNK_TYPES) > 0


class TestSearchResult:
    """Tests for the SearchResult dataclass."""

    def test_creation(self):
        """SearchResult stores chunk and score."""
        chunk = Chunk(
            version="17.0",
            module="account",
            model="account.move",
            chunk_type="model_snapshot",
            source_file="account/models/account_move.py",
            name="account.move",
            content="Invoice model snapshot",
        )
        result = SearchResult(chunk=chunk, score=0.92)
        assert result.chunk is chunk
        assert result.score == pytest.approx(0.92)

    def test_score_zero(self):
        """SearchResult accepts a score of 0.0."""
        chunk = Chunk(
            version="17.0",
            module="base",
            model=None,
            chunk_type="raw_code",
            source_file="base/models/res_partner.py",
            name="raw",
            content="raw content",
        )
        result = SearchResult(chunk=chunk, score=0.0)
        assert result.score == 0.0

    def test_score_one(self):
        """SearchResult accepts a perfect score of 1.0."""
        chunk = Chunk(
            version="17.0",
            module="base",
            model=None,
            chunk_type="raw_code",
            source_file="base/models/res_partner.py",
            name="raw",
            content="raw content",
        )
        result = SearchResult(chunk=chunk, score=1.0)
        assert result.score == 1.0


class TestIndexStats:
    """Tests for the IndexStats dataclass."""

    def test_creation(self):
        """IndexStats stores all provided fields."""
        stats = IndexStats(
            version="17.0",
            num_chunks=1500,
            num_modules=12,
            num_models=80,
            last_indexed="2026-03-09T10:00:00Z",
        )
        assert stats.version == "17.0"
        assert stats.num_chunks == 1500
        assert stats.num_modules == 12
        assert stats.num_models == 80
        assert stats.last_indexed == "2026-03-09T10:00:00Z"

    def test_zero_counts(self):
        """IndexStats accepts zero counts for an empty index."""
        stats = IndexStats(
            version="18.0",
            num_chunks=0,
            num_modules=0,
            num_models=0,
            last_indexed="2026-03-09T12:00:00Z",
        )
        assert stats.num_chunks == 0
        assert stats.num_modules == 0
        assert stats.num_models == 0
