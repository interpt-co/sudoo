"""The module check on small custom modules: what Odoo refuses must fail, what Odoo accepts must pass."""

from __future__ import annotations

from pathlib import Path

import pytest

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.v4_validator import check_custom_module
from sudoo.knowledge.playbooks import GOTCHA_RULES, changed_by
from tests.odoo_tree import make_revision_1, make_snapshot, odoo_file, page, view, write_module

HEADER = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
ACCESS = "security/ir.model.access.csv"


def xml(*records: str) -> dict[str, str]:
    return {"views/v.xml": odoo_file(*records)}


def model(body: str, base: str = "Model") -> str:
    lines = "\n".join(f"    {line}" for line in body.splitlines())
    return f"from odoo import api, fields, models\nclass Thing(models.{base}):\n{lines}\n"


def python(body: str) -> dict[str, str]:
    return {"models/a.py": model(body)}


def computed(depends: str, start: str = '_inherit = "sale.order"') -> dict[str, str]:
    """A model with a computed field that depends on the given names."""
    return python(
        f'{start}\nx = fields.Char(compute="_compute_x")\n@api.depends({depends})\ndef _compute_x(self): pass'
    )


def rights(*models: str, group: str = "") -> dict[str, str]:
    return {ACCESS: HEADER + "".join(f"a{n},a,{name},{group},1,1,1,1\n" for n, name in enumerate(models))}


def order_form(*changes: str, xml_id: str = "form") -> str:
    return view(xml_id, "".join(changes), inherit="sale.view_order_form")


def after(place: str, name: str = "name", **attributes: str) -> str:
    more = "".join(f' {key}="{value}"' for key, value in attributes.items())
    return f'<field name="{place}" position="after"><field name="{name}"{more}/></field>'


def record(xml_id: str, model: str, *names: str) -> str:
    fields = "".join(f'<field name="{name}">1</field>' for name in names)
    return f'<record id="{xml_id}" model="{model}">{fields}</record>'


CASES: list = []


def case(name: str, files: dict[str, str], *critical: str, warnings: tuple[str, ...] = (), **options) -> None:
    """One module. ``critical`` and ``warnings`` have a part of each message, and there must be no other one.

    ``tested`` says how much the check really compared, ``beside`` has the other custom modules of the folder, and
    everything else goes into the manifest.
    """
    CASES.append(pytest.param(files, critical, warnings, options, id=name))


# The official format of Odoo
PANEL = '<searchpanel><field name="partner_id" icon="group"/></searchpanel>'
SEARCH = '<search><field name="name"/><group{}><filter name="a"/></group>{}</search>'
case("search", xml(view("s", SEARCH.format("", PANEL))), tested={"rng_validated": 1})
case("search-old", xml(view("s", SEARCH.format(' string="Group By"', ""))), "in a bare `<group>`")
MORE = '<field name="name" position="after"><group string="More"><filter name="a"/></group></field>'
case("change-breaks-format", xml(view("s", MORE, inherit="sale.view_order_search")), "official format")
TREE = '<{0}><field name="name"/></{0}>'
case("tree-in-17", xml(view("l", TREE.format("tree"))), version="17.0", tested={"rng_validated": 1})
case("list-in-17", xml(view("l", TREE.format("list"))), "Write `<tree>`", version="17.0")
case("format-unknown", xml(view("s", "<search/>")), warnings=("was not checked",), without=("common.rng",))

