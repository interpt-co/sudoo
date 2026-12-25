"""What every kind of view change does to a screen, as described in Odoo's documentation."""

from __future__ import annotations

import pytest
from lxml import etree

from sudoo.intelligence.view_inheritance import apply_changes, find_nodes, format_arch, parse_arch


def _apply(base: str, *changes: str) -> str:
    root = parse_arch(base)
    for change in changes:
        root, problems = apply_changes(root, parse_arch(f'<field name="arch" type="xml">{change}</field>'))
        assert problems == []
    return "".join(line.strip() for line in format_arch(root).splitlines())


@pytest.mark.parametrize(
    ("base", "change", "expected"),
    [
        # Several changes next to each other need no <data> around them.
        (
            "<form><field name='a'/></form>",
            "<field name='a' position='after'><field name='b'/></field>"
            "<field name='b' position='after'><field name='c'/></field>",
            '<form><field name="a"/><field name="b"/><field name="c"/></form>',
        ),
        # A comment in front of the changes is not a change.
        (
            "<form><field name='a'/></form>",
            "<!-- why --><field name='a' position='before'><field name='b'/></field>",
            '<form><field name="b"/><field name="a"/></form>',
        ),
        # A tag is found by all its attributes, not only by its name.
        (
            "<form><setting id='x'/><setting id='y'/></form>",
            "<setting id='y' position='attributes'><attribute name='string'>Y</attribute></setting>",
            '<form><setting id="x"/><setting id="y" string="Y"/></form>',
        ),
        (
            "<form><group string='One'/><group string='Two'/></form>",
            "<group string='Two' position='inside'><field name='a'/></group>",
            '<form><group string="One"/><group string="Two"><field name="a"/></group></form>',
        ),
        # position="move" takes the element along instead of copying it.
        (
            "<form><field name='a'/><group><field name='b'/></group></form>",
            "<group position='inside'><field name='a' position='move'/></group>",
            '<form><group><field name="b"/><field name="a"/></group></form>',
        ),
        (
            "<form><field name='a'/><field name='b'/></form>",
            "<field name='a' position='before'><xpath expr=\"//field[@name='b']\" position='move'/></field>",
            '<form><field name="b"/><field name="a"/></form>',
        ),
        # $0 stands for the replaced element.
        (
            "<form><field name='a'/></form>",
            "<field name='a' position='replace'><div class='row'>$0</div></field>",
            '<form><div class="row"><field name="a"/></div></form>',
        ),
        ("<form><field name='a'/><field name='b'/></form>", "<field name='a' position='replace'/>", None),
        # The outermost element can be replaced as well, and a template keeps its name.
        (
            "<form><field name='a'/></form>",
            "<form position='replace'><form><sheet/></form></form>",
            "<form><sheet/></form>",
        ),
        (
            "<t t-name='m.a'><p/></t>",
            "<xpath expr='.' position='replace'><t><div/></t></xpath>",
            '<t t-name="m.a"><div/></t>',
        ),
        # mode="inner" replaces what is inside and can keep a part of it.
        (
            "<form><group id='g'><field name='a'/><field name='b'/></group></form>",
            "<xpath expr='//group' position='replace' mode='inner'><div/><field name='b' position='move'/></xpath>",
            '<form><group id="g"><div/><field name="b"/></group></form>',
        ),
        # Text counts in templates.
        (
            "<t><p>Hello <b>you</b> there</p></t>",
            "<xpath expr='//b' position='after'>, <i>friend</i>,</xpath>",
            "<t><p>Hello <b>you</b>, <i>friend</i>, there</p></t>",
        ),
        ("<t><p>Old</p></t>", "<xpath expr='//p' position='replace' mode='inner'>New</xpath>", "<t><p>New</p></t>"),
        # hasclass() is Odoo's own XPath function.
        (
            "<form><div class='a oe_button_box'/><div class='oe_button_boxes'/></form>",
            "<xpath expr=\"//div[hasclass('oe_button_box')]\" position='inside'><button/></xpath>",
            '<form><div class="a oe_button_box"><button/></div><div class="oe_button_boxes"/></form>',
        ),
    ],
)
def test_change(base: str, change: str, expected: str | None):
    assert _apply(base, change) == (expected or '<form><field name="b"/></form>')


