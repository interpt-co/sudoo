"""Builds a very small Odoo source tree and custom modules for the tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from textwrap import dedent

from sudoo.intelligence.v4_indexer import build_v4_snapshot
from sudoo.intelligence.v4_store import V4SnapshotDB

_RNG = 'xmlns="http://relaxng.org/ns/structure/1.0"'

# As in Odoo: every view schema takes its field and filter definitions from common.rng.
_COMMON_RNG = f"""
<grammar {_RNG}>
  <define name="field"><element name="field"><attribute name="name"/>
    <optional><attribute name="string"/></optional></element></define>
  <define name="filter"><element name="filter"><attribute name="name"/>
    <optional><attribute name="string"/></optional><optional><attribute name="context"/></optional></element></define>
</grammar>"""

_SEARCH_RNG = f"""
<grammar {_RNG}>
  <include href="common.rng"/>
  <start><element name="search"><zeroOrMore><choice><ref name="field"/><ref name="filter"/>
    <element name="group"><zeroOrMore><ref name="filter"/></zeroOrMore></element></choice></zeroOrMore></element></start>
</grammar>"""

_LIST_RNG = f"""
<grammar {_RNG}>
  <include href="common.rng"/>
  <start><element name="LIST"><optional><attribute name="editable"/></optional>
    <zeroOrMore><ref name="field"/></zeroOrMore></element></start>