# The place that a change points at
case("place", xml(order_form(after("partner_id"))), tested={"anchors_verified": 1})
case("place-gone", xml(order_form(after("partner_ref"))), '<field name="partner_ref" position="after">')
case("move", xml(order_form(after("partner_id", position="move"))), tested={"anchors_verified": 1})
case(
    "move-gone", xml(order_form(after("partner_id", "gone", position="move"))), '`<field name="gone" position="move">`'
)
COPY = record("copy", "ir.ui.view", "name").replace(
    "</record>",
    '<field name="model">sale.order</field><field name="inherit_id" ref="sale.view_order_form"/>'
    '<field name="mode">primary</field></record>',
)
case("copy", xml(COPY, view("change", after("partner_id"), inherit="copy")), tested={"anchors_verified": 1})
case("copy-gone", xml(COPY, view("change", after("gone"), inherit="copy")), "finds nothing in `sale.view_order_form`")
TEMPLATE = '<template id="t" inherit_id="{}"><xpath expr="{}" position="after"><p/></xpath></template>'
REPORT = TEMPLATE.format("sale.report_order", "//div[hasclass('page')]")
case("template", xml(REPORT), tested={"anchors_verified": 1})
case("template-gone", xml(TEMPLATE.format("sale.report_order", "//h1")), "finds nothing in `sale.report_order`")
FIRST = order_form(
    '<group position="after"><notebook/></group>',
    '<xpath expr="//notebook" position="inside"><page name="mine"/></xpath>',
)
SECOND = order_form('<page name="mine" position="inside"><field name="name"/></page>', xml_id="second")
case("own-change-first", xml(FIRST, SECOND), tested={"anchors_verified": 3})
case("own-change-later", xml(SECOND, FIRST), "finds nothing")
OPTION = TEMPLATE.format("website.option", "//b[@id='{}']")
case("option-off", xml(OPTION.format("extra")), depends=["website"], tested={"anchors_verified": 1})
OFF = "`website.option`, which is off by default"
case("option-off-gone", xml(OPTION.format("gone")), warnings=(OFF,), depends=["website"])
MINE = page("mine", "<t><h1>Mine</h1></t>") + TEMPLATE.format("mine_ir_ui_view", "//h1")
ON_WEB = {"depends": ["website"], "tested": {"anchors_verified": 2}}
case("web-page", xml(TEMPLATE.format("website.thanks_ir_ui_view", "//p"), MINE), **ON_WEB)
PAGE = TEMPLATE.format("website.home_page_ir_ui_view", "//p")
case("web-page-gone", xml(PAGE), "`website.home_page_ir_ui_view`, but it does not exist", depends=["website"])
PAGES = view("form", '<form><page name="info" string="Other Info" title="Other Info"/></form>')
BY_TEXT = '<xpath expr="//page[@{}=\'Other Info\']" position="inside"/>'
NAMED = "Use the name of the element: `//page[@name='info']`"
case("text-as-place", xml(PAGES, view("c", BY_TEXT.format("string"), inherit="form")), NAMED)
case(
    "text-as-place-16",
    xml(PAGES, view("c", BY_TEXT.format("title"), inherit="form")),
    "text of `title`",
    version="16.0",
)
OTHER = view("c", after("partner_id"), model="sale.order.line", inherit="sale.view_order_form")
case("other-model", xml(OTHER), '<field name="model">sale.order</field>', tested={"anchors_verified": 0})
case("no-model", xml(OTHER.replace('<field name="model">sale.order.line</field>', "")), "names no model")
OPENED = python("_inherit = 'sale.order'\ndef go(self): return self.env.ref('my_module.c')")
case("other-model-opened-by-id", {**xml(OTHER.replace('name="name"/>', 'name="tax_ids"/>')), **OPENED})
LEAD_COPY = view(
    "copy",
    '<xpath expr="//field[@name=\'order_line\']" position="replace"/>',
    model="crm.lead",
    inherit="sale.view_order_form",
    extra='<field name="mode">primary</field>',
)
case("other-model-in-a-copy", xml(LEAD_COPY), depends=["sale_crm"], tested={"anchors_verified": 1})
CREW = {**python('_name = "my.crew"\ncrew = fields.Char()'), **rights("model_my_crew")}
OWN = view("view_order_form", '<form><field name="crew"/></form>', model="my.crew")
CHANGE = view("change", after("crew", "crew"), model="my.crew", inherit="view_order_form")
case("own-view", {**CREW, **xml(OWN, CHANGE)})
case("own-view-gone", {**CREW, **xml(CHANGE)}, "this module has no such view")
LATE = {**CREW, "views/a.xml": odoo_file(CHANGE), **xml(OWN)}
case("own-view-late", LATE, "List 'views/v.xml' before 'views/a.xml'")

