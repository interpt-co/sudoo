"""The answers an assistant gets from the odoo_* tools: right, nothing cut without saying so, nothing made up."""

from __future__ import annotations

import re
import shutil
import sqlite3
import textwrap
from pathlib import Path

import pytest

from tests.odoo_tree import make_revision_1, write_module
from tests.view_tree import Source, ask, view

QUESTIONS = [
    ("odoo_search", {"query": "order_form"}, ["`sale.view_order_form`"]),
    (
        "odoo_model",
        {"model": "sale.order"},
        ["- `opportunity_id`: **Many2one** (-> crm.lead) [sale_crm]", "message_ids", "`_name_uniq`", "unique(name)"],
    ),
    ("odoo_model", {"model": "sale.order", "filter_text": "partner"}, ["`partner_id`: **Many2one** (-> res.partner)"]),
    ("odoo_method", {"model": "sale.order", "method": "action_confirm"}, ["sale -> sale_crm. The last one is called"]),
    ("odoo_view", {"target": "sale.order"}, ['<field name="opportunity_id"/>', "`sale_crm.order_form_crm`"]),
    (
        "odoo_frontend",
        {"query": "badge"},
        ["`BadgePill`", "value", "category('fields').add('badge_pill'", "badge.xml:"],
    ),
    ("odoo_security", {"target": "sale_doc.document.type"}, ["group=`base.group_user` perms=`R`"]),
    ("odoo_security", {"target": "base.roles"}, ["(`res.groups.privilege`, 1)", "`base.roles`: **Roles**"]),
    (
        "odoo_artifacts",
        {"kind": "route", "query": "ping"},
        ["`/sale/ping` -> `Sale.ping(self)` (type=`jsonrpc`, auth=`user`"],
    ),
    ("odoo_artifacts", {"kind": "module", "module": "sale_crm"}, ["**Depends**: ['sale']"]),
    ("odoo_guide", {"topic": "views"}, ["Write `<list>`"]),
    (
        "odoo_diff",
        {"target": "sale.order.line", "from_version": "18.0", "to_version": "19.0"},
        ["`tax_id` is `tax_ids` now", "**Removed fields**: `tax_id`"],
    ),
]
NOT_THERE = [
    ("odoo_model", {"model": "helpdesk.ticket"}),
    ("odoo_model", {"model": "sale.order", "filter_text": "is_subscription"}),
    ("odoo_method", {"model": "helpdesk.ticket", "method": "action_close"}),
    ("odoo_view", {"target": "helpdesk.ticket_form"}),
    ("odoo_view", {"target": "sale.view_order_form", "xpath": "//field[@name='ticket_ids']"}),
    ("odoo_search", {"query": "helpdesk"}),
    ("odoo_security", {"target": "helpdesk.ticket"}),
    ("odoo_frontend", {"query": "helpdesk"}),
    ("odoo_artifacts", {"kind": "route", "query": "helpdesk"}),
    ("odoo_diff", {"target": "ir.old", "from_version": "18.0", "to_version": "19.0"}),
]


def test_each_tool_answers_and_says_what_community_data_cannot_know(odoo):
    """The data that downloads by itself has no Enterprise: missing there is not missing in Odoo."""
    folders = {edition: odoo("19.0", community_only=edition).path.parent for edition in (True, False)}
    for edition in folders:
        odoo("18.0", community_only=edition)
    for tool, arguments, parts in QUESTIONS:
        answer = ask(folders[True], tool, **arguments)
        assert [part for part in parts if part not in answer] == [], answer
        assert "covers Odoo Community only" not in answer
    for tool, arguments in NOT_THERE:
        assert "do not conclude that it was removed" in ask(folders[True], tool, **arguments), arguments
        assert "Community" not in ask(folders[False], tool, **arguments)


