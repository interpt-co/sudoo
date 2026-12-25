"""Screens: what every kind of change does to one, and which changes belong to it, in the order of Odoo."""

from __future__ import annotations

from pathlib import Path

import pytest

from sudoo.intelligence.view_inheritance import apply_changes, find_nodes, format_arch, parse_arch
from tests.view_tree import Source, after, fields_of, view


def apply(base: str, change: str, version: str = "19.0") -> tuple[str, list[str]]:
    root, problems = apply_changes(parse_arch(base), parse_arch(f"<data>{change}</data>"), version)
    return "".join(line.strip() for line in format_arch(root).splitlines()), problems


@pytest.mark.parametrize(
    ("base", "change", "expected"),
    [
        # A comment in front of the changes is not a change, and a later one can build on an earlier one.
        (
            '<form><field name="a"/></form>',
            "<!-- why -->" + after("a", "b") + after("b", "c"),
            '<form><field name="a"/><field name="b"/><field name="c"/></form>',
        ),
        # A tag is found by all its attributes, not only by its name.
        (
            '<form><group string="One"/><group string="Two"/></form>',
            '<group string="Two" position="inside"><field name="a"/></group>',
            '<form><group string="One"/><group string="Two"><field name="a"/></group></form>',
        ),
        # position="move" takes the element along instead of copying it.
        (
            '<form><field name="a"/><field name="b"/></form>',
            '<field name="a" position="before"><xpath expr="//field[@name=\'b\']" position="move"/></field>',
            '<form><field name="b"/><field name="a"/></form>',
        ),
        # $0 stands for the replaced element.
        (
            '<form><field name="a"/></form>',
            '<field name="a" position="replace"><div class="row">$0</div></field>',
            '<form><div class="row"><field name="a"/></div></form>',
        ),
        ('<form><field name="a"/><b/></form>', '<field name="a" position="replace"/>', "<form><b/></form>"),
        # The outermost element can be replaced as well, and a template keeps its name.
        (
            '<t t-name="m.a"><p/></t>',
            '<xpath expr="." position="replace"><t><div/></t></xpath>',
            '<t t-name="m.a"><div/></t>',
        ),
        # mode="inner" replaces what is inside and can keep a part of it.
        (
            '<form><group id="g"><field name="a"/><field name="b"/></group></form>',
            '<xpath expr="//group" position="replace" mode="inner"><div/><field name="b" position="move"/></xpath>',
            '<form><group id="g"><div/><field name="b"/></group></form>',
        ),
        # Text counts in templates.
        (
            "<t><p>Hello <b>you</b> there</p></t>",
            '<xpath expr="//b" position="after">, <i>friend</i>,</xpath>',
            "<t><p>Hello <b>you</b>, <i>friend</i>, there</p></t>",
        ),
        # hasclass() is Odoo's own XPath function.
        (
            '<form><div class="a big"/><div class="bigger"/></form>',
            '<xpath expr="//div[hasclass(\'big\')]" position="inside"><b/></xpath>',
            '<form><div class="a big"><b/></div><div class="bigger"/></form>',
        ),
    ],
)
def test_a_change_does_what_odoo_does(base, change, expected):
    assert apply(base, change) == (expected, [])


@pytest.mark.parametrize(
    ("name", "old", "change", "new", "version"),
    [
        ("class", "a b", 'add="c" remove="a" separator=" "/>', "b c", "19.0"),
        ("class", "x,y", 'remove="x"/>', "y", "19.0"),
        ("class", "a", ">b</attribute>", "b", "19.0"),
        ("class", "a", "/>", None, "19.0"),
        ("invisible", "a == 1", 'add="b" separator="or"/>', "(a == 1) or (b)", "19.0"),
        ("invisible", "a == 1", 'add="b" separator=" or "/>', "a == 1 or b", "17.0"),
        ("invisible", "", 'add="b" separator=" and "/>', "b", "19.0"),
        ("invisible", "(a) or (b)", 'remove="a" separator="or"/>', "(b)", "19.0"),
    ],
)
def test_a_change_of_a_part_of_an_attribute(name, old, change, new, version):
    change = f'<p position="attributes"><attribute name="{name}" {change}</p>'
    arch, problems = apply(f'<p {name}="{old}"/>', change, version)
    assert (parse_arch(arch).get(name), problems) == (new, [])


