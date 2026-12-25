"""Warnings and guide topics: only what belongs to the question, and every topic of the README."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sudoo.knowledge.playbooks import TOPIC_PLAYBOOKS, get_matching_gotchas, render_guide, resolve_topic


def _ids(version: str = "19.0", **about) -> set[str]:
    return {rule.id for rule in get_matching_gotchas(version, limit=20, **about)}


@pytest.mark.parametrize(
    "query",
    [
        "report vendor form",
        "standard",
        "categories",
        # Models with a keyword in their name.
        "product.supplierinfo",
        "loyalty.card",
        "ir.model.fields",
        "mail.alias.domain",
        "account.report.expression",
        "account.tax.group",
        "helpdesk.create.fsm.task",
        # A field that the rule knows from another model, and a method with the name of a keyword.
        "res.partner.category_id",
        "account.move.line.tax_ids",
        "res.partner.search",
        # User groups are not about grouping records.
        "security groups",
    ],
)
def test_a_warning_needs_a_word_that_means_the_same(query):
    assert not _ids(query=query)


@pytest.mark.parametrize(
    ("query", "warning"),
    [
        ("product.template.detailed_type", "orm_product_type_18"),
        ("product.detailed_type", "orm_product_type_18"),
        ("sale.order.line.tax_id", "orm_sale_order_line_19"),
        ("sale.order.line.product_uom", "orm_sale_order_line_19"),
        ("line.order_id.tax_id", "orm_sale_order_line_19"),
        ("picking.move_ids_without_package.quantity", "orm_stock_picking_move_ids_19"),
        ("ir.cron.numbercall", "cron_numbercall_removed_18"),
        ("ir.actions.report.groups_id", "sec_res_groups_privilege_19"),
        ("expression.AND", "orm_fields_domain_19_20"),
        ("odoo.osv.expression.OR", "orm_fields_domain_19_20"),
        ("fields.Domain", "orm_fields_domain_19_20"),
        ("Domain.AND", "orm_fields_domain_19_20"),
        ("models.Constraint", "orm_models_constraint_19"),
        ("Command.create", "orm_command_helpers"),
        ("self.read_group", "orm_private_read_group"),
        ("@api.model_create_multi", "orm_model_create_multi"),
        ("sale.order.create", "orm_model_create_multi"),
        ("FormController.prototype", "owl_patch_two_args"),
    ],
)
def test_a_warning_comes_with_its_word_in_a_dotted_name(query, warning):
    assert warning in _ids(query=query)


def test_a_warning_comes_with_its_word_or_model():
    assert "orm_fields_domain_19_20" in _ids(query="odoo.osv.expression")
    assert "orm_fields_domain_19_20" in _ids(query="combine a domain.")
    assert "orm_sale_order_line_19" in _ids(query="sale.order")
    assert "orm_sale_order_line_19" in _ids(query="//field[@name='order_line']/list/field[@name='tax_id']")
    assert "orm_stock_picking_move_ids_19" in _ids(query="stock.view_picking_form")
    assert "perf_no_nplus1" in _ids(query="avoid N+1")


@pytest.mark.parametrize(
    ("query", "warning"),
    [
        ("sql constraints", "orm_models_constraint_19"),
        ("sql_constraints", "orm_models_constraint_19"),
        ("migrate the SQL constraints", "orm_models_constraint_19"),
        ("how do I write domains", "orm_fields_domain_19_20"),
        ("widgets", "owl_field_registry_descriptor"),
        ("OWL patches", "owl_patch_two_args"),
        ("controllers and routes", "ctrl_jsonrpc_19"),
        ("aggregates", "orm_private_read_group"),
    ],
)
def test_a_warning_comes_with_the_plural_of_its_word(query, warning):
    assert warning in _ids(query=query)


def test_a_topic_is_known_in_the_singular_and_the_plural():
    for word, topic in (("crons", "cron"), ("domains", "orm"), ("Widgets", "owl"), ("controller", "controllers")):
        assert resolve_topic(word) == topic
    assert resolve_topic("sql constraints") == "sql constraints"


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