def test_the_module_check_says_what_it_compared_and_what_it_could_not(odoo, tmp_path):
    folder = odoo(community_only=True).path.parent
    module = write_module(tmp_path, "my_module", depends=["sale", "helpdesk"])
    answer = ask(folder, "odoo_check_module", module_path=str(module))
    assert "PASS (0 critical, 1 warnings)" in answer and "Compared with Odoo 19.0 Community: 0 view(s)" in answer
    assert "Not checked: everything that comes from `helpdesk`" in answer
    module = write_module(tmp_path, "wrong", {"views/v.xml": "<odoo>"}, depends=["sale"], data=["views/v.xml"])
    assert "FAIL (1 critical" in ask(folder, "odoo_check_module", module_path=str(module))


# Two versions with a big model, and two models that changed in every way that a comparison has to understand.
HEAD = "from odoo import fields, models\n"
STEPS = [f"        step_{n} = {n}  # {'x' * 60}" for n in range(300)]
POST = "\n".join(["    def _post(self, soft=True):", *STEPS, "        return self"])
BUTTONS = "\n".join(f"    def button_{n:03}(self): ...\n" for n in range(320))
MOVE = f"{HEAD}class Move(models.Model):\n    _name = 'account.move'\n    name = fields.Char()\n{POST}\n{BUTTONS}"
SHEET = "".join(f'<field name="extra_{n:03}" string="{"Label " * 8}"/>' for n in range(400))
FORM = f"<form><sheet>{SHEET}<group name='totals'><field name='amount'/></group></sheet></form>"
THREAD = """class Thread(models.AbstractModel):
    _name = 'talk.thread'
    mood = fields.Selection([('good', 'G')], compute='_compute_mood')
    def message_post(self): ...
"""
ITEM = {
    "18.0": """class Item(models.Model):
    _name = 'item'
    _inherit = ['talk.thread']
    method = fields.Selection([('standard', 'S'), ('fifo', 'F')])
    kind = fields.Selection([('goods', 'G'), ('service', 'S')])
    level = fields.Selection([('low', 'L')])
    line_ids = fields.One2many('item', 'parent_id', domain="[('a','=',1)]")
    total = fields.Float(compute='_compute_total')
    owner = fields.Char(related='parent_id.owner')
    mood = fields.Selection(selection_add=[('bad', 'B')], compute='_compute_mood')
    parent_id = fields.Many2one('item.category', required=True)
    def message_post(self): return super().message_post()
    def convert(self, qty, unit='x'): ...
class Category(models.Model):
    _name = 'item.category'
"""
    + "".join(
        f"class Old{n}(models.Model):\n    _inherit = 'item'\n    old_{n:03} = fields.Char()\n" for n in range(70)
    ),
    "19.0": """class Item(models.Model):
    _name = 'item'
    _inherit = ['talk.thread']
    method = fields.Selection([('standard', 'S')])
    kind = fields.Selection([('service', 'S'), ('goods', 'G')])
    level = fields.Selection([('low', 'L'), *LEVELS])
    line_ids = fields.One2many(comodel_name='item', inverse_name='parent_id', domain=[('a', '=', 1)])
    total = fields.Float(compute=lambda self: self._compute_total())
    owner = fields.Char(related='parent_id.owner')
    mood = fields.Selection(selection_add=[('bad', 'B'), ('calm', 'C')])
    parent_id = fields.Many2one('item', required=True)
    def convert(self, qty: float, unit: str = 'x') -> float: ...
""",
}
STOCK = {
    "18.0": "    kind = fields.Selection(selection_add=[('product', 'P')])\n",
    "19.0": """    method = fields.Selection(selection_add=[('fifo', 'F')])
    kind = fields.Selection(selection_add=[('combo', 'C')])
    owner = fields.Char(related=False, compute='_compute_owner')
""",
}


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("versions")
    for version in ("18.0", "19.0"):
        source = Source(root / version, root / "data")
        source.module("base", [])
        source.module("account", [], {"models/m.py": MOVE, "views/m.xml": view("form", FORM, model="account.move")})
        source.module("item", [], {"models/m.py": f"{HEAD}{THREAD}{ITEM[version]}"})
        stock = f"{HEAD}class Item(models.Model):\n    _inherit = 'item'\n{STOCK[version]}"
        source.module("item_stock", ["item"], {"models/m.py": stock})
        menus = "".join(f'<menuitem id="menu_{n}" name="M"/>' for n in range(45))
        source.module("menus", [], {"views/m.xml": menus})
        source.build(version, community_only=True).close()
    return root / "data"


