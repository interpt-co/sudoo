"""The answers an assistant gets from the odoo_* lookup tools: nothing missed, nothing cut without saying so."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import textwrap
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

from sudoo.intelligence.v4_indexer import build_v4_snapshot
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.mcp.v2_tools import V4Registry, register_v2_tools
from sudoo.mcp.version_diff import compare_versions
from tests.test_snapshot_revisions import _make_revision_1
from tests.test_v4_mcp import _make_mini_odoo_tree

ACCESS_COLUMNS = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"


def _addon(vroot: Path, name: str, files: dict[str, str], depends: tuple[str, ...] = ("base",)) -> None:
    data = [path for path in files if path.startswith(("views/", "security/"))]
    manifest = json.dumps({"name": name, "version": "1.0", "depends": list(depends), "data": data})
    for path, content in {"__manifest__.py": manifest, **files}.items():
        file = vroot / "odoo" / "addons" / name / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")


def _view(xml_id: str, model: str, arch: str) -> str:
    return (
        f'<odoo><record id="{xml_id}" model="ir.ui.view"><field name="name">{xml_id}</field>'
        f'<field name="model">{model}</field><field name="arch" type="xml">{arch}</field></record></odoo>'
    )


LONG_METHOD = "\n".join(
    [
        "    def _post(self, soft=True):",
        *(f"        step_{n} = {n}  # {'x' * 60}" for n in range(300)),
        "        return self",
    ]
)
MANY_METHODS = "\n".join(f"    def button_{n:03}(self):\n        return {n}\n" for n in range(320))


def _uom(vroot: Path, fields: str, *, category: bool) -> None:
    models = f"from odoo import fields, models\n\nclass Uom(models.Model):\n    _name = 'uom.uom'\n{fields}"
    if category:
        models += "\nclass Category(models.Model):\n    _name = 'uom.category'\n    name = fields.Char()\n"
    views = {"views/category.xml": _view("category_form", "uom.uom", '<form><field name="name"/></form>')}
    _addon(vroot, "uom", {"models/uom.py": models, **(views if category else {})})


def _valuation(vroot: Path, product: str, added: str) -> None:
    """A model with values of its own and a module that adds some, as in Odoo's `product` and `stock_account`."""
    start = "from odoo import fields, models\n\n"
    models = f"{start}class Thread(models.AbstractModel):\n    _name = 'talk.thread'\n"
    models += "    mood = fields.Selection([('good', 'G')], compute='_compute_mood')\n"
    models += "    def message_post(self): ...\n\n"
    models += f"class Item(models.Model):\n    _name = 'item'\n    _inherit = ['talk.thread']\n{product}"
    _addon(vroot, "item", {"models/item.py": models})
    override = f"{start}class Item(models.Model):\n    _inherit = 'item'\n{added}"
    _addon(vroot, "item_stock", {"models/item.py": override}, ("item",))


