"""Warnings and guide topics: only what belongs to the question, and every topic of the README."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sudoo.knowledge.playbooks import TOPIC_PLAYBOOKS, get_matching_gotchas, render_guide, resolve_topic


def _ids(version: str = "19.0", **about) -> set[str]:
    return {rule.id for rule in get_matching_gotchas(version, limit=20, **about)}


@pytest.mark.parametrize(
    "query", ["sale.order", "report vendor form", "standard", "product.supplierinfo", "categories"]
)
def test_a_warning_needs_a_whole_word(query):
    assert _ids(query=query) <= {"orm_sale_order_line_19"}


def test_a_warning_comes_with_its_word_or_model():
    assert "orm_fields_domain_19_20" in _ids(query="odoo.osv.expression")
    assert "orm_fields_domain_19_20" in _ids(query="combine a domain.")
    assert "orm_sale_order_line_19" in _ids(query="sale.order")
    assert "orm_sale_order_line_19" in _ids(query="//field[@name='order_line']/list/field[@name='tax_id']")
    assert "orm_stock_picking_move_ids_19" in _ids(query="stock.view_picking_form")
    assert "perf_no_nplus1" in _ids(query="avoid N+1")


def test_a_warning_about_another_model_is_left_out():
    about_move = _ids(models=["account.move"], topics=["orm"])
    assert "orm_model_create_multi" in about_move
    assert not about_move & {"orm_product_type_18", "orm_sale_order_line_19", "orm_stock_picking_move_ids_19"}
    assert "cron_numbercall_removed_18" in _ids(topics=["cron"])


def test_the_guide_knows_every_topic_that_the_readme_names():
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if "| `odoo_guide` |" in line)
    topics = re.findall(r"`(\w+)`", row)[1:]
    assert len(topics) >= 10
    # The last two were in the README of earlier releases.
    for topic in [*topics, "owl_js", "reports_mail_cron"]:
        assert resolve_topic(topic) in TOPIC_PLAYBOOKS, topic
        assert "Engineering Guide" in render_guide(topic, "19.0")
