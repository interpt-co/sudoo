"""Screens in the snapshots: which views belong together, in which order, and what the tools say about them."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.view_tree import Source, after, fields_of, view


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    return Source.with_sales(tmp_path)


def test_every_change_of_a_view_is_applied(source: Source):
    stock = view(
        "form_stock",
        f"<!-- two of them -->{after('partner', 'warehouse')}{after('date', 'delivery')}",
        "sale.order_form",
    )
    source.module("stock", ["sale"], {"views/v.xml": stock})
    db = source.build()
    resolved = db.resolve_view("sale.order_form")
    assert fields_of(resolved) == ["partner", "warehouse", "date", "delivery"]
    assert resolved["refused"] == []
    answer = source.ask("odoo_view", target="sale.order_form", version="19.0", xpath="//field[@name='delivery']")
    assert "**MATCHED (1 node(s))**" in answer


def test_a_separate_copy_does_not_change_the_original(source: Source):
    copy = view(
        "form_simple",
        f'<header position="replace"/>{after("partner", "phone")}',
        "sale.order_form",
        '<field name="mode">primary</field><field name="priority">99</field>',
    )
    source.module(
        "project", ["sale"], {"views/v.xml": copy + view("simple_more", after("phone", "fax"), "form_simple")}
    )
    source.module("stock", ["sale"], {"views/v.xml": view("form_stock", after("date", "delivery"), "sale.order_form")})
    db = source.build()

    original = db.resolve_view("sale.order_form")
    assert fields_of(original) == ["partner", "date", "delivery"]
    assert "<header>" in original["arch"]

    # The copy starts from the original with everybody's changes and adds its own.
    simple = db.resolve_view("project.form_simple")
    assert simple["xml_id"] == "project.form_simple"
    assert fields_of(simple) == ["partner", "phone", "fax", "date", "delivery"]
    assert "<header>" not in simple["arch"]
    assert db.resolve_view("project.simple_more")["xml_id"] == "project.form_simple"
    assert db.resolve_view("order")["xml_id"] == "sale.order_form"

    answer = source.ask("odoo_view", target="sale.order_form", version="19.0", xpath="//header/button")
    assert "MATCHED" in answer
    assert "**Separate screens based on this one**: `project.form_simple` [project]" in answer
    changed = source.ask("odoo_view", target="project.simple_more", version="19.0")
    assert "`project.simple_more` is a change to this screen" in changed


def test_a_copy_without_changes_of_its_own_is_a_screen_too(source: Source):
    parent = '<field name="inherit_id" ref="sale.order_form"/><field name="mode">primary</field>'
    source.module(
        "export",
        ["sale"],
        {
            "views/v.xml": f'<record id="copy" model="ir.ui.view"><field name="model">order.export</field>{parent}</record>'
            + view("copy_more", after("partner", "bank"), "copy", model="order.export")
            # A record of a module that is not in this source tree is not a view of its own.
            + '<record id="elsewhere.form" model="ir.ui.view"><field name="active" eval="False"/></record>'
        },
    )
    db = source.build()
    copy = db.resolve_view("order.export")
    assert copy["xml_id"] == "export.copy"
    assert fields_of(copy) == ["partner", "bank", "date"]
    assert copy["unreadable"] == [] and copy["refused"] == []
    assert copy["file_path"].endswith("export/views/v.xml")
    assert db.get_view_row("elsewhere.form") is None
    assert "**Not included" not in source.ask("odoo_view", target="export.copy_more", version="19.0")


def test_a_file_that_the_manifest_does_not_list_is_not_loaded(source: Source):
    source.module("stock", ["sale"], {"views/v.xml": view("form_stock", after("date", "delivery"), "sale.order_form")})
    leftover = source.root / "tree" / "odoo" / "addons" / "stock" / "views" / "old.xml"
    leftover.write_text(f"<odoo>{view('old', after('date', 'never'), 'sale.order_form')}</odoo>")
    db = source.build()
    assert fields_of(db.resolve_view("sale.order_form")) == ["partner", "date", "delivery"]
    assert db.get_view_row("stock.old") is None


def test_expressions_look_as_in_the_version_that_is_asked_for(source: Source):
    base = view("partner_form", """<form><field name="abn" invisible="country != 'AU'"/></form>""", model="partner")
    change = """<field name="abn" position="attributes">
        <attribute name="invisible" add="country != 'NZ'" separator=" and "/></field>"""
    source.module("l10n", ["base"], {"views/v.xml": base + view("more", change, "partner_form", model="partner")})
    arch = {version: source.build(version).resolve_view("partner")["arch"] for version in ("17.0", "19.0")}
    assert "invisible=\"country != 'AU' and country != 'NZ'\"" in arch["17.0"]
    assert "invisible=\"(country != 'AU') and (country != 'NZ')\"" in arch["19.0"]


def test_views_that_are_switched_off_are_not_applied(source: Source):
    off = '<field name="active" eval="False"/>'
    source.module(
        "extra",
        ["sale"],
        {
            "views/a.xml": view("off", after("date", "never"), "sale.order_form", off)
            + view("later_off", after("date", "not_any_more"), "sale.order_form"),
            "views/b.xml": f'<record id="later_off" model="ir.ui.view">{off}</record>'
            '<template id="page"><p/></template>'
            '<template id="page_off" inherit_id="page" active="False"><p position="after"><b/></p></template>',
        },
    )
    db = source.build()
    resolved = db.resolve_view("sale.order_form")
    assert fields_of(resolved) == ["partner", "date"]
    assert [v["xml_id"] for v in resolved["switched_off"]] == ["extra.off", "extra.later_off"]
    assert "<b/>" not in db.resolve_view("extra.page")["arch"]
    assert "**Switched off by default" in source.ask("odoo_view", target="order", version="19.0")


def test_a_copy_that_is_switched_off_is_not_the_default(source: Source):
    extra = '<field name="mode">primary</field><field name="active" eval="False"/><field name="priority">1</field>'
    source.module("extra", ["sale"], {"views/v.xml": view("off", after("date", "x"), "sale.order_form", extra)})
    source.build()
    assert "# Resolved View `sale.order_form`" in source.ask("odoo_view", target="order", version="19.0")
    answer = source.ask("odoo_view", target="extra.off", version="19.0", xpath="//field[@name='x']")
    assert "This whole screen is switched off by default." in answer
    assert "**MATCHED" in answer


def test_a_screen_can_be_limited_to_the_installed_modules(source: Source):
    source.module("stock", ["sale"], {"views/v.xml": view("form_stock", after("date", "delivery"), "sale.order_form")})
    db = source.build()
    assert fields_of(db.resolve_view("order", installed=db.expand_installed_modules(["sale"]))) == ["partner", "date"]
    answer = source.ask("odoo_view", target="stock.form_stock", version="19.0", installed_modules=["base"])
    assert "needs a module that is not in installed_modules" in answer


def test_changes_to_templates_are_applied_however_long_the_template_is(source: Source):
    rows = "".join(f'<p class="row_{n}">{"text " * 20}</p>' for n in range(400))
    source.module(
        "account", ["base"], {"views/r.xml": f'<template id="invoice"><div>{rows}<span id="total"/></div></template>'}
    )
    change = '<xpath expr="//span[@id=\'total\']" position="after"><i t-field="o.qr"/></xpath>'
    copy = (
        '<template id="invoice_copy" inherit_id="account.invoice" primary="True"><span position="replace"/></template>'
    )
    source.module(
        "l10n",
        ["account"],
        {"views/r.xml": f'<template id="qr" inherit_id="account.invoice">{change}</template>{copy}'},
    )
    db = source.build()
    arch = db.resolve_view("account.invoice")["arch"]
    assert len(arch) > 25000
    assert arch.startswith('<t t-name="account.invoice">')
    assert db.test_xpath(arch, "//i[@t-field='o.qr']")["valid"]
    assert db.test_xpath(arch, "//span[@id='total']")["valid"]
    copied = db.resolve_view("l10n.invoice_copy")["arch"]
    assert 't-name="l10n.invoice_copy"' in copied
    assert db.test_xpath(copied, "//i")["valid"]
    assert not db.test_xpath(copied, "//span")["valid"]


def test_hasclass_works_in_the_xpath_test(source: Source):
    source.build()
    answer = source.ask("odoo_view", target="sale.order_form", version="19.0", xpath="//div[hasclass('oe_title')]")
    assert "**MATCHED (1 node(s))**" in answer


def test_changes_of_a_change_come_before_the_next_change(source: Source):
    # `first` puts a, then its own child puts b next to the anchor, and only then `second` puts c there.
    source.module("m1", ["sale"], {"views/v.xml": view("first", after("partner", "a"), "sale.order_form")})
    source.module("m2", ["m1"], {"views/v.xml": view("child", after("partner", "b"), "m1.first")})
    source.module("m3", ["m2"], {"views/v.xml": view("second", after("partner", "c"), "sale.order_form")})
    resolved = source.build().resolve_view("sale.order_form")
    assert [v["xml_id"] for v in resolved["chain"]] == ["sale.order_form", "m1.first", "m2.child", "m3.second"]
    assert fields_of(resolved) == ["partner", "c", "b", "a", "date"]


def test_priority_and_file_order_decide_as_in_odoo(source: Source):
    source.module(
        "partner",
        ["base"],
        {
            # Not in alphabetical order: Odoo follows the manifest.
            "views/z.xml": view("simple_form", '<form><field name="z"/></form>', model="partner"),
            "views/a.xml": view(
                "main_form",
                '<form><field name="a"/></form>',
                extra='<field name="priority" eval="1"/>',
                model="partner",
            )
            + view("late", after("a", "late"), "main_form", '<field name="priority" eval="20"/>', "partner"),
            "views/c.xml": view("c", after("a", "c"), "main_form", model="partner"),
            "views/b.xml": view("b", after("a", "b"), "main_form", model="partner"),
        },
    )
    resolved = source.build().resolve_view("partner")
    assert resolved["xml_id"] == "partner.main_form"
    assert [v["xml_id"] for v in resolved["chain"]][1:] == ["partner.c", "partner.b", "partner.late"]


def test_a_change_without_a_place_is_named(source: Source):
    source.module(
        "gone", ["sale"], {"views/v.xml": view("v", '<field name="date" position="replace"/>', "sale.order_form")}
    )
    source.module("lost", ["gone"], {"views/v.xml": view("v", after("date", "x"), "sale.order_form")})
    source.build()
    answer = source.ask("odoo_view", target="sale.order_form", version="19.0")
    assert '`lost.v` <field name="date" position="after">' in answer


def test_the_module_check_accepts_anchors_of_every_change(source: Source, tmp_path: Path):
    stock = view("form_stock", after("partner", "warehouse") + after("date", "delivery"), "sale.order_form")
    source.module("stock", ["sale"], {"views/v.xml": stock})
    source.build().close()
    custom = Source(tmp_path / "custom")
    anchors = ["//field[@name='delivery']", "//div[hasclass('oe_title')]", "//header/button"]
    good = "".join(f'<xpath expr="{expr}" position="after"><field name="partner"/></xpath>' for expr in anchors)
    old = '<field name="date" position="after"><tree/></field>'
    custom.module("good", ["stock"], {"views/v.xml": view("good", f"<!-- three -->{good}", "sale.order_form")})
    custom.module("bad", ["stock"], {"views/v.xml": view("bad", good + old, "sale.order_form")})
    folder = custom.root / "tree" / "odoo" / "addons"
    answer = source.ask("odoo_check_module", module_path=str(folder / "good"), version="19.0")
    assert "3 change(s) to other views" in answer
    assert "finds nothing" not in answer
    # Old syntax is found in the last change too.
    assert "`<tree>`" in source.ask("odoo_check_module", module_path=str(folder / "bad"), version="19.0")


def test_list_and_tree_are_the_same_type(source: Source):
    source.module("lists", ["sale"], {"views/v.xml": view("order_list", '<tree><field name="partner"/></tree>')})
    db = source.build("17.0")
    assert db.resolve_view("order", view_type="list")["xml_id"] == "lists.order_list"
    assert db.resolve_view("order", view_type="tree")["xml_id"] == "lists.order_list"
    answer = source.ask("odoo_view", target="order", version="17.0", view_type="kanban")
    assert "`order` has no kanban view in Odoo 17.0" in answer
    assert "- **form**: `sale.order_form`" in answer
    assert "- **tree**: `lists.order_list`" in answer


def test_an_inherited_view_has_the_type_of_its_parent(source: Source):
    lines = '<field name="partner" position="after"><field name="lines"><form><field name="x"/></form></field></field>'
    kanban = view("cards", '<kanban><templates><t t-name="card"/><form/></templates></kanban>')
    source.module("m", ["sale"], {"views/v.xml": kanban + view("cards_more", lines, "cards")})
    db = source.build()
    assert {v["xml_id"]: v["view_type"] for v in db.find_views_for_model("order") if "cards" in v["xml_id"]} == {
        "m.cards": "kanban",
        "m.cards_more": "kanban",
    }