@pytest.mark.parametrize(
    ("old", "attribute", "new"),
    [
        ("a b", '<attribute name="class" add="c" separator=" "/>', "a b c"),
        ("a b", '<attribute name="class" add="c" remove="a" separator=" "/>', "b c"),
        ("x,y", '<attribute name="class" remove="x"/>', "y"),
        ("a", '<attribute name="class">b</attribute>', "b"),
        ("a", '<attribute name="class"/>', None),
        ("a", '<attribute name="class" remove="a"/>', None),
    ],
)
def test_attribute_values(old: str, attribute: str, new: str | None):
    root = etree.fromstring(_apply(f"<p class='{old}'/>", f"<p position='attributes'>{attribute}</p>"))
    assert root.get("class") == new


@pytest.mark.parametrize(
    ("old", "attribute", "new"),
    [
        ("state == 'done'", 'add="not x" separator="or"', "(state == 'done') or (not x)"),
        ("", 'add="not x" separator=" and "', "not x"),
        ("a or b", 'remove="b" separator="or"', "a"),
        ("(a) or (b)", 'remove="a" separator="or"', "(b)"),
        ("(a)", 'remove="a" separator="or"', None),
    ],
)
def test_python_expressions(old: str, attribute: str, new: str | None):
    base = etree.Element("field", name="f", invisible=old)
    change = f'<field name="f" position="attributes"><attribute name="invisible" {attribute}/></field>'
    root, problems = apply_changes(base, parse_arch(change))
    assert problems == []
    assert root.get("invisible") == new


def test_older_versions_join_expressions_without_parentheses():
    change = '<field name="f" position="attributes"><attribute name="invisible" add="b" remove="x" separator=" or "/></field>'
    for version, expected in (("16.0", "a or b"), ("17.0", "a or b"), ("18.0", "(a) or (b)"), ("20.0", "(a) or (b)")):
        root, problems = apply_changes(
            etree.Element("field", name="f", invisible="x or a"), parse_arch(change), version
        )
        assert problems == []
        assert root.get("invisible") == expected


@pytest.mark.parametrize("position", ["inside", "before", "after", "replace", "replace' mode='inner"])
def test_a_change_that_moves_a_missing_element_leaves_the_screen_as_it_was(position: str):
    root = parse_arch("<form><group><field name='a'/></group><field name='b'/></form>")
    before = format_arch(root)
    moves = "<field name='x'/><field name='b' position='move'/><field name='missing' position='move'/>"
    change = f"<xpath expr='//group' position='{position}'>{moves}</xpath>"
    root, problems = apply_changes(root, parse_arch(change))
    assert len(problems) == 1
    assert '<field name="missing" position="move">' in problems[0]
    assert format_arch(root) == before


@pytest.mark.parametrize(
    "change",
    [
        "<field name='missing' position='after'><field name='x'/></field>",
        "<field name='a' position='attributes'><attribute name='name'>x</attribute><attribute>y</attribute></field>",
        "<xpath expr='//field[' position='after'><field name='x'/></xpath>",
        "<field name='a' position='somewhere'/>",
        "<form position='after'><field name='x'/></form>",
        "<form position='replace'/>",
    ],
)
def test_a_change_without_a_place_is_reported_and_the_next_one_still_applies(change: str):
    root = parse_arch("<form><field name='a'/></form>")
    good = "<field name='a' position='after'><field name='b'/></field>"
    root, problems = apply_changes(root, parse_arch(f"<data>{change}{good}</data>"))
    assert len(problems) == 1
    assert [f.get("name") for f in root.iter("field")] == ["a", "b"]


def test_a_reference_to_another_record_is_found_with_and_without_its_module():
    root = parse_arch('<form><button name="%(act_return)d"/><button name="%(sale.act)d"/></form>', "stock.view_form")
    assert [b.get("name") for b in root] == ["%(stock.act_return)d", "%(sale.act)d"]
    assert find_nodes(root, "//button[@name='%(stock.act_return)d']")
    assert find_nodes(root, "//button[@name=%(sale.act)d]")
    change = parse_arch('<button name="%(act)d" position="replace"/>', "sale.more")
    root, problems = apply_changes(root, change)
    assert problems == []
    assert len(root) == 1


def test_an_absolute_path_starts_at_the_view():
    root = parse_arch('<field name="arch" type="xml"><form><sheet/></form></field>')
    assert find_nodes(root, "/form/sheet")


def test_find_nodes_knows_hasclass_with_several_classes():
    root = etree.fromstring("<form><div class='a b'/><div class='a'/><div/></form>")
    assert len(find_nodes(root, "//div[hasclass('a')]")) == 2
    assert len(find_nodes(root, "//div[hasclass('a', 'b')]")) == 1
    assert find_nodes(root, "count(//div)") == []
