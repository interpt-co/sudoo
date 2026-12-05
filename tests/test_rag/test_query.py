"""Tests for sudoo.rag.query — QueryExpander and OdooRAGQuery."""

from __future__ import annotations

from sudoo.rag.query import QueryExpander


def test_expand_model_name():
    expander = QueryExpander()
    queries = expander.expand("account.move")
    assert "account.move" in queries
    assert any("account_move" in q for q in queries)


def test_expand_common_name():
    expander = QueryExpander()
    queries = expander.expand("invoice")
    assert "invoice" in queries
    assert any("account.move" in q for q in queries)


def test_expand_purchase_order():
    expander = QueryExpander()
    queries = expander.expand("purchase order")
    assert any("purchase.order" in q for q in queries)


def test_expand_abbreviation():
    expander = QueryExpander()
    queries = expander.expand("SO")
    assert any("sale.order" in q for q in queries)


def test_expand_no_duplicates():
    expander = QueryExpander()
    queries = expander.expand("account.move invoice")
    assert len(queries) == len(set(queries))


def test_expand_unknown_term():
    expander = QueryExpander()
    queries = expander.expand("some random thing")
    assert "some random thing" in queries
    assert len(queries) >= 1