@pytest.mark.parametrize(
    "change",
    [
        after("missing", "x"),
        '<field name="a" position="after"><field name="x"/><field name="missing" position="move"/></field>',
        '<field name="a" position="attributes"><attribute name="name">x</attribute><attribute>y</attribute></field>',
        '<xpath expr="//field[" position="after"><field name="x"/></xpath>',
        '<field name="a" position="somewhere"/>',
        '<form position="replace"/>',
    ],
)
def test_a_change_without_a_place_changes_nothing_and_the_next_one_still_applies(change):
    arch, problems = apply('<form><field name="a"/></form>', change + after("a", "b"))
    assert (arch, len(problems)) == ('<form><field name="a"/><field name="b"/></form>', 1)


def test_a_reference_to_another_record_is_found_with_and_without_its_module():
    root = parse_arch('<form><button name="%(act_return)d"/><button name="%(sale.act)d"/></form>', "stock.view_form")
    assert find_nodes(root, "//button[@name='%(stock.act_return)d']")
    root, problems = apply_changes(root, parse_arch('<button name="%(act)d" position="replace"/>', "sale.more"))
    assert (len(root), problems) == (1, [])


@pytest.fixture
def source(tmp_path: Path) -> Source:
    return Source.with_sales(tmp_path)


def test_a_separate_copy_does_not_change_the_original(source):
    primary = '<field name="mode">primary</field>'
    copy = view("simple", f'<header position="replace"/>{after("partner", "phone")}', "sale.order_form", primary)
    plain = f'<record id="plain" model="ir.ui.view"><field name="inherit_id" ref="sale.order_form"/>{primary}</record>'
    views = copy + view("simple_more", after("phone", "fax"), "simple") + plain
    source.module("project", ["sale"], {"views/v.xml": views})
    source.module("stock", ["sale"], {"views/v.xml": view("form_stock", after("date", "delivery"), "sale.order_form")})
    db = source.build()
    original = db.resolve_view("sale.order_form")
    assert fields_of(original) == ["partner", "date", "delivery"] and "<header>" in original["arch"]
    # The copy starts from the original with everybody's changes and adds its own.
    simple = db.resolve_view("project.simple_more")
    assert simple["xml_id"] == "project.simple" and "<header>" not in simple["arch"]
    assert fields_of(simple) == ["partner", "phone", "fax", "date", "delivery"]
    assert fields_of(db.resolve_view("project.plain")) == ["partner", "date", "delivery"]
    assert db.resolve_view("order")["xml_id"] == "sale.order_form"
    answer = source.ask("odoo_view", target="project.simple_more")
    assert "`project.simple_more` is a change to this screen" in answer
    answer = source.ask("odoo_view", target="sale.order_form")
    assert "**Separate screens based on this one**: `project.simple` [project]" in answer
    alone = db.resolve_view("order", installed=db.expand_installed_modules(["project"]))
    assert fields_of(alone) == ["partner", "date"]