</grammar>"""


def write_module(folder: Path, name: str, files: dict[str, str] | None = None, **manifest) -> Path:
    """Write a module. Files are given as path and content, everything else goes into the manifest."""
    path = folder / name
    path.mkdir(parents=True)
    manifest = {"name": name, "version": "1.0", "depends": ["base"], **manifest}
    (path / "__manifest__.py").write_text(repr(manifest), encoding="utf-8")
    files = {"__init__.py": "", **(files or {})}
    for package in ("models", "controllers"):
        if stems := [Path(rel).stem for rel in files if rel.startswith(f"{package}/")]:
            files["__init__.py"] += f"from . import {package}\n"
            files[f"{package}/__init__.py"] = "from . import " + ", ".join(stems)
    for rel, content in files.items():
        file = path / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(dedent(content), encoding="utf-8")
    return path


def view(xml_id: str, arch: str, *, model: str = "sale.order", inherit: str = "", extra: str = "") -> str:
    parent = f'<field name="inherit_id" ref="{inherit}"/>' if inherit else ""
    return (
        f'<record id="{xml_id}" model="ir.ui.view"><field name="name">{xml_id}</field>'
        f'<field name="model">{model}</field>{parent}{extra}<field name="arch" type="xml">{arch}</field></record>'
    )


def page(xml_id: str, content: str) -> str:
    return (
        f'<record id="{xml_id}" model="website.page"><field name="url">/{xml_id}</field>'
        f'<field name="type">qweb</field><field name="arch" type="xml">{content}</field></record>'
    )


def odoo_file(*records: str) -> str:
    return "<odoo>\n" + "\n".join(records) + "\n</odoo>"


def make_snapshot(
    tmp_path: Path, version: str = "19.0", *, community_only: bool = False, without: tuple[str, ...] = ()
) -> V4SnapshotDB:
    """Index a small Odoo of the given version. ``without`` leaves out files of the source tree by name."""
    root = tmp_path / "src" / version
    addons = root / "odoo" / "addons"
    list_tag = "list" if float(version) >= 18 else "tree"
    tax = "tax_ids" if float(version) >= 19 else "tax_id"
    _write_base(root)
    schemas = {"common.rng": _COMMON_RNG, "search_view.rng": _SEARCH_RNG}
    schemas[f"{list_tag}_view.rng"] = _LIST_RNG.replace("LIST", list_tag)
    rng = root / "odoo" / "odoo" / "addons" / "base" / "rng"
    rng.mkdir()
    for name, content in schemas.items():
        if name not in without:
            (rng / name).write_text(content.strip(), encoding="utf-8")

    write_module(
        addons,
        "mail",
        {
            "models/thread.py": """
            from odoo import fields, models
            class MailThread(models.AbstractModel):
                _name = "mail.thread"
                message_ids = fields.One2many("mail.message", "res_id")
            class MailMessage(models.Model):
                _name = "mail.message"
                body = fields.Html()
            """,
            "security/ir.model.access.csv": """\
            id,name,model_id/id,group_id/id,perm_read,perm_write,perm_create,perm_unlink
            access_message,message,model_mail_message,base.group_user,1,0,0,0
            """,
        },
        data=["security/ir.model.access.csv"],
    )
    write_module(
        addons,
        "sale",
        {
            "models/sale.py": f"""
            from odoo import fields, models
            class SaleOrder(models.Model):
                _name = "sale.order"
                _inherit = ["mail.thread"]
                name = fields.Char()
                partner_id = fields.Many2one("res.partner")
                order_line = fields.One2many("sale.order.line", "order_id")
                def action_confirm(self):
                    return True
            class SaleOrderLine(models.Model):
                _name = "sale.order.line"
                order_id = fields.Many2one("sale.order")
                description = fields.Char()
                {tax} = fields.Many2many("account.tax")
            class DocumentType(models.Model):
                _name = "sale_doc.document.type"
                name = fields.Char()
                @api.model_create_multi
                def create(self, vals_list):
                    for vals in vals_list:
                        vals["name"] = vals.pop('prefix', "")
                        self._read_code(vals)
                    return super().create(vals_list)
                def _read_code(self, vals):
                    vals["name"] += vals.pop('code', "")
            """,
            "security/ir.model.access.csv": """\
            id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink
            access_doc_type,doc type,model_sale_doc_document_type,base.group_user,1,0,0,0
            """,
            "views/sale.xml": odoo_file(
                view(
                    "view_order_form",
                    '<form><header/><group><field name="name"/><field name="partner_id"/></group>'
                    f'<field name="order_line"><{list_tag}><field name="{tax}"/></{list_tag}></field></form>',
                ),
                view("view_order_search", '<search><field name="name"/></search>'),
                '<template id="report_order"><div class="page"><h2>Order</h2></div></template>',
                '<record id="action_doc" model="ir.actions.server"><field name="name">Doc</field>'
                '<field name="model_id" ref="model_sale_doc_document_type"/></record>',
                '<record id="own_orders" model="ir.rule"><field name="name">Own</field>'
                '<field name="model_id" ref="model_sale_order"/><field name="domain_force">[(1, "=", 1)]</field></record>',
            ),
            "controllers/main.py": """
            from odoo import http
            class Sale(http.Controller):
                @http.route("/sale/ping", type="jsonrpc", auth="user")
                def ping(self): return {}
            """,
            "static/src/badge.js": """
            import { Component, useState } from "@odoo/owl";
            export class BadgePill extends Component {
                static template = "sale.BadgePill";
                static props = { value: Number };
                setup() { this.state = useState({}); }
            }
            registry.category("fields").add("badge_pill", { component: BadgePill });
            """,
            "static/src/badge.xml": '<templates><t t-name="sale.BadgePill"><b/></t></templates>',
        },
        depends=["mail"],
        data=["security/ir.model.access.csv", "views/sale.xml"],
    )
    write_module(
        addons,
        "sale_crm",
        {
            "models/sale.py": """
            from odoo import fields, models
            class SaleOrder(models.Model):
                _inherit = "sale.order"
                opportunity_id = fields.Many2one("crm.lead")
                def action_confirm(self):
                    return super().action_confirm()
            class CrmLead(models.Model):
                _name = "crm.lead"
                name = fields.Char()
            """,
            "views/sale.xml": odoo_file(
                view(
                    "order_form_crm",
                    '<field name="partner_id" position="after"><field name="opportunity_id"/></field>'
                    '<header position="replace"/>',
                    inherit="sale.view_order_form",
                )
            ),
        },
        depends=["sale"],
        data=["views/sale.xml"],
    )
    # Comes with sale_crm and changes the same screen before it, so it is easy to mistake for the source of the field.
    write_module(
        addons,
        "sale_fleet",
        {
            "views/sale.xml": odoo_file(
                view(
                    "order_form_fleet",
                    '<field name="name" position="attributes"><attribute name="class">big</attribute></field>',
                    inherit="sale.view_order_form",
                    extra='<field name="priority">5</field>',
                )
            )
        },
        depends=["sale_crm"],
        data=["views/sale.xml"],
    )
    # Puts a button in the header that sale_crm removes, so no database with every module has the button.
    write_module(
        addons,
        "sale_sign",
        {
            "views/sale.xml": odoo_file(
                view(
                    "order_form_sign",
                    '<header position="inside"><button name="sign" type="object"/></header>',
                    inherit="sale.view_order_form",
                )
            )
        },
        depends=["sale"],
        data=["views/sale.xml"],
    )
    write_module(
        addons,
        "rating",
        {
            "models/rating.py": """
            from odoo import fields, models
            class RatingMixin(models.AbstractModel):
                _name = "rating.mixin"
                rating_count = fields.Integer()
            """
        },
    )
    write_module(
        addons,
        "sale_rating",
        {
            "models/sale.py": """
            from odoo import models
            class SaleOrder(models.Model):
                _name = "sale.order"
                _inherit = ["sale.order", "rating.mixin"]
            """
        },
        depends=["sale", "rating"],
    )
    write_module(
        addons,
        "website",
        {
            "models/page.py": """
            from odoo import fields, models
            class Page(models.Model):
                _name = "website.page"
                _inherits = {"ir.ui.view": "view_id"}
                url = fields.Char()
                view_id = fields.Many2one("ir.ui.view")
            """,
            "views/pages.xml": odoo_file(
                page("thanks", '<t t-name="website.thanks"><div id="wrap"><p>Thank you</p></div></t>'),
                '<template id="home"><main><div id="wrap"/></main></template>',
                '<record id="home_page" model="website.page"><field name="url">/</field>'
                '<field name="view_id" ref="home"/></record>',
                # Two options of which only one can be on: both take the same place.
                '<template id="default_option" inherit_id="home"><div id="wrap" position="replace"/></template>',
                '<template id="option" inherit_id="home" active="False">'
                '<div id="wrap" position="replace"><b id="extra"/></div></template>',
            ),
        },
        data=["views/pages.xml"],
    )
    write_module(
        addons,
        "sale_reminder",
        {
            "models/sale.py": """
            from odoo import fields, models
            class SaleOrder(models.Model):
                _inherit = "sale.order"
                reminder = fields.Char()
            """
        },
        depends=["sale", "sms"],
        auto_install=["sale"],
    )
    write_module(addons, "sms")
    write_module(
        addons,
        "sale_pt",
        {
            "models/sale.py": """
            from odoo import fields, models
            class SaleOrder(models.Model):
                _inherit = "sale.order"
                tax_code = fields.Char()
            """
        },
        depends=["sale", "vat"],
        auto_install=["sale"],
        countries=["pt"],
    )
    write_module(
        addons,
        "vat",
        {
            "models/partner.py": """
            from odoo import fields, models
            class Partner(models.Model):
                _inherit = "res.partner"
                vat_checked = fields.Boolean()
            """
        },
    )
    write_module(
        addons,
        "sale_plan",
        {
            "__init__.py": "from .model import plan",
            "model/plan.py": 'from odoo import models\nclass Plan(models.Model):\n    _name = "sale.plan"\n',
        },
        depends=["sale"],
    )
    write_module(
        root / "enterprise",
        "helpdesk",
        {
            "models/ticket.py": """
            from odoo import fields, models
            class Ticket(models.Model):
                _name = "helpdesk.ticket"
                name = fields.Char()
            """
        },
        depends=["sale"],
    )
    path = tmp_path / "snapshots" / f"{version}.sqlite"
    build_v4_snapshot(root, version, path, community_only=community_only)
    return V4SnapshotDB(path)


def make_revision_1(path: Path) -> None:
    """Turn a snapshot into one as the first release published it."""
    later = {
        "views": ("name", "mode", "active", "seq"),
        "modules": ("installs_with_json", "countries_json"),
        "model_fields": ("class_seq",),
        "model_methods": ("class_seq",),
        "security_access": ("active", "domain", "changes_json"),
        "security_rules": ("active", "changes_json"),
        "security_groups": ("changes_json",),
        "artifacts": ("changes_json",),
        "routes": ("overrides",),
    }
    # One row for each module: a second class of the same module replaced the first one.
    one = dict.fromkeys(("model_fields", "model_methods"), "GROUP BY 1, 2, 3 HAVING max(rowid)")
    with sqlite3.connect(path) as conn:
        for table, columns in later.items():
            old = [row[1] for row in conn.execute(f"PRAGMA table_info({table})") if row[1] not in columns]
            conn.execute(f"CREATE TABLE old AS SELECT {', '.join(old)} FROM {table} {one.get(table, '')}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE old RENAME TO {table}")
        conn.execute("DROP TABLE model_classes")
        conn.execute("DELETE FROM views WHERE xml_id LIKE '%_ir_ui_view'")
        conn.execute("DELETE FROM meta WHERE key = 'data_revision'")
    conn.close()


def _write_base(root: Path) -> None:
    version = float(root.name)
    group_field = "group_ids" if version >= 19 else "groups_id"
    # A model that later versions do not have.
    old_model = 'class Old(models.Model):\n                _name = "ir.old"' if version < 19 else ""
    write_module(
        root / "odoo" / "odoo" / "addons",
        "base",
        {
            "models/res.py": f"""
            from odoo import fields, models
            class Base(models.AbstractModel):
                _name = "base"
            class Partner(models.Model):
                _name = "res.partner"
                name = fields.Char()
                child_ids: Partner = fields.One2many("res.partner", "parent_id")
            class Users(models.Model):
                _name = "res.users"
                _inherits = {{"res.partner": "partner_id"}}
                partner_id = fields.Many2one("res.partner")
            class Cron(models.Model):
                _name = "ir.cron"
                action_id = fields.Many2one("ir.actions.server", delegate=True, required=True)
            class ServerAction(models.Model):
                _name = "ir.actions.server"
                name = fields.Char()
            class Menu(models.Model):
                _name = "ir.ui.menu"
                name = fields.Char()
                {group_field} = fields.Many2many("res.groups")
            class View(models.Model):
                _name = "ir.ui.view"
                name = fields.Char()
                model = fields.Char()
                type = fields.Selection([])
                mode = fields.Selection([])
                active = fields.Boolean()
                priority = fields.Integer()
                arch = fields.Text()
                inherit_id = fields.Many2one("ir.ui.view")
                {group_field} = fields.Many2many("res.groups")
            class Groups(models.Model):
                _name = "res.groups"
                name = fields.Char()
            class WindowAction(models.Model):
                _name = "ir.actions.act_window"
                name = fields.Char()
                res_model = fields.Char()
                domain = fields.Char()
                {group_field} = fields.Many2many("res.groups")
            class ReportAction(models.Model):
                _name = "ir.actions.report"
                name = fields.Char()
                {group_field} = fields.Many2many("res.groups")
            {old_model}
            """,
            "security/groups.xml": odoo_file(
                '<record id="group_user" model="res.groups"><field name="name">User</field></record>'
            ),
        },
        depends=[],
        data=["security/groups.xml"],
    )
