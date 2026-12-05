"""Tests for analyzer integration in chunker."""

from __future__ import annotations

from sudoo.intelligence.call_graph import CallGraphData, OrmCall
from sudoo.intelligence.data_flow import ComputeChain, DataFlowData
from sudoo.rag.chunker import OdooChunker


def test_chunk_call_graph():
    chunker = OdooChunker(version="18.0")
    data = CallGraphData(
        calls={"action_post": ["_check_balanced", "_compute_amount"]},
        orm_calls={"action_post": [OrmCall(model="res.partner", method="search")]},
        called_by={"_check_balanced": ["action_post"]},
        source_file="addons/account/models/account_move.py",
    )
    chunks = chunker.chunk_call_graph(data, module="account", model="account.move")
    assert len(chunks) > 0
    assert all(c.chunk_type == "call_graph" for c in chunks)
    content = " ".join(c.content for c in chunks)
    assert "action_post" in content
    assert "res.partner" in content


def test_chunk_data_flow():
    chunker = OdooChunker(version="18.0")
    data = DataFlowData(
        field_writes={"state": ["action_post", "action_draft"]},
        compute_chains={
            "amount_total": ComputeChain(
                field_name="amount_total",
                compute_method="_compute_amount",
                depends=["line_ids.price_subtotal"],
                stored=True,
            ),
        },
        onchange_triggers={"partner_id": ["_onchange_partner"]},
        source_file="addons/account/models/account_move.py",
    )
    chunks = chunker.chunk_data_flow(data, module="account", model="account.move")
    assert len(chunks) > 0
    assert all(c.chunk_type == "data_flow" for c in chunks)
    content = " ".join(c.content for c in chunks)
    assert "amount_total" in content
    assert "_compute_amount" in content