# Only what `depends` brings in is there
LEAD = {**computed('"opportunity_id"'), **xml(order_form(after("opportunity_id")))}
case("not-a-dependency", LEAD, *["Add 'sale_crm' to 'depends'"] * 2)
case("a-dependency", LEAD, depends=["sale_crm"], tested={"anchors_verified": 1})
SIGN = order_form('<button name="sign" position="after"><button name="x" type="object"/></button>')
case("place-taken-away-by-a-third", xml(SIGN), "Add 'sale_sign' to 'depends'")
case("mixin", computed('"rating_count"'), depends=["sale_rating"])
case("mixin-not-on-it", computed('"rating_count"'), "Add 'sale_rating' to 'depends'", depends=["sale", "rating"])
BY_ITSELF = "`sale_reminder`, which Odoo installs by itself"
case("installs-itself", computed('"reminder"'), warnings=(BY_ITSELF,))
PT = "`sale_pt`, which Odoo installs by itself only for a company in PT"
case("installs-itself-in-one-country", computed('"tax_code"'), warnings=(PT,))
HEAD = xml(order_form('<header position="inside"><button name="x" type="object"/></header>'))
case("remover-not-installed", HEAD)
case("remover-installed", HEAD, "finds nothing", depends=["sale_crm"])
VIEWS = xml(record("sale_crm.order_form_crm", "ir.ui.view", "priority"))
case("changes-a-record-of-another-module", VIEWS, "it comes from the Odoo module `sale_crm`")

# Names of fields and models
LINES = '<xpath expr="//field[@name=\'order_line\']/list/field" position="after"><field name="{}"/></xpath>'
GOOD = order_form(LINES.format("description"), after("name", "message_ids"), after("name", "create_date"))
case("fields-in-views", xml(GOOD), tested={"fields_verified": 3})
BAD = order_form(LINES.format("partner_id"), after("name", "colour"))
case("fields-in-views-gone", xml(BAD), "`partner_id` of `sale.order.line`", "`colour` of `sale.order`")
BY = view("s", """<search><filter name="a" context="{'group_by': 'shade'}"/></search>""")
case("field-to-group-by-gone", xml(BY), "`shade` of `sale.order`")
POINTS = """
from odoo import api, fields, models
class Item(models.Model):
    _name = "my.item"
    order_id = fields.Many2one("sale.order")
    shade = fields.Char()
class Order(models.Model):
    _inherit = "sale.order"
    order_line = fields.One2many({}"order_id")
    x = fields.Char(compute="_x")
    @api.depends("order_line.{}")
    def _x(self): pass
"""
ITEM = rights("model_my_item")
case("points-elsewhere", {**ITEM, "models/a.py": POINTS.format('"my.item", ', "shade")})
GONE = POINTS.format('"my.item", ', "description")
case("points-elsewhere-gone", {**ITEM, "models/a.py": GONE}, "`description` of `my.item`")
case("points-nobody-knows-where", {**ITEM, "models/a.py": POINTS.format("get_model(), ", "shade")})
LABEL = 'order_line = fields.One2many(string="Items")'
SHADE = computed('"order_line.shade"', f'_inherit = "sale.order"\n{LABEL}')
case("only-the-label-changes", SHADE, "`shade` of `sale.order.line`")
for number, (parents, wrong) in enumerate((("MIXINS", True), ("[*MIXINS]", True), ("find_mixins()", False))):
    code = computed('"rating_count", "colour"', f'_name = "my.a"\n_inherit = {parents}')["models/a.py"]
    files = {"models/a.py": f'MIXINS = ["mail.thread", "rating.mixin"]\n{code}', **rights("model_my_a")}
    case(f"parents-{number}", files, *["`colour` of `my.a`"][:wrong], depends=["mail", "rating"])
TWO = (
    '_inherit = "sale.order"\nx = fields.Char(compute="_x")\n@api.depends("{}")\n@api.depends("{}")\ndef _x(self): pass'
)
case("upper-of-two-decorators", python(TWO.format("colour", "name")), "`colour` of `sale.order`")
case("lower-of-two-decorators", python(TWO.format("name", "colour")))
UNUSED = '_inherit = "sale.order"\n@api.depends("colour")\ndef _old(self): pass'
case("computes-nothing", python(UNUSED), warnings=("`colour` of `sale.order`",))
LOOP = """
from odoo import fields, models
for name in ("a", "b"):
    class Exported(models.Model):
        _name = "my." + name
class Order(models.Model):
    _inherit = "sale.order"
    exported_id = fields.Many2one("my.b")
"""
case("models-in-a-loop", {"models/a.py": LOOP}, warnings=("cannot tell which model the class `Exported` changes",))