@pytest.fixture(scope="module")
def odoo(tmp_path_factory) -> Path:
    """Two small Odoo versions (18.0 and 19.0) with their snapshots in `cache`."""
    root = tmp_path_factory.mktemp("odoo")
    vroot = _make_mini_odoo_tree(root, "19.0")
    menus = "".join(f'<menuitem id="menu_{n}" name="M"/>' for n in range(45))
    rows = "".join(f'<t t-name="Row{n}"/>' for n in range(12))
    _addon(
        vroot,
        "stock",
        {
            "models/stock.py": (
                "from odoo import fields, models\n\n"
                "class Picking(models.Model):\n    _name = 'stock.picking'\n    name = fields.Char()\n"
                "    def action_done(self):\n        return True\n\n"
                "class Groups(models.Model):\n    _name = 'res.groups'\n    name = fields.Char()\n"
            ),
            "views/picking.xml": _view("view_picking_form", "stock.picking", '<form><field name="name"/></form>'),
            "views/label.xml": '<odoo><template id="report_label"><div class="page"/></template></odoo>',
            "views/menu.xml": '<odoo><menuitem id="menu_stock_root" name="Inventory"/></odoo>',
            "views/menus.xml": f"<odoo>{menus}</odoo>",
            "static/src/item.js": 'registry.category("systray").add("stock.Counter", { Component: Counter });\n',
            "static/src/item.xml": f"<templates>{rows}</templates>",
        },
    )
    override = "class Picking(models.Model):\n    _inherit = 'stock.picking'\n    name = fields.Char(string='N')\n"
    override += "    def action_done(self):\n        return super().action_done()\n"
    for n in range(7):
        files = {"models/picking.py": f"from odoo import fields, models\n\n{override}"}
        _addon(vroot, f"delivery_{n}", files, ("stock",))
    fields = "".join(f'<field name="extra_{n:03}" string="{"Label " * 8}"/>' for n in range(400))
    _addon(
        vroot,
        "account",
        {
            "models/move.py": (
                "from odoo import fields, models\n\nclass Move(models.Model):\n    _name = 'account.move'\n"
                f"    name = fields.Char()\n\n{LONG_METHOD}\n\n{MANY_METHODS}"
            ),
            "views/move.xml": _view(
                "view_move_form",
                "account.move",
                f"<form><sheet>{fields}<group name='totals'><field name='amount'/><field name='name'/></group></sheet></form>",
            ),
        },
    )
    # More groups on the line than fit in one answer of before, and a model with an underscore in its name.
    lines = "".join(f"line_{n},line,sale.model_sale_order_line,base.group_{n},1,0,0,0\n" for n in range(60))
    orders = "".join(f"order_{n},order,sale.model_sale_order,base.group_{n},1,1,0,0\n" for n in range(45))
    _addon(
        vroot,
        "sale_groups",
        {
            "security/ir.model.access.csv": ACCESS_COLUMNS + lines + orders,
            "models/document.py": (
                "from odoo import models\n\nclass Type(models.Model):\n    _name = 'l10n_latam.document.type'\n"
            ),
        },
        ("sale",),
    )
    _uom(
        vroot,
        "    factor = fields.Float(compute='_compute_factor', store=True)\n"
        "    relative_id = fields.Many2one('uom.uom', required=True)\n"
        "    kind = fields.Selection([('a', 'A'), ('c', 'C')])\n"
        "    state = fields.Selection(selection='_get_states')\n"
        "    label = fields.Char()\n"
        "    def convert(self, qty: float, unit: str = 'x') -> float:\n        return qty\n",
        category=False,
    )
    # A module that only changes the label repeats nothing else of the field.
    override = "class Uom(models.Model):\n    _inherit = 'uom.uom'\n    relative_id = fields.Many2one(string='Other')\n"
    _addon(vroot, "uom_label", {"models/uom.py": f"from odoo import fields, models\n\n{override}"}, ("uom",))

    old = root / "18.0"
    _valuation(
        old,
        "    method = fields.Selection([('standard', 'S'), ('fifo', 'F'), ('average', 'A')])\n"
        "    kind = fields.Selection([('goods', 'G'), ('service', 'S')])\n"
        "    level = fields.Selection([('low', 'L')])\n"
        "    only_added = fields.Selection([('a', 'A')])\n"
        "    shown = fields.Selection([('a', 'A')])\n"
        "    line_ids = fields.One2many('item', 'parent_id', domain=\"[('a','=',1)]\")\n"
        "    total = fields.Float(compute='_compute_total')\n"
        "    owner = fields.Char(related='parent_id.owner')\n"
        "    mood = fields.Selection(selection_add=[('bad', 'B')], compute='_compute_mood')\n"
        "    display_name = fields.Char(compute='_compute_display_name')\n"
        "    def message_post(self):\n        return super().message_post()\n",
        "    kind = fields.Selection(selection_add=[('product', 'P')], ondelete={'product': 'cascade'})\n",
    )
    _valuation(
        vroot,
        "    method = fields.Selection([('standard', 'S'), ('average', 'A')])\n"
        "    kind = fields.Selection([('service', 'S'), ('goods', 'G')])\n"
        "    level = fields.Selection([('low', 'L'), *LEVELS])\n"
        "    only_added = fields.Selection(selection_add=[('b', 'B')])\n"
        "    shown = fields.Selection(related='parent_id.kind')\n"
        "    line_ids = fields.One2many(comodel_name='item', inverse_name='parent_id', domain=[('a', '=', 1)])\n"
        "    total = fields.Float(compute=lambda self: self._compute_total())\n"
        "    owner = fields.Char(related='parent_id.owner')\n"
        "    mood = fields.Selection(selection_add=[('bad', 'B'), ('calm', 'C')])\n"
        "    display_name = fields.Char(string='Item')\n",
        "    method = fields.Selection(selection_add=[('fifo', 'F'), ('average',)], ondelete={'fifo': 'set default'})\n"
        "    kind = fields.Selection(selection_add=[('combo', 'C')])\n"
        "    owner = fields.Char(related=False, compute='_compute_owner')\n",
    )
    _uom(
        old,
        "    factor = fields.Float()\n    relative_id = fields.Many2one('uom.category', required=True)\n"
        "    state = fields.Selection([('x', 'X')])\n"
        "    kind = fields.Selection([('a', 'A'), ('b', 'B')])\n    label = fields.Char()\n"
        + "".join(f"    old_{n:03} = fields.Char()\n" for n in range(70))
        + "    def convert(self, qty, unit='x'):\n        return qty\n",
        category=True,
    )
    for version in ("18.0", "19.0"):
        build_v4_snapshot(root / version, version, root / "cache" / f"{version}.sqlite", community_only=True)
    return root


