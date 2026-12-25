"""What the index says about models: their real names, all their fields, wherever Odoo writes them."""

from __future__ import annotations

import pytest

from tests.odoo_tree import make_snapshot


@pytest.fixture(scope="module")
def odoo19(tmp_path_factory):
    db = make_snapshot(tmp_path_factory.mktemp("odoo19"))
    yield db
    db.close()


def test_both_ways_to_write_the_columns_of_an_access_file(odoo19):
    [access] = odoo19.query_security("mail.message")["acls"]
    assert (access["model_name"], access["group_xml_id"]) == ("mail.message", "base.group_user")


def test_model_with_an_underscore_keeps_its_name(odoo19):
    [access] = odoo19.query_security("sale_doc.document.type")["acls"]
    assert access["model_name"] == "sale_doc.document.type"
    [action] = odoo19.query_artifacts(model="sale_doc.document.type")
    assert action["xml_id"] == "sale.action_doc"


def test_model_outside_the_usual_folder(odoo19):
    assert odoo19.get_model("sale.plan")["source_modules"] == ["sale_plan"]


def test_field_with_a_type_annotation(odoo19):
    assert odoo19.get_model("res.partner")["fields"]["child_ids"]["comodel_name"] == "res.partner"


def test_field_that_delegates_counts_like_inherits(odoo19):
    assert odoo19.get_model("ir.cron")["inherits_map"] == {"ir.actions.server": "action_id"}


def test_module_that_makes_a_model_use_a_mixin(odoo19):
    assert odoo19.model_parents("sale.order") == [("mail.thread", "sale"), ("rating.mixin", "sale_rating")]


def test_view_that_odoo_creates_for_a_web_page(odoo19):
    view = odoo19.resolve_view("website.thanks_ir_ui_view")
    assert (view["view_type"], "Thank you" in view["arch"]) == ("qweb", True)
    # This page names a view that is written apart.
    assert odoo19.get_view("website.home_page_ir_ui_view") is None