def renamed(name: str) -> dict[str, str]:
    """All places in which a module can name a field."""
    related = f'taxes = fields.Many2many(related="order_line.{name}")'
    hidden = f'<attribute name="invisible">not {name} and parent.name</attribute>'
    changes = order_form(
        f"<xpath expr=\"//field[@name='order_line']//field[@name='{name}']\"/>",
        f'<field name="{name}" position="after"/>',
        f'<xpath expr="//field[@name=\'order_line\']/*/field" position="attributes">{hidden}</xpath>',
    )
    action = f"""<record id="lines" model="ir.actions.act_window"><field name="res_model">sale.order.line</field>
    <field name="domain">[('{name}', '=', False), ('order_id.create_uid', '=', uid)]</field></record>"""
    return {
        **computed(f'"order_line.{name}"', f'_inherit = "sale.order"\n{related}'),
        "models/line.py": model(f'_inherit = "sale.order.line"\n_order = "{name}, id desc"'),
        **xml(changes, action),
    }


case("renamed-field", renamed("tax_id"), *["tax_ids"] * 7)
case("renamed-field-new-name", renamed("tax_ids"))
KNOWN = {
    **computed('"crew", "message_ids.body", "partner_id.name", "partner_id.colour", "write_date"'),
    "models/b.py": model('_inherit = "sale.order"\ncrew: str = fields.Char()'),
    "models/base.py": model('_inherit = "base"\ncolour = fields.Char()', "AbstractModel"),
    "models/c.py": model('_inherit = "res.users"\n@api.constrains("name")\ndef _check(self): pass'),
    "data/cron.xml": odoo_file(record("job", "ir.cron", "name")),
}
case("field-from-anywhere", KNOWN)
TYPE = xml(record("a", "sale_doc.document.type", "prefix", "code", "nr"))
case("value-that-create-takes", TYPE, "`nr` of `sale_doc.document.type`")
case("field-of-a-record-gone", xml(record("p", "res.partner", "name", "nickname")), "`nickname` of `res.partner`")
case("model-gone", python('_inherit = "sale.ordr"'), "`sale.ordr`: it does not exist in Odoo 19.0")
WIZARD = {"models/a.py": model('_name = "my.wizard"\n@api.constrains("wrong_id")\ndef a(self): pass', "TransientModel")}
case("wizard", {**WIZARD, **rights("model_my_wizard")}, "`wrong_id` of `my.wizard`")
OPENS = '<record id="c" model="ir.actions.act_window"><field name="res_model">crm.lead</field></record>'
UNKNOWN = {
    **python('_inherit = "sale.order"\nlead_id = fields.Many2one("crm.lead")'),
    "data/crm.lead.csv": "id,name\na,A\n",
}
NEEDS = ("The field `lead_id` points to", "Action `c` opens", "'data/crm.lead.csv' holds", '<record model="crm.lead">')
case("model-not-installed", {**UNKNOWN, **xml(OPENS, record("a", "crm.lead", "name"))}, *NEEDS)

# What the check cannot see is never called an error
UNSURE = {
    **computed('"is_subscription"'),
    "models/b.py": model('_inherit = "helpdesk.ticket"\nx = fields.Char()'),
    **xml(view("t", after("name"), model="helpdesk.ticket", inherit="helpdesk.ticket_form")),
}
SEEN = ("not part of Odoo 19.0 Community", *["cannot see `helpdesk`"] * 3)
case("enterprise-dependency", UNSURE, warnings=SEEN, depends=["sale", "helpdesk"], community_only=True)
ENTERPRISE = "If Odoo Enterprise adds it"
case("enterprise-not-named", computed('"is_subscription"'), ENTERPRISE, community_only=True)
DONE = python('_inherit = "sale.order"\ndef a(self):\n    self.env["stock.move.line"].create({"qty_done": 1})')
case("removed-field", DONE, "qty_done", community_only=True)
BARCODE = {"depends": ["sale", "stock_barcode"], "community_only": True}
case("removed-field-enterprise-has", DONE, warnings=("not part of Odoo 19.0 Community", "qty_done"), **BARCODE)
CREW_FILES = {
    "models/a.py": model('_inherit = "sale.order"\ncrew_id = fields.Many2one("res.partner")'),
    **xml(order_form('<header position="after"><page name="crew"/></header>')),
    "security/g.xml": odoo_file('<record id="group_crew" model="res.groups"/>'),
}
BESIDE = {"crew": (CREW_FILES, {"depends": ["sale"], "data": ["views/v.xml", "security/g.xml"]})}
USES_CREW = {
    **computed('"crew_id.name"'),
    **xml(order_form('<page name="crew" position="inside"><field name="name"/></page>')),
    **rights("sale.model_sale_order", group="crew.group_crew"),
}
case("beside", USES_CREW, depends=["crew"], beside=BESIDE)
case("beside-not-named", USES_CREW, *["Add 'crew' to 'depends'"] * 3, beside=BESIDE)
STUDIO = {
    **xml(order_form(after("x_studio_colour", "x_studio_size"))),
    **rights("sale.model_sale_order", group="studio_customization.group_a"),
}
case("studio", STUDIO, warnings=("Studio",) * 2)

