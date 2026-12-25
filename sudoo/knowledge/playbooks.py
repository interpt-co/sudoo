"""Version-aware Odoo engineering playbooks, canonical recipes, and inline gotcha registry.

Covers every layer of Odoo development (16.0 through 20.0):
- orm, views, owl, assets, security, controllers, reports, cron, mail,
  migrations, upgrade_util, tests, performance, deployment.

Used both by `odoo_guide(topic, version)` and for automatic inline gotcha injection
inside `odoo_model`, `odoo_view`, `odoo_frontend`, `odoo_security`, `odoo_artifacts`,
and `odoo_check_module`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


def _ver_num(v: str) -> float:
    s = v.strip()
    if s.isdigit():
        s = f"{s}.0"
    try:
        return float(s)
    except ValueError:
        return 0.0


@dataclass(frozen=True)
class GotchaRule:
    """A concrete, version-scoped Odoo pitfall or best-practice rule."""

    id: str
    title: str
    severity: str  # critical | warning | tip
    topics: tuple[str, ...]
    min_version: str = "16.0"
    max_version: str = "99.0"
    models: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    # What stands in a file that still has the old form. An upgrade plan looks for it (see knowledge/loader.py).
    code: tuple[str, ...] = ()
    summary: str = ""
    wrong: str = ""
    right: str = ""

    def applies_to(self, version: str) -> bool:
        vn = _ver_num(version)
        return _ver_num(self.min_version) <= vn <= _ver_num(self.max_version)


@dataclass(frozen=True)
class TopicPlaybook:
    """Structured developer reference for one Odoo domain topic."""

    topic: str
    title: str
    summary: str
    checklist: tuple[str, ...]
    recipes: tuple[tuple[str, str, str, str], ...] = field(default_factory=tuple)
    # Each recipe: (title, min_version, max_version, code_block)


# ---------------------------------------------------------------------------
# Curated Version-Exact Gotchas & Pitfalls (16.0 - 20.0)
# ---------------------------------------------------------------------------

GOTCHA_RULES: tuple[GotchaRule, ...] = (
    # --- ORM ---
    GotchaRule(
        id="orm_model_create_multi",
        title="Always use @api.model_create_multi on create()",
        severity="critical",
        topics=("orm", "performance"),
        min_version="16.0",
        keywords=("create", "vals_list", "model_create_multi"),
        summary="Odoo passes a list of value dicts to create(). Omitting @api.model_create_multi breaks batch creation and raises TypeError/warnings.",
        wrong="def create(self, vals):\n    vals['code'] = vals['code'].upper()\n    return super().create(vals)",
        right="@api.model_create_multi\ndef create(self, vals_list):\n    for vals in vals_list:\n        if vals.get('code'):\n            vals['code'] = vals['code'].strip().upper()\n    return super().create(vals_list)",
    ),
    GotchaRule(
        id="orm_private_read_group",
        title="Use _read_group() (tuple API) instead of deprecated read_group()",
        severity="warning",
        topics=("orm", "performance"),
        min_version="17.0",
        keywords=("read_group", "_read_group", "aggregate", "group"),
        summary="Since 17.0, _read_group(domain, groupby=[...], aggregates=[...]) is the canonical API and returns a list of tuples (with relational fields as recordsets, not (id, name) tuples!).",
        wrong="rows = self.read_group(domain, ['amount:sum'], ['partner_id'])\nfor r in rows:\n    out[r['partner_id'][0]] = r['amount']",
        right="rows = self._read_group(domain, groupby=['partner_id'], aggregates=['amount:sum'])\nout = {partner.id: total for partner, total in rows if partner}",
    ),
    GotchaRule(
        id="orm_models_constraint_19",
        title="_sql_constraints is ignored since 19.0: use models.Constraint",
        severity="critical",
        topics=("orm", "migrations"),
        min_version="19.0",
        keywords=("_sql_constraints", "sql_constraints", "Constraint", "UniqueIndex", "unique", "check"),
        code=("_sql_constraints",),
        summary="Odoo 19.0+ ignores _sql_constraints. It only writes a line in the log, the constraint is not created in the database and duplicate or invalid records are accepted. Declare models.Constraint / models.UniqueIndex / models.Index attributes instead.",
        wrong="_sql_constraints = [('code_uniq', 'unique(code)', 'Code must be unique!')]",
        right="_code_uniq = models.Constraint('unique (code)', 'Code must be unique!')",
    ),
    GotchaRule(
        id="orm_fields_domain_19_20",
        title="Use odoo.fields.Domain instead of odoo.osv.expression (osv REMOVED in 20.0!)",
        severity="critical",
        topics=("orm", "migrations", "security"),
        min_version="19.0",
        keywords=("osv", "expression", "expression.AND", "expression.OR", "domain", "Domain"),
        code=("odoo.osv", "odoo.osv.expression"),
        summary="odoo.fields.Domain replaces odoo.osv.expression in 19.0, and the entire odoo.osv package is REMOVED in Odoo 20.0 (importing it raises ModuleNotFoundError!).",
        wrong="from odoo.osv import expression\ndom = expression.AND([d1, expression.OR([d2, d3])])",
        right="from odoo.fields import Domain\ndom = Domain.AND([d1, Domain.OR([d2, d3]), ~Domain('partner_id', 'in', excluded_ids)])",
    ),
    GotchaRule(
        id="orm_command_helpers",
        title="Prefer odoo.fields.Command helpers for x2many mutations",
        severity="tip",
        topics=("orm", "tests"),
        min_version="16.0",
        keywords=("Command", "One2many", "Many2many", "order_line"),
        summary="Use Command.create/update/delete/unlink/link/clear/set instead of magic tuples (0, 0, ...), (4, id), (6, 0, ids).",
        wrong="vals = {'tag_ids': [(6, 0, [t1.id, t2.id])]}",
        right="from odoo import Command\nvals = {'tag_ids': [Command.set([t1.id, t2.id])]}",
    ),
    GotchaRule(
        id="orm_sale_order_line_19",
        title="sale.order.line renamed tax_id -> tax_ids, product_uom -> product_uom_id & removed packaging (19.0+)",
        severity="critical",
        topics=("orm", "views", "migrations"),
        min_version="19.0",
        models=("sale.order.line", "sale.order"),
        keywords=("tax_id", "tax_ids", "product_uom", "product_uom_id", "product_packaging_id"),
        code=("tax_id", "product_uom", "product_packaging_id", "product_packaging_qty"),
        summary="In Odoo 19.0+, sale.order.line renamed tax_id -> tax_ids and product_uom -> product_uom_id, and removed product_packaging_id / product_packaging_qty (unified into UoM).",
        wrong="@api.depends('tax_id', 'product_uom')\n# XML: //field[@name='order_line']/list/field[@name='tax_id']",
        right="@api.depends('tax_ids', 'product_uom_id')\n# XML: //field[@name='order_line']/list/field[@name='tax_ids']",
    ),
    GotchaRule(
        id="orm_stock_picking_move_ids_19",
        title="stock.picking removed move_ids_without_package -> use move_ids (19.0+)",
        severity="critical",
        topics=("orm", "views", "migrations"),
        min_version="19.0",
        models=("stock.picking", "stock.move"),
        keywords=("move_ids_without_package", "move_ids", "view_picking_form"),
        code=("move_ids_without_package",),
        summary="In Odoo 19.0+, move_ids_without_package was removed from stock.picking and stock.view_picking_form. Always target move_ids in both Python and XML xpaths.",
        wrong='<xpath expr="//field[@name=\'move_ids_without_package\']/list/..." position="after">',
        right='<xpath expr="//field[@name=\'move_ids\']/list/..." position="after">',
    ),
    GotchaRule(
        id="orm_product_type_18",
        title="product.template merged detailed_type into type ('consu', 'service', 'combo') in 18.0+",
        severity="critical",
        topics=("orm", "migrations", "tests"),
        min_version="18.0",
        models=("product.template", "product.product"),
        keywords=("detailed_type", "is_storable", "product"),
        code=("detailed_type",),
        summary="Since 18.0, detailed_type was removed and type='product' was replaced by type='consu' with is_storable=True.",
        wrong="env['product.product'].create({'name': 'X', 'detailed_type': 'product'})",
        right="env['product.product'].create({'name': 'X', 'type': 'consu', 'is_storable': True})",
    ),
    # --- VIEWS ---
    GotchaRule(
        id="views_list_not_tree_18",
        title="Use <list> and view_mode='list,form' instead of <tree> (18.0+)",
        severity="critical",
        topics=("views", "migrations"),
        min_version="18.0",
        keywords=("tree", "list", "view_mode", "xpath"),
        code=("<tree", "//tree", "tree,form", "tree,kanban"),
        summary="Odoo 18.0 renamed <tree> to <list> in view XML, xpaths, and ir.actions.act_window view_mode. In 19.0+ RelaxNG rejects <tree>.",
        wrong="<tree><field name='name'/></tree>\n<field name='view_mode'>tree,form</field>",
        right="<list><field name='name'/></list>\n<field name='view_mode'>list,form</field>",
    ),
    GotchaRule(
        id="views_inline_modifiers_17",
        title="Use inline Python expressions for invisible/readonly/required (attrs & states removed in 17.0+)",
        severity="critical",
        topics=("views", "migrations"),
        min_version="17.0",
        keywords=("attrs", "states", "invisible", "readonly", "required"),
        code=("attrs=", "states="),
        summary="attrs='{...}' and states='...' were completely removed in 17.0+. Use inline Python expressions directly on attributes.",
        wrong="<field name='note' attrs=\"{'invisible': [('flag', '=', False)]}\"/>\n<button name='action_ok' states='draft,sent'/>",
        right="<field name='note' invisible=\"not flag\"/>\n<button name='action_ok' invisible=\"state not in ('draft', 'sent')\"/>",
    ),
    GotchaRule(
        id="views_kanban_card_18",
        title="New kanban views use t-name='card', the old t-name='kanban-box' still works in 18.0",
        severity="tip",
        topics=("views", "migrations"),
        min_version="18.0",
        max_version="18.0",
        keywords=("kanban", "kanban-box", "card", "t-name"),
        code=("kanban-box",),
        summary="Odoo 18.0 introduced <t t-name='card'> (with <main>/<footer/>). Existing views with <t t-name='kanban-box'> still work in 18.0, with a deprecation warning in the log, so leave them alone unless you prepare for 19.0, which removed kanban-box.",
        right='<templates><t t-name="card"><field name="name" class="fw-bold"/><field name="state"/></t></templates>',
    ),
    GotchaRule(
        id="views_kanban_card_19",
        title="Kanban views need t-name='card': t-name='kanban-box' was removed in 19.0",
        severity="critical",
        topics=("views", "migrations"),
        min_version="19.0",
        keywords=("kanban", "kanban-box", "card", "t-name"),
        code=("kanban-box",),
        summary="Odoo 19.0 only knows <t t-name='card'> (with <main>/<footer/>). A view with kanban-box installs, but the screen stops with Missing 'card' template when somebody opens it.",
        wrong='<templates><t t-name="kanban-box"><div class="oe_kanban_global_click">...</div></t></templates>',
        right='<templates><t t-name="card"><field name="name" class="fw-bold"/><field name="state"/></t></templates>',
    ),
    GotchaRule(
        id="views_search_group_19",
        title="Search view <group> forbids expand and string attributes in Odoo 19.0+ (RelaxNG error!)",
        severity="critical",
        topics=("views", "migrations"),
        min_version="19.0",
        keywords=("search", "group", "expand", "Group By", "filter"),
        code=("expand=",),
        summary="In Odoo 19.0+/20.0+, search_view.rng REJECTS <group expand='0' string='Group By'> and even <group string='Group By'>! Use a bare <group> tag with no expand or string attributes inside <search>.",
        wrong='<search>\n  <field name="name"/>\n  <group expand="0" string="Group By">\n    <filter name="group_state" string="State" context="{\'group_by\': \'state\'}"/>\n  </group>\n</search>',
        right='<search>\n  <field name="name"/>\n  <group>\n    <filter name="group_state" string="State" context="{\'group_by\': \'state\'}"/>\n  </group>\n</search>',
    ),
    # --- SECURITY ---
    GotchaRule(
        id="sec_res_groups_privilege_19",
        title="res.groups removed category_id (use res.groups.privilege + privilege_id) & renamed users -> user_ids (19.0+)",
        severity="critical",
        topics=("security", "migrations", "tests"),
        min_version="19.0",
        models=("res.groups", "res.groups.privilege", "res.users", "ir.actions.report"),
        keywords=("category_id", "privilege_id", "res.groups", "users", "user_ids", "groups_id", "group_ids"),
        code=("groups_id", 'category_id" ref="base.module_category_'),
        summary="In Odoo 19.0+: (1) res.groups.category_id was REMOVED -> create a res.groups.privilege record (with category_id) and reference it via privilege_id on res.groups; (2) res.groups.users was renamed to user_ids; (3) res.users.groups_id was renamed to group_ids; (4) groups_id was also renamed to group_ids on menus (ir.ui.menu), views (ir.ui.view), window actions, server actions, scheduled actions and reports.",
        wrong="<record id='grp_x' model='res.groups'>\n  <field name='category_id' ref='base.module_category_services'/>\n  <field name='users' eval='[(4, ref(\"base.user_admin\"))]'/>\n</record>\n# Python: env['res.users'].create({'groups_id': [(6, 0, [grp.id])]})",
        right="<record id='priv_x' model='res.groups.privilege'>\n  <field name='name'>My App</field>\n  <field name='category_id' ref='base.module_category_services'/>\n</record>\n<record id='grp_x' model='res.groups'>\n  <field name='name'>User</field>\n  <field name='privilege_id' ref='priv_x'/>\n  <field name='user_ids' eval='[(4, ref(\"base.user_admin\"))]'/>\n</record>\n# Python: env['res.users'].create({'group_ids': [(6, 0, [grp.id])]})",
    ),
    GotchaRule(
        id="sec_ir_access_20",
        title="Odoo 20.0 REMOVED ir.model.access & ir.rule -> unified into ir.access (`security/ir.access.csv`!)",
        severity="critical",
        topics=("security", "migrations"),
        min_version="20.0",
        models=("ir.access", "ir.rule", "ir.model.access", "res.groups"),
        keywords=("ir.access", "ir.rule", "ir.model.access", "security", "company_ids", "csv"),
        code=("ir.model.access", "ir.model.access.csv", "ir.rule"),
        summary="In Odoo 20.0, both `ir.model.access` and `ir.rule` were REMOVED (`KeyError: 'ir.rule'`) and replaced by unified `ir.access` loaded from `security/ir.access.csv` with columns `id,name,model_id,group_id/id,operation,domain`. Rows WITH `group_id/id` are permissions (operations: subset of `crud`, e.g. `r`, `cru`, `crud`, plus optional `domain`); rows with EMPTY `group_id/id` are global restrictions (e.g. multi-company `\"['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]\"`). Note `model_id` takes the technical model name directly (e.g. `my.model`, NOT `model_my_model`)!",
        wrong="# security/ir.model.access.csv + <record model='ir.rule'> (CRASHES with KeyError: 'ir.rule' in Odoo 20.0!)",
        right="id,name,model_id,group_id/id,operation,domain\naccess_my_model_company,My Model multi-company,my.model,,crud,\"['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]\"\naccess_my_model_user,My Model user own,my.model,group_my_user,cru,\"[('owner_id', '=', user.id)]\"\naccess_my_model_mgr,My Model manager,my.model,group_my_manager,crud,",
    ),
    GotchaRule(
        id="sec_multicompany_rule",
        title="Multi-company ir.rule MUST be global (no groups) and use company_ids (<=19.0)",
        severity="critical",
        topics=("security",),
        min_version="16.0",
        max_version="19.0",
        models=("ir.rule",),
        keywords=("company_id", "company_ids", "ir.rule", "multi-company"),
        summary="Global rules (empty groups) are ANDed with group rules. Always include False so company-agnostic records remain visible, and check against company_ids (list of allowed companies).",
        wrong="[('company_id', '=', user.company_id.id)]",
        right="['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]",
    ),
    GotchaRule(
        id="sec_manifest_load_order",
        title="Load security XML groups BEFORE security/ir.model.access.csv in __manifest__.py",
        severity="critical",
        topics=("security",),
        min_version="16.0",
        keywords=("ir.model.access.csv", "manifest", "data", "group_id"),
        summary="If ir.model.access.csv references a group defined in security/*.xml, the XML file MUST appear earlier in __manifest__.py 'data', otherwise installation crashes with External ID not found.",
        wrong="'data': ['security/ir.model.access.csv', 'security/my_security.xml']",
        right="'data': ['security/my_security.xml', 'security/ir.model.access.csv']",
    ),
    GotchaRule(
        id="sec_no_sudo_leak",
        title="Never use .sudo() on user-facing searches/controllers without explicit security filtering",
        severity="critical",
        topics=("security", "controllers", "performance"),
        min_version="16.0",
        keywords=("sudo", "controller", "AccessError"),
        summary="Calling .sudo() bypasses both ir.model.access ACLs AND all ir.rule record rules (including multi-company isolation!). Keep user env intact or narrow sudo() to the exact technical write after check_access().",
        wrong="return request.env['my.secret'].sudo().search_count([])",
        right="return request.env['my.secret'].search_count([])",
    ),
    # --- OWL / JS / ASSETS ---
    GotchaRule(
        id="owl_patch_two_args",
        title="patch() takes 2 arguments since Odoo 17.0 (NO patch name string!)",
        severity="critical",
        topics=("owl", "migrations"),
        min_version="17.0",
        keywords=("patch", "FormController", "ListController", "prototype"),
        code=(".prototype, '", '.prototype, "'),
        summary="Odoo 17.0+ simplified patch(objToPatch, extension) to 2 arguments. Passing the old 3-arg string name throws a runtime TypeError.",
        wrong="patch(FormController.prototype, 'my_module.FormPatch', { setup() { this._super(...arguments); } });",
        right="patch(FormController.prototype, {\n    setup() {\n        super.setup(...arguments);\n    },\n});",
    ),
    GotchaRule(
        id="owl_field_registry_descriptor",
        title="Register OWL field widgets as descriptor objects with component + supportedTypes",
        severity="critical",
        topics=("owl",),
        min_version="17.0",
        keywords=("fields", "registry", "standardFieldProps", "widget"),
        summary="registry.category('fields').add(name, descriptor) expects { component: MyComp, supportedTypes: [...] } (NOT the bare Component class!), and MyComp.props should spread standardFieldProps.",
        wrong="registry.category('fields').add('my_widget', MyFieldComponent);",
        right="export const myField = {\n    component: MyFieldComponent,\n    supportedTypes: ['integer', 'float'],\n};\nregistry.category('fields').add('my_widget', myField);",
    ),
    GotchaRule(
        id="owl_systray_and_service",
        title="Systray items & services registration contract (OWL 2)",
        severity="warning",
        topics=("owl",),
        min_version="17.0",
        keywords=("systray", "services", "useService", "orm", "onWillStart"),
        summary="Services register { dependencies: ['orm'], start(env, { orm }) { return {...}; } } under registry.category('services'). Systray items register { Component, isDisplayed } under registry.category('systray').",
        wrong="registry.category('systray').add('my_item', MySystray);",
        right="registry.category('systray').add('my_mod.MySystray', { Component: MySystray }, { sequence: 50 });",
    ),
    GotchaRule(
        id="assets_manifest_globs",
        title="Register static JS, XML templates, and SCSS under __manifest__.py 'assets'",
        severity="critical",
        topics=("assets", "owl"),
        min_version="16.0",
        keywords=("web.assets_backend", "assets", "scss", "static/src"),
        summary="Frontend OWL templates in static/src/**/*.xml are NEVER listed in manifest 'data' - they MUST be listed in 'assets' (typically 'web.assets_backend'), wrapped in <templates xml:space='preserve'>.",
        wrong="'data': ['static/src/components/my_widget.xml']",
        right="'assets': {\n    'web.assets_backend': [\n        'my_module/static/src/**/*',\n    ],\n}",
    ),
    # --- CONTROLLERS ---
    GotchaRule(
        id="ctrl_jsonrpc_19",
        title="Use type='jsonrpc' instead of deprecated type='json' on @http.route (19.0+)",
        severity="warning",
        topics=("controllers", "security", "migrations"),
        min_version="19.0",
        keywords=("http.route", "jsonrpc", "type='json'", "controller"),
        code=("type='json'", 'type="json"'),
        summary="In Odoo 19.0+, JSON-RPC controller routes use type='jsonrpc' (type='json' emits deprecation warnings). Always specify auth='user' (or 'public'/'none' intentionally).",
        wrong="@http.route('/my/api', type='json', auth='user')",
        right="@http.route('/my/api', type='jsonrpc', auth='user')",
    ),
    # --- CRON / REPORTS / MAIL ---
    GotchaRule(
        id="cron_numbercall_removed_18",
        title="ir.cron removed the numbercall field in Odoo 18.0+",
        severity="critical",
        topics=("cron", "reports", "migrations"),
        min_version="18.0",
        models=("ir.cron",),
        keywords=("ir.cron", "numbercall", "doall", "interval_number"),
        code=("numbercall", "doall"),
        summary="The numbercall (and doall) fields were REMOVED from ir.cron in Odoo 18.0. Including <field name='numbercall'> crashes XML loading with Invalid field 'numbercall' on model 'ir.cron'!",
        wrong="<record id='cron_x' model='ir.cron'>\n  <field name='numbercall'>-1</field>\n</record>",
        right="<record id='cron_x' model='ir.cron'>\n  <field name='name'>My Cron</field>\n  <field name='model_id' ref='model_my_model'/>\n  <field name='state'>code</field>\n  <field name='code'>model._cron_run()</field>\n  <field name='interval_number'>1</field>\n  <field name='interval_type'>days</field>\n</record>",
    ),
    GotchaRule(
        id="mail_template_qweb_not_jinja",
        title="mail.template uses QWeb (t-out / {{ object.x }}) not legacy Jinja2 ${object.x}",
        severity="warning",
        topics=("mail", "reports"),
        min_version="16.0",
        models=("mail.template",),
        keywords=("mail.template", "body_html", "t-out", "jinja"),
        summary="Jinja2 ${object.name} was removed in Odoo 15.0+. Use QWeb <t t-out='object.name'/> in body_html and {{ object.name }} in inline char fields (subject, email_to).",
        wrong="<field name='body_html'><p>Hello ${object.partner_id.name}</p></field>",
        right="<field name='body_html' type='html'><p>Hello <t t-out=\"object.partner_id.name\"/></p></field>",
    ),
    GotchaRule(
        id="report_external_layout",
        title="QWeb PDF reports must wrap docs in web.html_container + web.external_layout",
        severity="tip",
        topics=("reports",),
        min_version="16.0",
        models=("ir.actions.report",),
        keywords=("ir.actions.report", "qweb-pdf", "external_layout", "report_name"),
        summary="ir.actions.report.report_name must match the module-prefixed QWeb template id. Note: in 19.0+, ir.actions.report.groups_id was renamed to group_ids.",
        wrong="<template id='my_pdf'><div><t t-esc='doc.name'/></div></template>",
        right="<template id='report_my_doc'>\n  <t t-call='web.html_container'>\n    <t t-foreach='docs' t-as='doc'>\n      <t t-call='web.external_layout'>\n        <div class='page'><h2 t-field='doc.name'/></div>\n      </t>\n    </t>\n  </t>\n</template>",
    ),
    # --- MIGRATIONS & UPGRADE-UTIL ---
    GotchaRule(
        id="mig_idempotent_premigrate",
        title="pre-migrate.py runs BEFORE ORM load (SQL only!) and MUST be idempotent",
        severity="critical",
        topics=("migrations", "upgrade_util"),
        min_version="16.0",
        keywords=("pre-migrate", "post-migrate", "migrate", "upgrade-util", "NOT NULL"),
        summary="In pre-migrate.py, models are NOT loaded yet: use raw SQL (or odoo.upgrade.util with try/except ImportError SQL fallback). Always check column_exists before ALTER TABLE, and backfill NULLs before adding required=True!",
        wrong="def migrate(cr, version):\n    cr.execute('ALTER TABLE sale_order RENAME COLUMN old_col TO new_col')",
        right="def migrate(cr, version):\n    cr.execute(\"SELECT column_name FROM information_schema.columns WHERE table_name='sale_order' AND column_name IN ('old_col', 'new_col')\")\n    cols = {r[0] for r in cr.fetchall()}\n    if 'old_col' in cols and 'new_col' not in cols:\n        cr.execute('ALTER TABLE sale_order RENAME COLUMN old_col TO new_col')\n    if 'new_col' in cols or 'old_col' in cols:\n        cr.execute(\"UPDATE sale_order SET new_col = 'MIGRATED' WHERE new_col IS NULL\")",
    ),
    # --- TESTS ---
    GotchaRule(
        id="tests_form_and_tagged",
        title="Use TransactionCase + @tagged('post_install', '-at_install') + odoo.tests.Form",
        severity="warning",
        topics=("tests",),
        min_version="16.0",
        keywords=("TransactionCase", "tests.Form", "odoo.tests.Form", "tagged", "assertQueryCount", "hoot"),
        summary="Always import test files in tests/__init__.py. Use @tagged('post_install', '-at_install') so tests run after full registry load. In 18.0+, JS unit tests use Hoot (@odoo/hoot) instead of QUnit.",
        wrong="class TestMyMod(TransactionCase):\n    def test_onchange(self):\n        rec = self.env['my.model'].create({...})  # does NOT trigger @api.onchange!",
        right="from odoo.tests import Form, TransactionCase, tagged\n\n@tagged('post_install', '-at_install')\nclass TestMyMod(TransactionCase):\n    def test_onchange(self):\n        with Form(self.env['my.model']) as f:\n            f.plan_type = 'enterprise'\n            self.assertEqual(f.monthly_price, 299.0)\n            rec = f.save()",
    ),
    # --- PERFORMANCE & DEPLOYMENT ---
    GotchaRule(
        id="perf_no_nplus1",
        title="Eliminate N+1 queries: never call search()/search_count() inside recordset loops",
        severity="critical",
        topics=("performance", "orm"),
        min_version="16.0",
        keywords=("assertQueryCount", "N+1", "search_count", "prefetch", "mapped", "grouped"),
        summary="Calling search(), search_count(), or browse(id) inside `for rec in self:` causes O(N) SQL queries. Batch with `_read_group([('parent_id', 'in', self.ids)], groupby=['parent_id'], aggregates=[...])` or prefetch with `mapped()`.",
        wrong="for order in self:\n    order.cnt = self.env['sale.order'].search_count([('partner_id', '=', order.partner_id.id)])",
        right="counts = dict(self.env['sale.order']._read_group([('partner_id', 'in', self.partner_id.ids)], ['partner_id'], ['__count']))\nfor order in self:\n    order.cnt = counts.get(order.partner_id, 0)",
    ),
    GotchaRule(
        id="deploy_odoo_conf_16plus",
        title="Production odoo.conf: gevent_port (NOT longpolling_port!), worker sizing, proxy_mode, list_db=False",
        severity="critical",
        topics=("deployment", "performance"),
        min_version="16.0",
        keywords=("odoo.conf", "workers", "gevent_port", "longpolling_port", "proxy_mode", "list_db", "limit_memory"),
        summary="Odoo 16.0+ replaced longpolling_port with gevent_port (default 8072). Formula: workers <= 2*CPU + 1 (and ~1 worker per 6 concurrent users), max_cron_threads >= 1, proxy_mode = True behind Nginx, list_db = False in prod, limit_memory_soft < limit_memory_hard in BYTES (e.g. 2147483648 / 2684354560), limit_time_real > limit_time_cpu, db_maxconn >= workers*2.",
        wrong="longpolling_port = 8072\nworkers = 0\nlist_db = True",
        right="workers = 5\nmax_cron_threads = 1\ngevent_port = 8072\nproxy_mode = True\nlist_db = False\nlimit_memory_soft = 2147483648\nlimit_memory_hard = 2684354560\nlimit_time_cpu = 120\nlimit_time_real = 240\ndb_maxconn = 64",
    ),
)


TOPIC_PLAYBOOKS: dict[str, TopicPlaybook] = {
    "orm": TopicPlaybook(
        topic="orm",
        title="Odoo Python ORM & Business Logic",
        summary="Models, fields, computed/inverse/constrains, batch create/write, _read_group, Domain composition, and SQL constraints.",
        checklist=(
            "Decorate create() overrides with @api.model_create_multi and mutate vals_list in a loop.",
            "Always handle multi-recordsets (`for rec in self:`) in methods, computes, and constrains.",
            "Use `_read_group(domain, groupby=[...], aggregates=[...])` (tuple API) instead of deprecated `read_group()`.",
            "Use `models.Constraint(...)` in 19.0+, where `_sql_constraints` is ignored (`_sql_constraints` in <=18.0).",
            "Use `from odoo.fields import Domain` in 19.0+/20.0+ (`odoo.osv` is removed in 20.0!).",
            "Use `odoo.Command` helpers instead of raw x2many tuples.",
        ),
    ),
    "views": TopicPlaybook(
        topic="views",
        title="XML Views, XPath Inheritance & QWeb",
        summary="Modern form/list/kanban/search XML syntax, safe xpath anchoring, and RelaxNG rules.",
        checklist=(
            "Use `<list>` and `view_mode='list,form'` (never `<tree>` in 18.0+).",
            "Use inline Python expressions for `invisible`, `readonly`, `required` (never `attrs=` or `states=`).",
            "Use `<t t-name='card'>` for new kanban views from 18.0. `kanban-box` still works in 18.0 and is gone in 19.0.",
            "Always verify target view arch & xpath expression with `odoo_view(target, version, xpath=...)` before writing XML!",
        ),
    ),
    "owl": TopicPlaybook(
        topic="owl",
        title="OWL 2 Frontend Framework (Components, Widgets, Services, Patches)",
        summary="OWL 2 lifecycle hooks, registries (fields, views, services, systray, actions), and 2-arg patch().",
        checklist=(
            "Import `Component, useState, onWillStart, onMounted` from `@odoo/owl`.",
            "Import `registry` from `@web/core/registry`, `useService` from `@web/core/utils/hooks`, `patch` from `@web/core/utils/patch`.",
            "Use 2-argument `patch(Target.prototype, { ... })` with `super.method(...)`.",
            "Register field widgets as `{ component, supportedTypes, extractProps? }` in `registry.category('fields')`.",
            "Register services as `{ dependencies: ['orm'], start(env, { orm }) { ... } }` in `registry.category('services')`.",
            "Register systray items as `{ Component, isDisplayed? }` in `registry.category('systray')`.",
        ),
    ),
    "assets": TopicPlaybook(
        topic="assets",
        title="Static Assets & Manifest Bundles",
        summary="Registering JS, static QWeb XML templates, and SCSS in `__manifest__.py` asset bundles.",
        checklist=(
            "Put static JS, XML templates, and SCSS under `module/static/src/` and register in `__manifest__.py['assets']['web.assets_backend']`.",
            "NEVER put OWL static XML templates (`<templates xml:space='preserve'>`) in manifest `data`.",
            "Ensure every JS file starts with `/** @odoo-module **/` or uses standard ES module imports in `static/src/`.",
        ),
    ),
    "security": TopicPlaybook(
        topic="security",
        title="Security: ACLs, Record Rules, Privilege Groups & Multi-Company",
        summary="ir.model.access.csv, ir.rule multi-company & owner rules, res.groups / res.groups.privilege.",
        checklist=(
            "Load security XML groups BEFORE `security/ir.model.access.csv` in `__manifest__.py['data']`.",
            "In 19.0+, link `res.groups` to a `res.groups.privilege` via `privilege_id` (NOT removed `category_id`!) and use `user_ids` (NOT `users`) and `res.users.group_ids` (NOT `groups_id`).",
            "Make multi-company `ir.rule` global (no groups) with domain `['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]`.",
            "Never bypass security with `.sudo()` on user-facing queries or controllers.",
        ),
    ),
    "controllers": TopicPlaybook(
        topic="controllers",
        title="HTTP Controllers, Routes & CSRF",
        summary="http.Controller, @http.route types (http / jsonrpc), auth modes, and request.env safety.",
        checklist=(
            "Use `type='jsonrpc'` in 19.0+ (instead of deprecated `type='json'`).",
            "Choose least-privilege `auth`: `'user'` for backend, `'public'` only for unauthenticated endpoints.",
            "Keep `csrf=True` (default) on browser POST endpoints; never leak `.sudo()` data.",
        ),
    ),
    "reports": TopicPlaybook(
        topic="reports",
        title="QWeb PDF Reports, Mail Templates & Scheduled Crons",
        summary="ir.actions.report, web.external_layout, mail.template QWeb syntax, and ir.cron.",
        checklist=(
            "Omit removed `numbercall` and `doall` on `ir.cron` in 18.0+.",
            "Wrap QWeb PDF reports in `web.html_container` -> `t-foreach='docs'` -> `web.external_layout`.",
            "Use `t-out` / `{{ object.x }}` in `mail.template` (never legacy `${object.x}`).",
            "In 19.0+, reports, menus, views and actions use `group_ids` (not `groups_id`).",
        ),
    ),
    "cron": TopicPlaybook(
        topic="cron",
        title="Scheduled Actions (ir.cron) & Batch Processing",
        summary="Configuring ir.cron in 18.0+/19.0+/20.0+ and writing safe, batched cron methods.",
        checklist=(
            "Do NOT include `<field name='numbercall'>` or `<field name='doall'>` in 18.0+.",
            "Use `state='code'`, `interval_number`, `interval_type`, `model_id`.",
            "Batch large datasets and commit/guard properly when processing huge queues.",
        ),
    ),
    "migrations": TopicPlaybook(
        topic="migrations",
        title="Database Migrations & Module Upgrades",
        summary="pre-migrate.py, post-migrate.py, end-migrate.py, idempotent SQL, and upgrade-util.",
        checklist=(
            "`pre-migrate.py` runs BEFORE ORM registry load: use raw SQL (or `odoo.upgrade.util` with `try/except ImportError` SQL fallback).",
            "Make every migration idempotent: check `information_schema.columns` / `column_exists` before `ALTER TABLE`.",
            "Backfill NULL rows in `pre-migrate.py` before a newly `required=True` field adds a `NOT NULL` constraint.",
            "`post-migrate.py` runs AFTER ORM load: use `api.Environment(cr, SUPERUSER_ID, {})` for recomputations and data cleanups.",
        ),
    ),
    "upgrade_util": TopicPlaybook(
        topic="upgrade_util",
        title="Odoo upgrade-util Helpers Reference",
        summary="Standard odoo.upgrade.util functions for renames, view edits, and batch SQL.",
        checklist=(
            "`util.rename_field(cr, model, old, new)` / `util.column_exists(cr, table, col)` / `util.table_exists(cr, table)`.",
            "`util.remove_field(cr, model, field)` / `util.remove_module(cr, module)` / `util.rename_xmlid(cr, old, new)`.",
            "`util.edit_view(cr, xmlid)` context manager for safe XML arch updates.",
            "`util.parallel_execute(cr, queries)` for large-table backfills (>100k rows).",
        ),
    ),
    "tests": TopicPlaybook(
        topic="tests",
        title="Odoo Python & JS Testing (TransactionCase, HttpCase, Form, Hoot)",
        summary="Writing fast, reliable, isolated tests in Odoo 18.0-20.0.",
        checklist=(
            "Import every `test_*.py` module in `tests/__init__.py`.",
            "Decorate test classes with `@tagged('post_install', '-at_install')`.",
            "Use `odoo.tests.Form(self.env['model'])` to test `@api.onchange` and view modifiers.",
            "Use `self.assertQueryCount(N)` to guard against N+1 regressions.",
            "In 19.0+, pass `group_ids` (NOT `groups_id`) when creating test `res.users`.",
            "In 18.0+, write JS unit tests with Hoot (`@odoo/hoot`) in `static/tests/` registered in `web.assets_unit_tests`.",
        ),
    ),
    "performance": TopicPlaybook(
        topic="performance",
        title="Odoo ORM & SQL Performance Engineering",
        summary="Eliminating N+1 queries, leveraging prefetching, _read_group, indexes, and batching.",
        checklist=(
            "Never call `search()`, `search_count()`, or `browse(single_id)` inside `for rec in self:`.",
            "Use `_read_group` for counts and sums across parent/partner IDs.",
            "Add `index=True` (or `'btree_not_null'`) on frequently filtered FK/code columns.",
            "Verify query counts with `with self.assertQueryCount(max_queries):` after `self.env.invalidate_all()`.",
        ),
    ),
    "deployment": TopicPlaybook(
        topic="deployment",
        title="Production Deployment & odoo.conf Hardening",
        summary="Worker sizing, memory/time limits, gevent websocket port, Nginx proxy_mode, and DB pool tuning.",
        checklist=(
            "Multiprocessing workers: `workers = min(2 * CPUs + 1, max(4, expected_concurrent_users // 6 + 1))`.",
            "Set `max_cron_threads = 1` (or 2 for heavy cron workloads).",
            "Use `gevent_port = 8072` (NOT removed `longpolling_port`!).",
            "Behind Nginx/reverse proxy: set `proxy_mode = True`, `list_db = False`, and explicit `dbfilter`.",
            "Memory limits in BYTES: `limit_memory_soft` (e.g. 2 GiB = `2147483648`) < `limit_memory_hard` (e.g. 2.5 GiB = `2684354560`).",
            "Timeouts: `limit_time_cpu` (e.g. 120s) < `limit_time_real` (e.g. 240s-600s); `db_maxconn` >= `workers * 2` (typically 64).",
        ),
    ),
}

TOPIC_ALIASES: dict[str, str] = {
    "python": "orm",
    "model": "orm",
    "models": "orm",
    "fields": "orm",
    "domain": "orm",
    "xml": "views",
    "xpath": "views",
    "kanban": "views",
    "qweb": "views",
    "js": "owl",
    "javascript": "owl",
    "frontend": "owl",
    "widget": "owl",
    "systray": "owl",
    "static": "assets",
    "bundle": "assets",
    "acl": "security",
    "groups": "security",
    "rules": "security",
    "routes": "controllers",
    "http": "controllers",
    "api": "controllers",
    "mail": "reports",
    "email": "reports",
    "pdf": "reports",
    "upgrade": "migrations",
    "migration": "migrations",
    "testing": "tests",
    "hoot": "tests",
    "perf": "performance",
    "n+1": "performance",
    "deploy": "deployment",
    "config": "deployment",
    "odoo.conf": "deployment",
    "owl_js": "owl",
    "reports_mail_cron": "reports",
}


def resolve_topic(topic: str) -> str:
    """The topic of a word, also when it is in the plural (`domains`) or in the singular (`controller`)."""
    key = topic.strip().lower()
    for word in (key, key.removesuffix("s"), f"{key}s"):
        if word in TOPIC_PLAYBOOKS or word in TOPIC_ALIASES:
            return TOPIC_ALIASES.get(word, word)
    return key


# These keywords are also words in the names of models (`loyalty.card`, `ir.model.fields`), functions or fields that
# have nothing to do with the rule. They count only where they stand alone.
_COMMON_WORDS = frozenset(
    {
        "aggregate",
        "assets",
        "card",
        "check",
        "controller",
        "data",
        "domain",
        "expression",
        "fields",
        "filter",
        "group",
        "group_id",
        "list",
        "manifest",
        "orm",
        "patch",
        "product",
        "readonly",
        "registry",
        "required",
        "search",
        "security",
        "services",
        "states",
        "tree",
        "unique",
        "users",
        "widget",
    }
)
# The model in `res.partner.category_id`. A path in code, such as `self.env` or `line.order_id`, is none.
_MODEL_NAME = re.compile(r"(?!self\.)[a-z0-9]+(\.[a-z0-9]+)+")


def _stands_alone(text: str, term: str) -> bool:
    """`sale.order.line` is one word: it has no "order", and neither "line" nor "sale.order" stands alone in it."""
    return re.search(rf"(?<!\w)(?<!\w\.){re.escape(term)}(?!\w)(?!\.\w)", text, re.IGNORECASE) is not None


def _has_keyword(text: str, keyword: str, models: tuple[str, ...]) -> bool:
    """Whether the text has the keyword, alone or in a dotted name such as `product.template.detailed_type`.

    There the spelling counts: `fields.Domain` is the class, `mail.alias.domain` a model. And when the rule is about
    some models, the field of another model (`res.partner.category_id`) is not meant.
    """
    # People write "sql constraints" and "patches". But "groups" are user groups, and the rules are about grouping.
    words = [keyword, f"{keyword}s", f"{keyword}es"] if keyword.isalpha() and keyword != "group" else [keyword]
    if any(_stands_alone(text, word) for word in words):
        return True
    if "." in keyword or keyword in _COMMON_WORDS:
        return False
    end = r"(?!\w|\.\w)" if keyword == "create" else r"(?!\w)"  # `helpdesk.create.fsm.task` is a model
    fronts = [m[1].rstrip(".") for m in re.finditer(rf"(?<!\w)((?:\w+\.)*){re.escape(keyword)}{end}", text)]
    return any(not models or front in models or not _MODEL_NAME.fullmatch(front) for front in fronts)


def get_matching_gotchas(
    version: str,
    *,
    models: list[str] | None = None,
    topics: list[str] | None = None,
    query: str = "",
    limit: int = 4,
) -> list[GotchaRule]:
    """Return high-signal version-applicable gotchas matching models, topics, or query text."""
    model_set = {m.strip().lower() for m in (models or []) if m}
    topic_set = {resolve_topic(t) for t in (topics or []) if t}

    scored: list[tuple[int, GotchaRule]] = []
    for rule in GOTCHA_RULES:
        if not rule.applies_to(version):
            continue
        score = 0
        if model_set and any(m.lower() in model_set for m in rule.models):
            score += 10
        # A rule about other models than the ones in question needs more than the same topic.
        if any(t in topic_set for t in rule.topics) and (score or not (model_set and rule.models)):
            score += 5
        if query:
            if any(_has_keyword(query, k, rule.models) for k in rule.keywords):
                score += 6
            if any(_stands_alone(query, m) for m in rule.models):
                score += 8
        if score > 0:
            sev_bonus = 2 if rule.severity == "critical" else (1 if rule.severity == "warning" else 0)
            scored.append((score + sev_bonus, rule))

    scored.sort(key=lambda pair: (-pair[0], pair[1].id))
    return [r for _, r in scored[:limit]]


def format_inline_gotchas(rules: list[GotchaRule], version: str) -> str:
    """Format compact inline gotcha warnings to append to structured MCP tool output."""
    if not rules:
        return ""
    lines = ["", f"### Version {version} Gotchas"]
    for r in rules:
        tag = r.severity.upper()
        lines.append(f"- **[{tag}] {r.title}**: {r.summary}")
        if r.right:
            first_line = r.right.splitlines()[0]
            if len(r.right.splitlines()) == 1:
                lines.append(f"  - Pattern: `{first_line}`")
    return "\n".join(lines)


def render_guide(topic: str, version: str, context: str = "") -> str:
    """Render a full version-exact engineering guide for `odoo_guide(topic, version)`."""
    resolved = resolve_topic(topic)
    pb = TOPIC_PLAYBOOKS.get(resolved)

    if pb is None:
        # Search across all gotchas if caller passed a free-form query
        matches = get_matching_gotchas(version, query=f"{topic} {context}", limit=8)
        avail = ", ".join(sorted(TOPIC_PLAYBOOKS.keys()))
        lines = [
            f"# Odoo {version} Guide Search: `{topic}`",
            "",
            f"Available topics: {avail}",
            "",
        ]
        if not matches:
            lines.append("No matching gotchas found. Pick one of the topics above.")
            return "\n".join(lines)
        for r in matches:
            lines.extend(_format_rule_full(r))
        return "\n".join(lines)

    rules = [r for r in GOTCHA_RULES if r.applies_to(version) and resolved in r.topics]
    if context:
        extra = get_matching_gotchas(version, query=context, limit=4)
        seen = {r.id for r in rules}
        for r in extra:
            if r.id not in seen:
                rules.append(r)

    lines = [
        f"# Odoo {version} Engineering Guide: {pb.title}",
        "",
        pb.summary,
        "",
        "## Checklist",
        "",
    ]
    for item in pb.checklist:
        lines.append(f"- {item}")

    if rules:
        lines.extend(["", f"## Critical Gotchas & Canonical Patterns (Odoo {version})", ""])
        for r in rules:
            lines.extend(_format_rule_full(r))

    return "\n".join(lines)


def _format_rule_full(r: GotchaRule) -> list[str]:
    out = [
        f"### [{r.severity.upper()}] {r.title} (`{r.min_version}+`)",
        r.summary,
    ]
    if r.wrong:
        out.extend(["", "Avoid:", "```python", r.wrong, "```"])
    if r.right:
        out.extend(["", "Canonical:", "```python", r.right, "```"])
    out.append("")
    return out