def hits(answer: str) -> list[str]:
    return re.findall(r"^- \*\*\[\w+\]\*\* `([^`]+)`", answer, re.MULTILINE)


def all_parts(folder: Path, tool: str, **arguments) -> list[str]:
    first = ask(folder, tool, **arguments)
    count = int((re.search(r"\*\*Part 1 of (\d+)\*\*", first) or [0, 1])[1])
    return [first, *(ask(folder, tool, part=n, **arguments) for n in range(2, count + 1))]


def test_search_finds_a_name_by_any_part_of_it_and_says_what_its_limits_hide(odoo, data):
    folder = odoo(community_only=True).path.parent
    for query, first in {
        "view_order_form": "sale.view_order_form",
        "crm.view_order_form": "sale.view_order_form",  # the wrong module in front
        "group_user": "base.group_user",
        "confirm": "action_confirm",
        "sale order": "sale.order",
        "sale.order.partner_id": "partner_id",
        "ORDER_FORM": "sale.view_order_form",
        "sale.plan": "sale.plan",  # its file is not in `models`
    }.items():
        assert hits(ask(folder, "odoo_search", query=query))[0] == first, query
    # A method belongs to every module that defines or changes it.
    for module in ("sale", "sale_crm"):
        assert hits(ask(folder, "odoo_search", query="action_confirm", module=module)) == ["action_confirm"]
    answer = ask(folder, "odoo_search", query="crm.lead", module="sale")
    assert "Nothing matches within these limits. Without limits it finds:" in answer and hits(answer)[0] == "crm.lead"
    nothing = ask(folder, "odoo_search", query="no_such_name", module="stok")
    assert "has no module `stok`" in nothing and not hits(nothing)
    assert "odoo_search_source" not in nothing  # there is no source on this computer
    assert "Unknown kind 'views'" in ask(folder, "odoo_search", query="order", kind="views")
    many = ask(data, "odoo_search", query="button_", limit=5)
    assert len(hits(many)) == 5 and "there are more" in many


def test_a_long_answer_can_be_read_to_the_end(data):
    parts = all_parts(data, "odoo_method", model="account.move", method="_post")
    code = [block for part in parts for block in re.findall(r"```\w+\n(.*?)\n```", part, re.DOTALL)]
    assert len(parts) > 1 and "part=2" in parts[0] and "\n".join(code) == textwrap.dedent(POST)
    assert "there is no part 99" in ask(data, "odoo_method", model="account.move", method="_post", part=99)
    screen = "".join(all_parts(data, "odoo_view", target="account.form"))
    assert re.findall(r"extra_\d+", screen) == [f"extra_{n:03}" for n in range(400)]
    only = ask(data, "odoo_view", target="account.form", xpath="//group[@name='totals']")
    assert "form > sheet > group[@name='totals']" in only and '<field name="amount"/>' in only and "extra_" not in only

    assert "detail='methods'" in ask(data, "odoo_model", model="account.move")
    methods = "".join(all_parts(data, "odoo_model", model="account.move", detail="methods"))
    assert len(set(re.findall(r"`(button_\d+)\(", methods))) == 320
    menus = ask(data, "odoo_artifacts", kind="menu")
    assert menus.count("**[menu]**") == 20 and "a higher `limit` (at most 40)" in menus
    assert "there are more" not in ask(data, "odoo_artifacts", kind="menu", query="menu_44")