# What changed between the versions of Odoo
case("module-renamed", {}, "'membership' in 'depends' is part of partnership since 19.0", depends=["membership"])
OWN_METHOD = (
    '_inherit = "sale.order"\ndef toggle_active(self):\n    """Not name_get()."""\ndef a(self): self.toggle_active()'
)
case("own-method-with-an-old-name", python(OWN_METHOD), version="20.0")
ONE = (
    '_inherit = "sale.order"\n{}def create(self, vals): return super().create({{**vals, "name": vals["name"].strip()}})'
)
case("create-one-record", python(ONE.format("")), "create", version="17.0")
case("create-api-model-18", python(ONE.format("@api.model\n")), warnings=("create",), version="18.0")
case("create-api-model-19", python(ONE.format("@api.model\n")), "create")
case("groups-in-records", xml(record("r", "ir.ui.menu", "groups_id")), "`group_ids`")
USERS = """_inherit = "sale.order"
boss_id = fields.Many2one("res.users", domain=[("groups_id", "!=", False)])
def users(self, someone):
    self.env["res.users"].sudo().search([("groups_id", "in", self.group_ids.ids)])
    self.env.user.write({"groups_id": []})
    self.mapped("boss_id.groups_id")
    self.env.user.group_ids = []
    someone.write({"groups_id": []})"""
case("groups-in-code", python(USERS), *["Use `group_ids`"] * 4, warnings=("groups_id",))
OWN_GROUPS = (
    '_inherit = "sale.order"\ngroups_id = fields.Many2many("res.groups")\ndef a(self, doc): return doc.groups_id'
)
case("groups-of-its-own", python(OWN_GROUPS))
LOOPED = '_inherit = "sale.order"\ndef go(self):\n    for order in self:\n        self.env["res.partner"].search([])'
case("search-for-every-record", python(LOOPED), warnings=("search",))
case("rule-in-20", xml(record("r", "ir.rule", "name")), "removed the model `ir.rule`", version="20.0")
BROKEN = {"static/src/x.xml": '<templates><t t-name="x"></templates>'}
case("broken-client-template", BROKEN, "static/src/x.xml", data=[])
OWL_2 = """import { Component, useState } from "@odoo/owl";
class Counter extends Component { static template = "mod.Counter";
    static props = {};
    setup() { this.state = useState({ count: 0 }); } }"""
OWL_2_XML = '<templates><t t-name="mod.Counter"><b t-out="state.count"/></t></templates>'
OWL_2_FILES = {"static/src/a.js": OWL_2, "static/src/a.xml": OWL_2_XML}
OLD_OWL = ("`useState`", "`static props`", "reads `state` without `this.`")
case("owl-2-in-20", OWL_2_FILES, *OLD_OWL, data=[], version="20.0")
case("owl-2-in-19", OWL_2_FILES, data=[])
OWL_3 = """import { Component, proxy, t, useProps } from "@odoo/owl";
import { useState } from "./my_store";
class Counter extends Component { static template = "mod.Counter"; props = useProps({ state: t.string() }); }"""
OWL_3_XML = """<templates><t t-name="mod.Counter">
    <t t-foreach="this.props.states" t-as="state" t-key="state.id"><b t-out="state.name"/></t>
</t><t t-name="mod.by_hand"><b t-out="state.name"/></t></templates>"""
case("owl-3-in-20", {"static/src/a.js": OWL_3, "static/src/a.xml": OWL_3_XML}, data=[], version="20.0")