def test_what_is_switched_off_or_not_loaded_is_not_applied(source):
    off = '<field name="active" eval="False"/>'
    files = {
        "views/a.xml": view("off", after("date", "never"), "sale.order_form", off)
        + view("later_off", after("date", "not_any_more"), "sale.order_form")
        + view("copy_off", after("date", "x"), "sale.order_form", f'<field name="mode">primary</field>{off}'),
        "views/b.xml": f'<record id="later_off" model="ir.ui.view">{off}</record>',
    }
    source.module("extra", ["sale"], files)
    leftover = source.root / "tree" / "odoo" / "addons" / "extra" / "views" / "old.xml"
    leftover.write_text(f"<odoo>{view('old', after('date', 'forgotten'), 'sale.order_form')}</odoo>")
    db = source.build()
    screen = db.resolve_view("order")
    assert (screen["xml_id"], fields_of(screen)) == ("sale.order_form", ["partner", "date"])
    assert db.get_view_row("extra.old") is None
    assert "**Switched off by default" in source.ask("odoo_view", target="order")
    assert "This whole screen is switched off" in source.ask("odoo_view", target="extra.copy_off")


def test_changes_come_in_the_order_of_odoo(source):
    # `first` puts a, then its own child puts b next to the anchor, and only then `second` puts c there.
    source.module("m1", ["sale"], {"views/v.xml": view("first", after("partner", "a"), "sale.order_form")})
    source.module("m2", ["m1"], {"views/v.xml": view("child", after("partner", "b"), "m1.first")})
    source.module("m3", ["m2"], {"views/v.xml": view("second", after("partner", "c"), "sale.order_form")})
    early = '<field name="priority" eval="1"/>'
    files = {  # not in alphabetical order: Odoo follows the manifest
        "views/z.xml": view("other", "<form/>", model="partner"),
        "views/a.xml": view("main", '<form><field name="a"/></form>', extra=early, model="partner")
        + view("late", after("a", "late"), "main", '<field name="priority" eval="20"/>', "partner"),
        "views/c.xml": view("c", after("a", "c"), "main", model="partner"),
        "views/b.xml": view("b", after("a", "b"), "main", model="partner"),
    }
    source.module("partner", ["base"], files)
    source.module(
        "gone", ["m3"], {"views/v.xml": view("v", '<field name="date" position="replace"/>', "sale.order_form")}
    )
    source.module("lost", ["gone"], {"views/v.xml": view("v", after("date", "x"), "sale.order_form")})
    db = source.build()
    screen = db.resolve_view("order")
    assert [v["xml_id"] for v in screen["chain"]][:4] == ["sale.order_form", "m1.first", "m2.child", "m3.second"]
    assert fields_of(screen) == ["partner", "c", "b", "a"]
    assert '`lost.v` <field name="date" position="after">' in source.ask("odoo_view", target="order")
    chain = [v["xml_id"] for v in db.resolve_view("partner")["chain"]]
    assert chain == ["partner.main", "partner.c", "partner.b", "partner.late"]


def test_a_template_with_its_changes_and_a_copy(source):
    invoice = '<template id="invoice"><div><span id="total"/></div></template>'
    source.module("account", ["base"], {"views/r.xml": invoice})
    change = '<template id="qr" inherit_id="account.invoice"><span position="after"><i/></span></template>'
    copy = '<template id="copy" inherit_id="account.invoice" primary="True"><span position="replace"/></template>'
    source.module("l10n", ["account"], {"views/r.xml": change + copy})
    db = source.build()
    arch = {name: "".join(db.resolve_view(name)["arch"].split()) for name in ("account.invoice", "l10n.copy")}
    assert arch["account.invoice"] == '<tt-name="account.invoice"><div><spanid="total"/><i/></div></t>'
    assert arch["l10n.copy"] == '<tt-name="l10n.copy"><div><i/></div></t>'


def test_list_and_tree_are_the_same_type(source):
    source.module("lists", ["sale"], {"views/v.xml": view("order_list", '<tree><field name="partner"/></tree>')})
    db = source.build("17.0")
    for view_type in ("list", "tree"):
        assert db.resolve_view("order", view_type=view_type)["xml_id"] == "lists.order_list"
    answer = source.ask("odoo_view", target="order", version="17.0", view_type="kanban")
    assert "`order` has no kanban view in Odoo 17.0" in answer and "- **form**: `sale.order_form`" in answer
