"""Unit and integration tests for SQLite v4 snapshots, validator, playbooks, and MCP v2 tools."""

from __future__ import annotations

from pathlib import Path

from sudoo.intelligence.v4_indexer import build_v4_snapshot
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.v4_validator import check_custom_module
from sudoo.knowledge.playbooks import get_matching_gotchas, render_guide


def _make_mini_odoo_tree(root: Path, version: str = "19.0") -> Path:
    """Create a realistic mini Odoo source tree (core + community + enterprise + rng)."""
    vroot = root / version
    rng_dir = vroot / "odoo" / "odoo" / "addons" / "base" / "rng"
    rng_dir.mkdir(parents=True, exist_ok=True)
    # Minimal schemas enforcing Odoo 19.0 bare <group> inside <search>. As in Odoo, they share common.rng.
    (rng_dir / "common.rng").write_text(
        """<rng:grammar xmlns:rng="http://relaxng.org/ns/structure/1.0">
  <rng:define name="field"><rng:element name="field"><rng:attribute name="name"/></rng:element></rng:define>
</rng:grammar>
""",
        encoding="utf-8",
    )
    (rng_dir / "search_view.rng").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<rng:grammar xmlns:rng="http://relaxng.org/ns/structure/1.0">
  <rng:include href="common.rng"/>
  <rng:start>
    <rng:element name="search">
      <rng:optional><rng:attribute name="string"/></rng:optional>
      <rng:zeroOrMore>
        <rng:choice>
          <rng:ref name="field"/>
          <rng:element name="filter">
            <rng:attribute name="name"/>
            <rng:optional><rng:attribute name="string"/></rng:optional>
            <rng:optional><rng:attribute name="domain"/></rng:optional>
            <rng:optional><rng:attribute name="context"/></rng:optional>
          </rng:element>
          <rng:element name="group">
            <rng:zeroOrMore>
              <rng:element name="filter">
                <rng:attribute name="name"/>
                <rng:optional><rng:attribute name="string"/></rng:optional>
                <rng:optional><rng:attribute name="context"/></rng:optional>
              </rng:element>
            </rng:zeroOrMore>
          </rng:element>
        </rng:choice>
      </rng:zeroOrMore>
    </rng:element>
  </rng:start>
</rng:grammar>
""",
        encoding="utf-8",
    )

    # Core base module
    base = vroot / "odoo" / "odoo" / "addons" / "base"
    (base / "__manifest__.py").write_text(
        '{"name": "Base", "version": "19.0.1.0", "depends": [], "data": ["security/base_groups.xml"]}', encoding="utf-8"
    )
    (base / "models").mkdir()
    (base / "models" / "ir.py").write_text(
        """from odoo import fields, models

class View(models.Model):
    _name = "ir.ui.view"
    name = fields.Char()
    model = fields.Char()
    arch = fields.Text()
    inherit_id = fields.Many2one("ir.ui.view")

class Groups(models.Model):
    _name = "res.groups"
    name = fields.Char()
""",
        encoding="utf-8",
    )
    (base / "security").mkdir(parents=True, exist_ok=True)
    (base / "security" / "base_groups.xml").write_text(
        """<odoo>
  <record id="priv_admin" model="res.groups.privilege">
    <field name="name">Administration</field>
    <field name="category_id" ref="base.module_category_administration"/>
  </record>
  <record id="group_user" model="res.groups">
    <field name="name">Internal User</field>
    <field name="privilege_id" ref="priv_admin"/>
  </record>
</odoo>""",
        encoding="utf-8",
    )

    # sale module
    sale = vroot / "odoo" / "addons" / "sale"
    (sale / "models").mkdir(parents=True, exist_ok=True)
    (sale / "views").mkdir(parents=True, exist_ok=True)
    (sale / "security").mkdir(parents=True, exist_ok=True)
    (sale / "controllers").mkdir(parents=True, exist_ok=True)
    (sale / "static" / "src" / "components").mkdir(parents=True, exist_ok=True)

    (sale / "__manifest__.py").write_text(
        '{"name": "Sales", "version": "19.0.1.0", "depends": ["base"], '
        '"data": ["security/ir.model.access.csv", "security/sale_rules.xml", "views/sale_views.xml"], '
        '"assets": {"web.assets_backend": ["sale/static/src/**/*"]}}',
        encoding="utf-8",
    )
    (sale / "models" / "sale_order.py").write_text(
        """from odoo import api, fields, models

class SaleOrder(models.Model):
    _name = "sale.order"
    _description = "Sales Order"

    name = fields.Char(required=True)
    partner_id = fields.Many2one("res.partner")
    _name_uniq = models.Constraint("unique (name)", "Order name must be unique")

    def action_confirm(self):
        return True