def compare(folder: Path, target: str, old: str = "18.0", new: str = "19.0", **arguments) -> str:
    return ask(folder, "odoo_diff", target=target, from_version=old, to_version=new, **arguments)


def test_the_comparison_names_every_real_change_and_no_other(data):
    answer = "".join(all_parts(data, "odoo_diff", target="item", from_version="18.0", to_version="19.0"))
    for line in (
        "- `parent_id`: linked model `item.category` -> `item`",
        "- `kind`: values removed `product`; values added `combo`",
        "- `total`: compute `_compute_total` -> `lambda self: self._compute_total()`",
        "- `owner`: related `parent_id.owner` -> `none`; compute `none` -> `_compute_owner`",
        "- `mood`: values added `calm`",
        "## Methods (0 removed, 0 added, 0 changed)",
        "**Still there, but only through `talk.thread` now**: `message_post`",
        "does not have the values of**: `level`",
    ):
        assert f"{line}\n" in f"{answer}\n", (line, answer)
    # The same in other words, or in another module than before.
    for same in ("`method`", "`line_ids`", "`convert`", "`level`: "):
        assert same not in answer
    assert set(re.findall(r"old_\d+", answer)) == {f"old_{n:03}" for n in range(70)}
    assert len(set(re.findall(r"old_\d+", compare(data, "item", filter_text="old_06")))) == 10


def test_the_comparison_says_that_a_name_is_gone_new_or_wrong(odoo, data):
    assert "The model `item.category` was removed or renamed" in compare(data, "item.category")
    assert "The model `item.category` is new" in compare(data, "item.category", "19.0", "18.0")
    unknown = compare(data, "itme")
    assert "in Odoo 18.0 and none in Odoo 19.0" in unknown and "`item`" in unknown and "0 removed" not in unknown
    for edition, gone in ((False, "removed or renamed**"), (True, "removed or renamed, or moved to Enterprise**")):
        odoo("18.0", community_only=edition)
        assert gone in compare(odoo(community_only=edition).path.parent, "ir.old")
    assert "**Removed (0)**: none" in compare(data, "account.form", kind="view")


def test_data_of_the_first_release_makes_no_change_up(data, tmp_path):
    """It does not hold the values of a field that a second module changes."""
    folder = shutil.copytree(data, tmp_path / "data")
    for file in folder.glob("*.sqlite"):
        with sqlite3.connect(file) as db:
            db.execute("UPDATE model_fields SET attrs_json = json_remove(attrs_json, '$.selection', '$.selection_add')")
        make_revision_1(file)
    answer = "".join(all_parts(folder, "odoo_diff", target="item", from_version="18.0", to_version="19.0"))
    assert "`kind`: " not in answer and "`method`: " not in answer and "sudoo snapshot pull 18.0" in answer
    assert "- `parent_id`: linked model `item.category` -> `item`\n" in answer


def test_the_access_rights_of_a_model_are_complete_and_only_its_own(tmp_path):
    source = Source(tmp_path)
    source.module("base", [])
    columns = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
    names = {"order": "Order", "order.line": "Line"}
    code = HEAD + "".join(f"class {cls}(models.Model):\n    _name = '{name}'\n" for name, cls in names.items())
    rows = [
        f"o{n},o,model_order,base.group_{n},1,1,0,0\nl{n},l,model_order_line,base.group_{n},1,0,0,0\n"
        for n in range(45)
    ]
    source.module("sale", ["base"], {"models/m.py": code, "security/ir.model.access.csv": columns + "".join(rows)})
    source.build().close()
    answer = "".join(all_parts(source.cache, "odoo_model", model="order", detail="security"))
    assert "45 ACLs" in answer and len(re.findall(r"`sale\.o\d+`", answer)) == 45 and "sale.l" not in answer
    own, similar = "".join(all_parts(source.cache, "odoo_security", target="order")).split("## Other models with")
    assert own.count("model=`order`") == 45 and "order.line" not in own
    assert "`order.line` (access rights: 45, record rules: 0)" in similar