# The manifest, the files and the access rights
FORGOTTEN = {**CREW, **xml(OWN), "static/src/x.xml": "<templates/>"}
NOT_LISTED = ("'views/v.xml' is not listed", "`my.crew` has no access rule")
case("not-in-the-manifest", FORGOTTEN, f"Add '{ACCESS}' to 'data'", warnings=NOT_LISTED, data=[])
case("static-file-in-data", {"static/src/a.xml": "<templates/>"}, "List it in 'assets' instead")
IN_STATIC = {"static/shapes/a.xml": odoo_file(record("p", "res.partner", "name", "nickname"))}
case("records-in-static", IN_STATIC, "`nickname` of `res.partner`")
case("data-file-missing", {}, "Manifest data file missing on disk", data=["views/gone.xml"])
MIGRATIONS = {
    "migrations/19.0.1.0/tools.py": "def rename(cr): pass\n",
    "migrations/19.0.1.0/pre-names.py": "def migrate(cr, version): pass\n",
}
case("migration-scripts", MIGRATIONS)
case("migration-that-never-runs", {"migrations/19.0.1.1/post-a.py": "def go(cr): pass\n"}, "Migration script missing")
NEW = {
    "models/a.py": model('_name = "library_book.loan"'),
    "models/b.py": model('_name = "my.wizard"', "TransientModel"),
    "models/c.py": model('_name = "my.mixin"', "AbstractModel"),
}
case("access-rights", {**NEW, **rights("model_library_book_loan")}, warnings=("`my.wizard` has no access rule",))
GROUP = {"security/groups.xml": odoo_file(record("group_boss", "res.groups", "name"))}
BOSS = rights("sale.model_sale_order", group="group_boss")
case("group-first", {**GROUP, **BOSS})
case("group-too-late", {**BOSS, **GROUP}, f"List 'security/groups.xml' before '{ACCESS}'")
NOTE = {"models/a.py": model('_name = "fleet.note"')}
ROW = "id,name,model_id,group_id/id,operation,domain\nnote,Note,fleet.note,{},crud,\n"
NO_RIGHTS = ("New model `fleet.note` has no access rule",)
case("access-20", {**NOTE, "security/ir.access.csv": ROW.format("base.group_user")}, version="20.0")
case("access-20-no-group", {**NOTE, "security/ir.access.csv": ROW.format("")}, warnings=NO_RIGHTS, version="20.0")


def check(db: V4SnapshotDB, folder: Path, files: dict[str, str], **manifest):
    """Write a module that depends on sale and check it. Data files are listed in the manifest by themselves."""
    data = [name for name in files if name.endswith((".xml", ".csv"))]
    return check_custom_module(
        write_module(folder, "my_module", files, **{"depends": ["sale"], "data": data, **manifest}), db
    )


def found(report, severity: str = "critical") -> list[str]:
    return [f"{f.file}:{f.line}: {f.message} {f.fix}" for f in report.findings if f.severity == severity]


@pytest.mark.parametrize(("files", "critical", "warnings", "options"), CASES)
def test_what_odoo_refuses_fails_and_what_it_accepts_passes(odoo, tmp_path, files, critical, warnings, options):
    snapshot = {key: options[key] for key in ("version", "without", "community_only") if key in options}
    manifest = {key: options[key] for key in ("depends", "data") if key in options}
    for name, (its_files, its_manifest) in options.get("beside", {}).items():
        write_module(tmp_path, name, its_files, **its_manifest)
    report = check(odoo(**snapshot), tmp_path, files, **manifest)
    for expected, messages in ((critical, found(report)), (warnings, found(report, "warning"))):
        assert len(messages) == len(expected), messages
        for part in expected:
            assert any(part in message for message in messages), (part, messages)
    assert {what: getattr(report, what) for what in options.get("tested", {})} == options.get("tested", {})