class SaleOrderLine(models.Model):
    _name = "sale.order.line"
    _description = "Sales Order Line"

    order_id = fields.Many2one("sale.order")
    tax_ids = fields.Many2many("account.tax")
    product_uom_id = fields.Many2one("uom.uom")
""",
        encoding="utf-8",
    )
    (sale / "views" / "sale_views.xml").write_text(
        """<odoo>
  <record id="view_order_form" model="ir.ui.view">
    <field name="name">sale.order.form</field>
    <field name="model">sale.order</field>
    <field name="arch" type="xml">
      <form>
        <header><button name="action_confirm" type="object" string="Confirm"/></header>
        <sheet>
          <group><field name="name"/><field name="partner_id"/></group>
          <field name="order_line"><list><field name="tax_ids"/></list></field>
        </sheet>
      </form>
    </field>
  </record>
</odoo>""",
        encoding="utf-8",
    )
    (sale / "security" / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
        "access_sale_order_user,sale.order.user,model_sale_order,base.group_user,1,1,1,0\n",
        encoding="utf-8",
    )
    (sale / "security" / "sale_rules.xml").write_text(
        """<odoo>
  <record id="sale_order_comp_rule" model="ir.rule">
    <field name="name">Sales Order multi-company</field>
    <field name="model_id" ref="model_sale_order"/>
    <field name="domain_force">['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]</field>
  </record>
</odoo>""",
        encoding="utf-8",
    )
    (sale / "controllers" / "main.py").write_text(
        """from odoo import http

class SaleController(http.Controller):
    @http.route("/sale/ping", type="jsonrpc", auth="user")
    def ping(self):
        return {"ok": True}
""",
        encoding="utf-8",
    )
    (sale / "static" / "src" / "components" / "badge_pill.js").write_text(
        """import { Component, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";

export class BadgePill extends Component {
    static template = "sale.BadgePill";
    static props = { value: Number };
    setup() {
        this.orm = useService("orm");
        this.state = useState({ active: true });
    }
}
registry.category("fields").add("badge_pill", { component: BadgePill, supportedTypes: ["integer"] });
patch(FormController.prototype, { setup() { super.setup(); } });
""",
        encoding="utf-8",
    )
    (sale / "static" / "src" / "components" / "badge_pill.xml").write_text(
        """<templates xml:space="preserve">
  <t t-name="sale.BadgePill"><span class="badge"/></t>
</templates>""",
        encoding="utf-8",
    )

    # sale_stock module overriding sale.order.action_confirm and sale.view_order_form
    sale_stock = vroot / "odoo" / "addons" / "sale_stock"
    (sale_stock / "models").mkdir(parents=True, exist_ok=True)
    (sale_stock / "views").mkdir(parents=True, exist_ok=True)
    (sale_stock / "__manifest__.py").write_text(
        '{"name": "Sales Stock", "version": "19.0.1.0", "depends": ["sale"], "data": ["views/sale_stock_views.xml"]}',
        encoding="utf-8",
    )
    (sale_stock / "models" / "sale_order.py").write_text(
        """from odoo import fields, models

class SaleOrder(models.Model):
    _inherit = "sale.order"

    warehouse_id = fields.Many2one("stock.warehouse")

    def action_confirm(self):
        res = super().action_confirm()
        return res
""",
        encoding="utf-8",
    )
    (sale_stock / "views" / "sale_stock_views.xml").write_text(
        """<odoo>
  <record id="view_order_form_stock" model="ir.ui.view">
    <field name="name">sale.order.form.stock</field>
    <field name="model">sale.order</field>
    <field name="inherit_id" ref="sale.view_order_form"/>
    <field name="arch" type="xml">
      <xpath expr="//field[@name='partner_id']" position="after">
        <field name="warehouse_id"/>
      </xpath>
    </field>
  </record>
</odoo>""",
        encoding="utf-8",
    )
    return vroot


def test_v4_build_query_provenance_and_xpath(tmp_path: Path):
    vroot = _make_mini_odoo_tree(tmp_path, "19.0")
    db_path = tmp_path / "19.0.sqlite"
    stats = build_v4_snapshot(vroot, "19.0", db_path)
    assert stats["modules"] == 3
    assert stats["models"] == 4
    assert stats["js_components"] == 1
    assert stats["security_access"] == 1
    assert stats["security_privileges"] == 1
    assert stats["rng_schemas"] == 2

    db = V4SnapshotDB(db_path)
    try:
        # True per-module method override stack
        stack = db.get_method_stack("sale.order", "action_confirm")
        assert [s["source_module"] for s in stack] == ["sale", "sale_stock"]
        assert stack[0]["calls_super"] == 0
        assert stack[1]["calls_super"] == 1

        # Installed-modules filtering excludes sale_stock
        inst = db.expand_installed_modules(["sale"])
        assert inst == frozenset({"base", "sale"})
        m_only_sale = db.get_model("sale.order", installed=inst)
        assert m_only_sale is not None
        assert "warehouse_id" not in m_only_sale["fields"]

        # Full model includes warehouse_id + constraint
        m_full = db.get_model("sale.order")
        assert m_full is not None
        assert "warehouse_id" in m_full["fields"]
        assert len(m_full["constraints"]) == 1
        assert m_full["constraints"][0]["kind"] == "Constraint"

        # View resolution + live xpath test
        rv = db.resolve_view("sale.view_order_form")
        assert rv is not None
        assert db.test_xpath(rv["arch"], "//field[@name='warehouse_id']")["valid"] is True
        assert db.test_xpath(rv["arch"], "//field[@name='tax_id']")["valid"] is False
        assert db.test_xpath(rv["arch"], "//field[@name='order_line']/list/field[@name='tax_ids']")["valid"] is True

        # Frontend + security + routes + FTS5
        fe = db.query_frontend("BadgePill")
        assert fe["components"][0]["template"] == "sale.BadgePill"
        assert db.query_frontend("badge_pill", kind="fields")["registries"][0]["reg_key"] == "badge_pill"
        sec = db.query_security("sale.order")
        assert len(sec["acls"]) == 1
        assert len(sec["rules"]) == 1 and sec["rules"][0]["is_global"] == 1
        routes = db.query_routes("ping")
        assert routes[0]["route_type"] == "jsonrpc"
        hits = db.search("BadgePill")
        assert any(h["symbol"] == "BadgePill" for h in hits)
    finally:
        db.close()


def test_v4_validator_catches_real_odoo_19_pitfalls(tmp_path: Path):
    vroot = _make_mini_odoo_tree(tmp_path, "19.0")
    db_path = tmp_path / "19.0.sqlite"
    build_v4_snapshot(vroot, "19.0", db_path)

    bad_mod = tmp_path / "bad_custom_mod"
    (bad_mod / "models").mkdir(parents=True)
    (bad_mod / "views").mkdir(parents=True)
    (bad_mod / "security").mkdir(parents=True)
    (bad_mod / "static" / "src").mkdir(parents=True)

    (bad_mod / "__manifest__.py").write_text(
        """{
    "name": "Bad Mod",
    "version": "19.0.1.0.0",
    "depends": ["sale"],
    "data": [
        "security/ir.model.access.csv",
        "security/sec.xml",
        "views/views.xml",
    ],
}""",
        encoding="utf-8",
    )
    (bad_mod / "models" / "sale.py").write_text(
        """from odoo import api, models
from odoo.osv import expression

class SaleLine(models.Model):
    _inherit = "sale.order.line"

    @api.depends("tax_id")
    def _compute_x(self):
        for rec in self:
            self.env["sale.order"].search_count([])
""",
        encoding="utf-8",
    )
    (bad_mod / "security" / "sec.xml").write_text(
        """<odoo>
  <record id="grp_bad" model="res.groups">
    <field name="name">Bad Group</field>
    <field name="category_id" ref="base.module_category_hidden"/>
  </record>
</odoo>""",
        encoding="utf-8",
    )
    (bad_mod / "security" / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n",
        encoding="utf-8",
    )
    (bad_mod / "views" / "views.xml").write_text(
        """<odoo>
  <record id="bad_search" model="ir.ui.view">
    <field name="name">sale.order.bad.search</field>
    <field name="model">sale.order</field>
    <field name="arch" type="xml">
      <search>
        <field name="name"/>
        <group string="Group By">
          <filter name="g_p" string="Partner" context="{'group_by': 'partner_id'}"/>
        </group>
      </search>
    </field>
  </record>
  <record id="bad_inherit" model="ir.ui.view">
    <field name="name">sale.order.bad.form</field>
    <field name="model">sale.order</field>
    <field name="inherit_id" ref="sale.view_order_form"/>
    <field name="arch" type="xml">
      <xpath expr="//field[@name='nonexistent_anchor']" position="after">
        <field name="name"/>
      </xpath>
    </field>
  </record>
</odoo>""",
        encoding="utf-8",
    )
    (bad_mod / "static" / "src" / "bad.js").write_text(
        "patch(FormController.prototype, 'legacy.name', { setup() {} });\n",
        encoding="utf-8",
    )

    db = V4SnapshotDB(db_path)
    try:
        rep = check_custom_module(bad_mod, db)
        cats = {(f.severity, f.category) for f in rep.findings}
        msgs = "\n".join(f.message for f in rep.findings)
        assert ("critical", "rng") in cats, f"Expected RelaxNG catch on <group string='Group By'>:\n{msgs}"
        assert ("critical", "xpath") in cats, f"Expected live XPath catch:\n{msgs}"
        assert ("critical", "security") in cats, f"Expected security catches:\n{msgs}"
        assert ("critical", "owl_js") in cats, f"Expected 3-arg patch catch:\n{msgs}"
        assert "Missing root __init__.py" in msgs
        assert "tax_id" in msgs
        assert "search_count" in msgs
    finally:
        db.close()


def test_playbooks_version_filtering_and_gotchas():
    g19 = get_matching_gotchas("19.0", models=["sale.order.line"])
    assert any(r.id == "orm_sale_order_line_19" for r in g19)

    g18 = get_matching_gotchas("18.0", models=["sale.order.line"])
    assert not any(r.id == "orm_sale_order_line_19" for r in g18)

    guide_20 = render_guide("security", "20.0")
    assert "res.groups.privilege" in guide_20
    assert "privilege_id" in guide_20


def test_v4_community_only_and_snapshot_downloader(tmp_path: Path):
    import gzip
    import hashlib

    from sudoo.intelligence.snapshot_downloader import download_v4_snapshot

    vroot = _make_mini_odoo_tree(tmp_path, "19.0")
    # Add a fake proprietary enterprise module to verify community_only skips it
    ent_mod = vroot / "enterprise" / "helpdesk"
    (ent_mod / "models").mkdir(parents=True)
    (ent_mod / "__manifest__.py").write_text('{"name": "Helpdesk", "depends": ["base"]}', encoding="utf-8")
    (ent_mod / "models" / "ticket.py").write_text(
        'from odoo import models\nclass Ticket(models.Model):\n    _name = "helpdesk.ticket"\n',
        encoding="utf-8",
    )

    db_path = tmp_path / "19.0.sqlite"
    build_v4_snapshot(vroot, "19.0", db_path, community_only=True)
    db = V4SnapshotDB(db_path)
    try:
        assert db.get_module("sale") is not None
        assert db.get_module("helpdesk") is None
        assert db.get_model("helpdesk.ticket") is None
        assert db.source_root == "community"
    finally:
        db.close()

    # Package as .sqlite.gz + SHA256SUMS.txt and verify downloader via file:// URL
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    gz_path = release_dir / "19.0.sqlite.gz"
    with db_path.open("rb") as src, gzip.open(gz_path, "wb") as dst:
        dst.write(src.read())
    sha = hashlib.sha256(gz_path.read_bytes()).hexdigest()
    (release_dir / "SHA256SUMS.txt").write_text(f"{sha}  19.0.sqlite.gz\n", encoding="utf-8")

    cache_dir = tmp_path / "downloaded_cache"
    downloaded = download_v4_snapshot("19.0", cache_dir, base_url=release_dir.as_uri())
    assert downloaded.is_file()
    db2 = V4SnapshotDB(downloaded)
    try:
        assert db2.get_model("sale.order") is not None
    finally:
        db2.close()


def test_http_bridge_v4_contract(tmp_path: Path):
    from fastapi.testclient import TestClient

    from sudoo.mcp.http_bridge import create_http_bridge_app

    vroot = _make_mini_odoo_tree(tmp_path, "19.0")
    cache_dir = tmp_path / "cache_v4"
    cache_dir.mkdir()
    build_v4_snapshot(vroot, "19.0", cache_dir / "19.0.sqlite", community_only=True)

    app = create_http_bridge_app(cache_dir=cache_dir)
    client = TestClient(app)

    assert client.get("/healthz").json()["ok"] is True
    h = client.get("/health").json()
    assert h["ok"] is True
    assert "19.0" in h["available_versions"]

    # Match cloud-api's exact payload (uses singular `module`)
    resp = client.post(
        "/v1/analyze",
        json={
            "module": "sale_custom",
            "from_version": "18.0",
            "to_version": "19.0",
            "task_kind": "upgrade",
            "prompt": "Upgrade sale_custom from 18.0 to 19.0",
            "files": {"sale_custom/__manifest__.py": "{'name': 'Sale', 'depends': ['sale']}"},
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["migration_plan"]["module"] == "sale_custom"
    assert len(data["tools"]) >= 1