@pytest.fixture
def ask(odoo, monkeypatch, tmp_path):
    """Call a tool as an assistant does. There is no Odoo source on this computer unless a test sets it."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ODOO_SOURCE_PATH", raising=False)
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    shutil.copytree(odoo / "cache", tmp_path / "cache")  # some tests change the data
    server = FastMCP("test")
    register_v2_tools(server, registry=V4Registry(cache_dir=tmp_path / "cache"))

    def call(tool: str, **arguments) -> str:
        return server._tool_manager.get_tool(tool).fn(**{"version": "19.0", **arguments})

    call.server = server
    return call


def _hits(answer: str) -> list[str]:
    return re.findall(r"^- \*\*\[\w+\]\*\* `([^`]+)`", answer, re.MULTILINE)


def _all_parts(ask, tool: str, **arguments) -> list[str]:
    first = ask(tool, **arguments)
    count = int((re.search(r"\*\*Part 1 of (\d+)\*\*", first) or [0, 1])[1])
    return [first, *(ask(tool, part=n, **arguments) for n in range(2, count + 1))]


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("view_picking_form", "stock.view_picking_form"),
        ("sale.view_picking_form", "stock.view_picking_form"),  # the wrong module in front
        ("menu_stock_root", "stock.menu_stock_root"),
        ("group_user", "base.group_user"),
        ("picking", "stock.picking"),
        ("confirm", "action_confirm"),
        ("sale.order", "sale.order"),
        ("sale order", "sale.order"),
        ("sale.order.partner_id", "partner_id"),
        ("PICKING_FORM", "stock.view_picking_form"),
    ],
)
def test_search_finds_a_name_by_any_part_of_it(ask, query, first):
    assert _hits(ask("odoo_search", query=query))[0] == first


def test_every_example_in_the_search_description_finds_something(ask):
    description = ask.server._tool_manager.get_tool("odoo_search").description
    examples = re.findall(r"'([^']+)'", next(line for line in description.splitlines() if "query:" in line))
    assert len(examples) >= 4
    for example in examples:
        assert _hits(ask("odoo_search", query=example)), example


def test_search_says_when_there_is_more_and_takes_no_unknown_kind(ask):
    answer = ask("odoo_search", query="button_", limit=5)
    assert len(_hits(answer)) == 5
    assert "the first 5 hits" in answer and "there are more" in answer
    assert "there are more" not in ask("odoo_search", query="view_picking_form")
    assert "Unknown kind 'views'" in ask("odoo_search", query="view_picking_form", kind="views")


def test_a_search_in_a_module_finds_all_that_the_module_adds_to(ask):
    """A model, field or method belongs to every module that defines or changes it, not only to one of them."""
    for module in ("stock", *(f"delivery_{n}" for n in range(7))):
        assert _hits(ask("odoo_search", query="stock.picking", kind="model", module=module)) == ["stock.picking"]
        for name in ("action_done", "stock.picking.name"):
            answer = ask("odoo_search", query=name, module=module)
            assert _hits(answer) == [name.rpartition(".")[2]], (name, module)
            assert f"[{module}]" in answer and f"/{module}/models/" in answer
    assert "[stock, delivery_0, delivery_1, delivery_2, delivery_3 and 3 more]" in ask(
        "odoo_search", query="stock.picking", kind="model"
    )


def test_a_search_says_when_a_name_exists_outside_its_limits(ask):
    for limits in ({"module": "sale"}, {"kind": "menu"}, {"kind": "method", "module": "account"}):
        answer = ask("odoo_search", query="stock.picking", **limits)
        assert "Nothing matches within these limits. Without limits it finds:" in answer, limits
        assert "No matches found" not in answer and _hits(answer)[0] == "stock.picking"
    assert "19.0 has no module `stok`. It holds Odoo Community only." in ask("odoo_search", query="name", module="stok")
    nothing = ask("odoo_search", query="no_such_name", module="stock")
    assert "No matches found. Every word" in nothing and not _hits(nothing)


def test_answers_name_the_source_tools_only_where_they_work(ask, odoo, monkeypatch):
    nothing = {"query": "no_such_name"}
    for tool in ("odoo_search", "odoo_frontend"):
        assert "odoo_search_source" not in ask(tool, **nothing)
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(odoo))
    for tool in ("odoo_search", "odoo_frontend"):
        assert "odoo_search_source" in ask(tool, **nothing)
    ask.server._tool_manager.remove_tool("odoo_search_source")
    assert "odoo_search_source" not in ask("odoo_search", **nothing)


# ---------------------------------------------------------------------------
# Access rights
# ---------------------------------------------------------------------------


def test_a_model_shows_all_its_own_access_rights_and_no_others(ask):
    answer = "\n".join(_all_parts(ask, "odoo_model", model="sale.order", detail="security"))
    assert "46 ACLs, 1 record rules" in answer
    assert "sale_groups.order_44" in answer
    assert "sale_groups.line_" not in answer


def test_similar_models_stand_apart_in_the_security_answer(ask):
    answer = "\n".join(_all_parts(ask, "odoo_security", target="sale.order"))
    own, similar = answer.split("## Other models with `sale.order` in their name")
    assert own.count("model=`sale.order`") == 46
    assert "sale.order.line" not in own
    assert "`sale.order.line` (access rights: 60, record rules: 0)" in similar
    assert ask("odoo_security", target="group_7").count("group=`base.group_7`") == 2


def test_a_model_with_an_underscore_is_found_in_older_data(ask, tmp_path):
    with sqlite3.connect(tmp_path / "cache" / "19.0.sqlite") as db:
        row = ("old.access", "x", "l10n.latam.document.type", "", 1, 0, 0, 0, "sale_groups")
        db.execute("INSERT OR REPLACE INTO security_access VALUES (?,?,?,?,?,?,?,?,?)", row)
    assert "old.access" in ask("odoo_model", model="l10n_latam.document.type", detail="security")
    assert "old.access" in ask("odoo_security", target="l10n_latam.document.type")


# ---------------------------------------------------------------------------
# Long answers
# ---------------------------------------------------------------------------


def _code(parts: list[str]) -> str:
    return "\n".join(block for part in parts for block in re.findall(r"```\w+\n(.*?)\n```", part, re.DOTALL))


def test_a_long_method_can_be_read_to_the_end(ask):
    parts = _all_parts(ask, "odoo_method", model="account.move", method="_post")
    assert len(parts) > 1
    assert "part=2" in parts[0] and "part=" not in parts[-1]
    assert _code(parts) == textwrap.dedent(LONG_METHOD)
    assert all("odoo_read_source" not in part for part in parts)
    assert "there is no part 99" in ask("odoo_method", model="account.move", method="_post", part=99)


def test_a_long_screen_can_be_read_to_the_end_or_only_where_it_matters(ask):
    parts = _all_parts(ask, "odoo_view", target="account.view_move_form")
    assert len(parts) > 1
    assert re.findall(r"extra_\d+", _code(parts)) == [f"extra_{n:03}" for n in range(400)]
    assert all("odoo_read_source" not in part for part in parts)

    only = ask("odoo_view", target="account.view_move_form", xpath="//group[@name='totals']")
    assert "MATCHED (1 node(s))" in only
    assert '<field name="amount"/>' in only and "extra_001" not in only
    assert "form > sheet > group[@name='totals']" in only
    # Without a match the screen is needed to find the right place.
    assert "extra_001" in ask("odoo_view", target="account.view_move_form", xpath="//group[@name='nothing']")


def test_a_template_brings_no_warning_about_some_model(ask):
    answer = ask("odoo_view", target="stock.report_label")
    assert '<div class="page"/>' in answer and "Gotchas" in answer
    assert "move_ids_without_package" not in answer and "tax_ids" not in answer


def test_all_methods_of_a_big_model_are_listed(ask):
    summary = ask("odoo_model", model="account.move")
    assert "## Methods (25 of 321)" in summary and "detail='methods'" in summary
    answer = "\n".join(_all_parts(ask, "odoo_model", model="account.move", detail="methods"))
    assert set(re.findall(r"`(button_\d+)\(", answer)) == {f"button_{n:03}" for n in range(320)}
    assert "detail='methods'" not in answer


def test_a_list_says_when_there_is_more(ask):
    menus = ask("odoo_artifacts", kind="menu")
    assert "## Records (the first 20)" in menus and menus.count("**[menu]**") == 20
    assert "there are more" in menus and "a higher `limit` (at most 40)" in menus
    menus = ask("odoo_artifacts", kind="menu", limit=40)
    assert "there are more" in menus and "a higher `limit`" not in menus
    one = ask("odoo_artifacts", kind="menu", query="menu_stock_root")
    assert "## Records (1)" in one and "there are more" not in one
    assert "Nothing found" in ask("odoo_artifacts", kind="menu", query="no_such_menu")

    templates = ask("odoo_frontend", query="Row", kind="templates")
    assert "## Static QWeb XML Templates (12)" in templates and len(re.findall(r"`Row\d+`", templates)) == 12
    templates = ask("odoo_frontend", query="Row", kind="templates", limit=5)
    assert "(the first 5)" in templates and "there are more" in templates
    assert len(re.findall(r"`Row\d+`", templates)) == 5


def test_a_method_that_older_data_has_only_in_part_says_so(ask, odoo, monkeypatch, tmp_path):
    with sqlite3.connect(tmp_path / "cache" / "18.0.sqlite") as db:
        source = "def _old(self):\n    first = 1\n# ... (truncated; use odoo_read_source for full method)"
        values = ("uom.uom", "_old", "uom", "(self)", source, "odoo/addons/uom/models/uom.py", 40)
        db.execute(
            "INSERT OR REPLACE INTO model_methods(model_name, method_name, source_module, signature, source, "
            "file_path, line_no) VALUES (?,?,?,?,?,?,?)",
            values,
        )
    answer = ask("odoo_method", model="uom.uom", method="_old", version="18.0")
    assert "only this first part" in answer and "odoo_read_source" not in answer
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(odoo))
    answer = ask("odoo_method", model="uom.uom", method="_old", version="18.0")
    assert "`odoo_read_source('18.0', 'odoo/addons/uom/models/uom.py', 41)`" in answer


# ---------------------------------------------------------------------------
# Comparing versions
# ---------------------------------------------------------------------------


@pytest.fixture
def diff(ask):
    def call(target: str, **arguments) -> str:
        fn = ask.server._tool_manager.get_tool("odoo_diff").fn
        return fn(target=target, **{"from_version": "18.0", "to_version": "19.0", **arguments})

    return call


def test_the_comparison_says_that_a_model_is_gone_or_new(diff):
    assert "The model `uom.category` was removed or renamed" in diff("uom.category")
    assert "The model `uom.category` is new" in diff("uom.category", from_version="19.0", to_version="18.0")
    for kind in ("auto", "model"):
        answer = diff("uom.umo", kind=kind)
        assert "`uom.umo`** in Odoo 18.0 and none in Odoo 19.0" in answer
        assert "`uom.uom`" in answer
        assert "0 removed" not in answer
    assert "Unknown kind 'security'" in diff("uom.uom", kind="security")


def test_the_comparison_says_what_to_use_instead(diff):
    """From the change lists: the data alone only shows that a name is gone."""
    assert "The model uom.category is gone since 19.0. Use `relative_uom_id` on uom.uom" in diff("uom.category")
    assert "`category_id` is gone. Use `relative_uom_id` and `relative_factor`." in diff("uom.uom")
    assert "relative_uom_id" not in diff("uom.uom", filter_text="label").split("### ")[0]
    assert "What to use instead" not in diff("uom.uom", from_version="19.0", to_version="18.0")


def test_the_comparison_shows_what_changed_about_a_field(diff):
    answer = diff("uom.uom")
    assert "- `relative_id`: linked model `uom.category` -> `uom.uom`\n" in answer
    assert "- `factor`: compute `none` -> `_compute_factor`; readonly `no` -> `yes`\n" in answer
    assert "- `kind`: values removed `b`; values added `c`\n" in answer
    assert "`state`: " not in answer and "does not have the values of**: `state`\n" in answer
    assert "`label`" not in answer
    assert "`convert`" not in answer  # only type hints are new
    assert "Not compared" in answer


def test_the_comparison_counts_the_values_that_other_modules_add(diff, ask):
    answer = diff("item")
    assert "- `kind`: values removed `product`; values added `combo`\n" in answer
    assert "`method`" not in answer  # one module less has `fifo` and another one adds it
    fields = ask("odoo_model", model="item", detail="fields")
    assert "selection=['standard', 'average', 'fifo']" in fields
    assert "`shown`: **Selection** (related=parent_id.kind)" in fields


def test_code_in_a_field_is_compared_as_code(diff):
    answer = diff("item")
    assert "`line_ids`" not in answer  # the same domain and inverse field, written in another way
    assert "- `total`: compute `_compute_total` -> `lambda self: self._compute_total()`\n" in answer


def test_a_field_goes_on_from_what_the_parent_model_says(diff):
    answer = diff("item")
    assert "- `mood`: values added `calm`\n" in answer
    assert "`display_name`" not in answer


def test_values_that_the_data_does_not_have_are_no_change(diff, ask):
    answer = diff("item")
    assert "does not have the values of**: `level`, `only_added`" in answer
    assert "`level`: " not in answer and "`only_added`: " not in answer
    # The values of a field that shows another field are those of the other one.
    assert "- `shown`: related `none` -> `parent_id.kind`" in answer
    assert "selection=set by `[('low', 'L'), *LEVELS]`" in ask("odoo_model", model="item", filter_text="level")


def test_older_data_does_not_know_the_values_of_a_field_with_a_later_definition(diff, tmp_path):
    for version in ("18.0", "19.0"):
        with sqlite3.connect(tmp_path / "cache" / f"{version}.sqlite") as db:
            db.execute("UPDATE model_fields SET attrs_json = json_remove(attrs_json, '$.selection', '$.selection_add')")
            db.execute("UPDATE model_fields SET domain = '' WHERE domain LIKE '[(''a'', %'")
        _make_revision_1(tmp_path / "cache" / f"{version}.sqlite")
    answer = diff("item")
    assert "does not have the values of**: `kind`, `level`, `method`, `mood`, `only_added`" in answer
    assert "`kind`: " not in answer and "`method`: " not in answer and "`line_ids`" not in answer
    assert "sudoo snapshot pull 18.0" in answer and "sudoo snapshot pull 19.0" in answer
    assert "- `kind`: values removed `b`; values added `c`\n" in diff("uom.uom")


def test_older_data_does_not_know_whether_a_field_is_calculated_by_code(diff, tmp_path):
    with sqlite3.connect(tmp_path / "cache" / "19.0.sqlite") as db:
        db.execute(
            "UPDATE model_fields SET compute = '', attrs_json = json_remove(attrs_json, '$.compute') "
            "WHERE field_name = 'total'"
        )
        # The domain of a later definition was left out when it is a list.
        db.execute("UPDATE model_fields SET domain = 'old', attrs_json = '{}' WHERE field_name = 'line_ids'")
        db.execute(
            "INSERT INTO model_fields(model_name, field_name, source_module, load_rank, field_type) "
            "VALUES ('item', 'line_ids', 'item_stock', 999, 'One2many')"
        )
    _make_revision_1(tmp_path / "cache" / "19.0.sqlite")
    for versions in ({}, {"from_version": "19.0", "to_version": "18.0"}):
        answer = diff("item", **versions)
        assert "`total`: " not in answer and "does not have the compute of**: `total`\n" in answer
        assert "`line_ids`: " not in answer and "does not have every compute, domain" in answer
    # What the data does say is compared, and a field without a compute in the other version is not named.
    assert "- `factor`: compute `none` -> `_compute_factor`; readonly `no` -> `yes`\n" in diff("uom.uom")
    assert "compute of**" not in diff("uom.uom")


def test_a_later_definition_can_take_something_away(diff):
    assert "- `owner`: related `parent_id.owner` -> `none`; compute `none` -> `_compute_owner`\n" in diff("item")


def test_what_is_still_inherited_is_not_removed(diff):
    answer = diff("item")
    assert "## Methods (0 removed, 0 added, 0 changed)" in answer
    assert "**Still there, but only through `talk.thread` now**: `message_post`" in answer
    back = diff("item", from_version="19.0", to_version="18.0")
    assert "**There before through `talk.thread`, now also defined here**: `message_post`" in back


def test_the_comparison_leaves_nothing_out(diff):
    answer = diff("uom.uom")
    assert set(re.findall(r"old_\d+", answer)) == {f"old_{n:03}" for n in range(70)}
    # In lines that a long answer can be split between.
    assert answer.count("- **Removed fields**: ") == 2 and max(map(len, answer.splitlines())) < 1500
    filtered = diff("uom.uom", filter_text="old_06")
    assert len(set(re.findall(r"old_\d+", filtered))) == 10 and "relative_id" not in filtered


def test_the_comparison_says_when_only_one_side_has_enterprise(odoo, tmp_path):
    build_v4_snapshot(odoo / "18.0", "18.0", tmp_path / "18.0.sqlite")
    old, new = V4SnapshotDB(tmp_path / "18.0.sqlite"), V4SnapshotDB(odoo / "cache" / "19.0.sqlite")
    head, _ = compare_versions(old, new, "uom.category")
    assert "the data of Odoo 18.0 includes Enterprise and that of Odoo 19.0 does not" in head[1]
    assert "not alike" not in compare_versions(new, new, "uom.uom")[0][1]


def test_the_comparison_of_views_says_which_exist_and_what_is_gone(diff):
    assert "The view `uom.category_form` was removed or renamed" in diff("uom.category_form")
    assert "The view `sale.view_order_form` is new" in diff("sale.view_order_form")
    same = diff("sale.view_order_form", from_version="19.0", kind="view")
    assert "**Removed (0)**: none" in same