# Code that one version still takes and a later one does not, by the fact in the change lists it belongs to.
OLD_FORMS = {
    "orm_osv_removed_20": {"models/a.py": "from odoo.osv import expression\n"},
    "orm_read_group_20": python("def go(self): return self.read_group([], [], ['name'])"),
    "orm_models_constraint_19": python('_inherit = "sale.order"\n_sql_constraints = [("a", "unique(name)", "Twice")]'),
    "ctrl_jsonrpc_19": {
        "controllers/a.py": "from odoo import http\nclass A(http.Controller):\n    @http.route('/a', type='json')\n    def a(self): pass\n"
    },
    "views_list_not_tree_18": xml(view("v", TREE.format("tree"))),
    "views_inline_modifiers_17": xml(
        order_form('<sheet position="attributes"><attribute name="attrs">{}</attribute></sheet>')
    ),
    "views_kanban_card_19": xml(view("v", '<kanban><t t-name="kanban-box"/></kanban>')),
    "sec_ir_access_20": {ACCESS: "id,name,model_id/id,group_id/id\n"},
    "owl_patch_two_args": {"static/src/a.js": 'patch(Form.prototype, "my_module.form", {});'},
    "owl_field_registry_descriptor": {"static/src/a.js": 'registry.category("fields").add("x", MyField);'},
    "owl_rpc_user_18": {"static/src/a.js": 'this.rpc = useService("rpc");'},
    "orm_api_returns_19": python('_inherit = "sale.order"\n@api.returns("self")\ndef a(self): pass'),
    "orm_removed_methods_20": python('_inherit = "sale.order"\ndef a(self): self.toggle_active()'),
}


@pytest.mark.parametrize("fact", OLD_FORMS)
def test_an_old_form_is_reported_from_its_version_on_with_the_words_of_the_guide(odoo, tmp_path, fact):
    [advice] = [rule.do for rule in GOTCHA_RULES if rule.id == fact]
    since = next(version for version in range(16, 21) if changed_by(fact, float(version)))
    for version in range(max(since - 1, 16), since + 1):
        report = check(odoo(f"{version}.0"), tmp_path / str(version), OLD_FORMS[fact])
        assert len([f for f in report.findings if advice in f.fix]) == (version == since), version


@pytest.mark.parametrize("file", ["pay.py", "pay.cpython-312-x86_64-linux-gnu.so"])
def test_code_that_cannot_be_read_can_define_anything(odoo, tmp_path, file):
    pay = write_module(tmp_path, "pay", {"__init__.py": "from . import models\n"}, depends=["sale"])
    (pay / "models").mkdir()
    (pay / "models" / "__init__.py").write_text("from . import pay\n")
    (pay / "models" / file).write_text(
        "from pyarmor_runtime import __pyarmor__\n__pyarmor__(__name__, __file__, b'PY')\n"
    )
    report = check(odoo(), tmp_path, computed('"pay_key"'), depends=["pay"])
    assert (found(report), len(found(report, "warning"))) == ([], 1)
    assert report.unreadable_files == {"pay": [f"models/{file}"]}


def test_only_files_that_odoo_needs_must_be_imported(odoo, tmp_path):
    files = {
        **python('_inherit = "sale.order"\nx = fields.Char()'),
        "models/helper.py": "def helper(): return 1\n",
        "models/forgotten.py": model('_inherit = "sale.order"\ny = fields.Char()'),
        "controllers/shop.py": "class Shop(Portal):\n    @http.route()\n    def shop(self): pass\n",
        "scripts/fill.py": model('_inherit = "not.there"\nz = fields.Char()'),
    }
    path = write_module(tmp_path, "my_module", files, depends=["sale"])
    (path / "models" / "__init__.py").write_text("from .a import Thing\n", encoding="utf-8")
    (path / "__init__.py").write_text("from . import models\n", encoding="utf-8")
    messages = "".join(found(report := check_custom_module(path, odoo())))
    assert "models/__init__.py does not import: forgotten." in messages
    assert "__init__.py does not import 'controllers'" in messages and "helper" not in messages
    assert all(finding.file != "scripts/fill.py" for finding in report.findings)


def test_older_data_never_makes_a_missing_name_an_error(tmp_path):
    db = make_snapshot(tmp_path)
    db.close()
    make_revision_1(db.path)
    report = check(
        V4SnapshotDB(db.path), tmp_path, {**computed('"colour", "order_line.tax_id"'), **xml(order_form(after("gone")))}
    )
    assert ["tax_ids" in m for m in found(report)] == [True]  # known for certain, whatever the data says
    assert ["older edition" in m for m in found(report, "warning")] == [True] * 2
