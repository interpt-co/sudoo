"""Version-aware Odoo engineering playbooks and inline gotcha registry.

Covers every layer of Odoo development (16.0 through 20.0):
- orm, views, owl, assets, security, controllers, reports, cron, mail,
  migrations, upgrade_util, tests, performance, deployment.

Used both by `odoo_guide(topic, version)` and for automatic inline gotcha injection
inside `odoo_model`, `odoo_view`, `odoo_frontend`, `odoo_security`, `odoo_artifacts`,
and `odoo_check_module`.

What changed from one version to the next is not written here, but in the change lists in `data/`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sudoo.knowledge.loader import BUNDLED_DATA_DIR, bundled_rules
from sudoo.knowledge.rules import GotchaRule, _ver_num


@dataclass(frozen=True)
class TopicPlaybook:
    """Structured developer reference for one Odoo domain topic."""

    topic: str
    title: str
    summary: str
    checklist: tuple[str, ...]  # only what is true in every version, the rest comes from the change lists


# Good practice that did not come with a new version.
_PRACTICES: tuple[GotchaRule, ...] = (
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
        id="orm_command_helpers",
        title="Prefer Command helpers for x2many mutations",
        severity="tip",
        topics=("orm", "tests"),
        min_version="16.0",
        keywords=("Command", "One2many", "Many2many", "order_line"),
        summary="Use Command.create/update/delete/unlink/link/clear/set instead of magic tuples (0, 0, ...), (4, id), (6, 0, ids).",
        wrong="vals = {'tag_ids': [(6, 0, [t1.id, t2.id])]}",
        right="from odoo import Command\nvals = {'tag_ids': [Command.set([t1.id, t2.id])]}",
    ),
    # --- SECURITY ---
    GotchaRule(
        id="sec_multicompany_rule",
        title="Multi-company ir.rule MUST be global (no groups) and use company_ids",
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
        max_version="19.0",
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
        summary="Calling .sudo() bypasses the access rights AND the record rules, also the one that keeps companies apart. Keep the user's env, or check the rights first and use sudo() only for the one technical write.",
        wrong="return request.env['my.secret'].sudo().search_count([])",
        right="return request.env['my.secret'].search_count([])",
    ),
    # --- OWL / JS / ASSETS ---
    GotchaRule(
        id="owl_systray_and_service",
        title="Systray items & services registration contract",
        severity="warning",
        topics=("owl",),
        min_version="16.0",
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
    # --- CRON / REPORTS / MAIL ---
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
        summary="ir.actions.report.report_name must match the module-prefixed QWeb template id.",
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
        keywords=("TransactionCase", "tests.Form", "odoo.tests.Form", "tagged", "assertQueryCount"),
        summary="Always import test files in tests/__init__.py. Use @tagged('post_install', '-at_install') so tests run after full registry load.",
        wrong="class TestMyMod(TransactionCase):\n    def test_onchange(self):\n        rec = self.env['my.model'].create({...})  # does NOT trigger @api.onchange!",
        right="from odoo.tests import Form, TransactionCase, tagged\n\n@tagged('post_install', '-at_install')\nclass TestMyMod(TransactionCase):\n    def test_onchange(self):\n        with Form(self.env['my.model']) as f:\n            f.plan_type = 'enterprise'\n            self.assertEqual(f.monthly_price, 299.0)\n            rec = f.save()",
    ),
    # --- PERFORMANCE & DEPLOYMENT ---
    GotchaRule(
        id="perf_no_nplus1",
        title="Eliminate N+1 queries: never call search()/search_count() inside recordset loops",
        severity="critical",
        topics=("performance", "orm"),
        min_version="17.0",
        keywords=("assertQueryCount", "N+1", "search_count", "prefetch", "mapped", "grouped"),
        summary="Calling search(), search_count(), or browse(id) inside `for rec in self:` causes O(N) SQL queries. Batch with `_read_group([('parent_id', 'in', self.ids)], groupby=['parent_id'], aggregates=[...])` or prefetch with `mapped()`.",
        wrong="for order in self:\n    order.cnt = self.env['sale.order'].search_count([('partner_id', '=', order.partner_id.id)])",
        right="counts = dict(self.env['sale.order']._read_group([('partner_id', 'in', self.partner_id.ids)], ['partner_id'], ['__count']))\nfor order in self:\n    order.cnt = counts.get(order.partner_id, 0)",
    ),
    GotchaRule(
        id="perf_no_nplus1_16",
        title="Eliminate N+1 queries: never call search()/search_count() inside recordset loops",
        severity="critical",
        topics=("performance", "orm"),
        max_version="16.0",
        keywords=("assertQueryCount", "N+1", "search_count", "prefetch", "mapped", "grouped"),
        summary="Calling search(), search_count(), or browse(id) inside `for rec in self:` causes O(N) SQL queries. Count for all records at once with `read_group()` or prefetch with `mapped()`.",
        wrong="for order in self:\n    order.cnt = self.env['sale.order'].search_count([('partner_id', '=', order.partner_id.id)])",
        right="rows = self.env['sale.order'].read_group([('partner_id', 'in', self.partner_id.ids)], ['partner_id'], ['partner_id'])\ncounts = {row['partner_id'][0]: row['partner_id_count'] for row in rows}\nfor order in self:\n    order.cnt = counts.get(order.partner_id.id, 0)",
    ),
    GotchaRule(
        id="deploy_odoo_conf_16plus",
        title="Production odoo.conf: gevent_port (NOT longpolling_port!), worker sizing, proxy_mode, list_db=False",
        severity="critical",
        topics=("deployment", "performance"),
        min_version="16.0",
        keywords=("odoo.conf", "workers", "gevent_port", "longpolling_port", "proxy_mode", "list_db", "limit_memory"),
        summary="gevent_port (default 8072) is the name since 16.0, longpolling_port is the old one. Formula: workers <= 2*CPU + 1 (and ~1 worker per 6 concurrent users), max_cron_threads >= 1, proxy_mode = True behind Nginx, list_db = False in prod, limit_memory_soft < limit_memory_hard in BYTES (e.g. 2147483648 / 2684354560), limit_time_real > limit_time_cpu, db_maxconn >= workers*2.",
        wrong="longpolling_port = 8072\nworkers = 0\nlist_db = True",
        right="workers = 5\nmax_cron_threads = 1\ngevent_port = 8072\nproxy_mode = True\nlist_db = False\nlimit_memory_soft = 2147483648\nlimit_memory_hard = 2684354560\nlimit_time_cpu = 120\nlimit_time_real = 240\ndb_maxconn = 64",
    ),
)

GOTCHA_RULES: tuple[GotchaRule, ...] = (*bundled_rules(), *_PRACTICES)
RULE_BY_ID = {rule.id: rule for rule in GOTCHA_RULES}


def advice(rule_id: str, vnum: float) -> str:
    """What to write in this version, on either side of a change."""
    rule = RULE_BY_ID[rule_id]
    return rule.do if vnum >= _ver_num(rule.min_version) else rule.before


def changed_by(rule_id: str, vnum: float) -> GotchaRule | None:
    """The rule when it holds in this version, or None when the old form is still right."""
    rule = RULE_BY_ID[rule_id]
    return rule if _ver_num(rule.min_version) <= vnum <= _ver_num(rule.max_version) else None


TOPIC_PLAYBOOKS: dict[str, TopicPlaybook] = {
    "orm": TopicPlaybook(
        topic="orm",
        title="Odoo Python ORM & Business Logic",
        summary="Models, fields, computed/inverse/constrains, batch create/write, grouping, domains, and SQL constraints.",
        checklist=(
            "Decorate create() overrides with @api.model_create_multi and mutate vals_list in a loop.",
            "Always handle multi-recordsets (`for rec in self:`) in methods, computes, and constrains.",
            "Use `odoo.Command` helpers instead of raw x2many tuples.",
        ),
    ),
    "views": TopicPlaybook(
        topic="views",
        title="XML Views, XPath Inheritance & QWeb",
        summary="Form/list/kanban/search XML syntax, safe xpath anchoring, and RelaxNG rules.",
        checklist=(
            "Always verify target view arch & xpath expression with `odoo_view(target, version, xpath=...)` before writing XML!",
        ),
    ),
    "owl": TopicPlaybook(
        topic="owl",
        title="OWL Frontend Framework (Components, Widgets, Services, Patches)",
        summary="Components, registries (fields, views, services, systray, actions), and patch().",
        checklist=(
            "Import `Component`, `onWillStart` and `onMounted` from `@odoo/owl`.",
            "Import `registry` from `@web/core/registry`, `useService` from `@web/core/utils/hooks`, `patch` from `@web/core/utils/patch`.",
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
        ),
    ),
    "security": TopicPlaybook(
        topic="security",
        title="Security: Access Rights, Record Rules, Privilege Groups & Multi-Company",
        summary="Who may read and change which records: user groups, access rights per model, rules per record.",
        checklist=(
            "In `__manifest__.py['data']`, list the XML file with the groups BEFORE the file with the access rights.",
            "Records with a company need a rule for everybody, without a group, on `company_ids`, that also lets records without a company through.",
            "Never bypass security with `.sudo()` on user-facing queries or controllers.",
        ),
    ),
    "controllers": TopicPlaybook(
        topic="controllers",
        title="HTTP Controllers, Routes & CSRF",
        summary="http.Controller, @http.route types, auth modes, and request.env safety.",
        checklist=(
            "Choose least-privilege `auth`: `'user'` for backend, `'public'` only for unauthenticated endpoints.",
            "Keep `csrf=True` (default) on browser POST endpoints; never leak `.sudo()` data.",
        ),
    ),
    "reports": TopicPlaybook(
        topic="reports",
        title="QWeb PDF Reports, Mail Templates & Scheduled Crons",
        summary="ir.actions.report, web.external_layout, mail.template QWeb syntax, and ir.cron.",
        checklist=(
            "Wrap QWeb PDF reports in `web.html_container` -> `t-foreach='docs'` -> `web.external_layout`.",
            "Use `t-out` / `{{ object.x }}` in `mail.template` (never legacy `${object.x}`).",
        ),
    ),
    "cron": TopicPlaybook(
        topic="cron",
        title="Scheduled Actions (ir.cron) & Batch Processing",
        summary="Declaring ir.cron records and writing safe, batched cron methods.",
        checklist=(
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
        title="Odoo Python & JS Testing (TransactionCase, HttpCase, Form)",
        summary="Writing fast, reliable, isolated tests.",
        checklist=(
            "Import every `test_*.py` module in `tests/__init__.py`.",
            "Decorate test classes with `@tagged('post_install', '-at_install')`.",
            "Use `odoo.tests.Form(self.env['model'])` to test `@api.onchange` and view modifiers.",
            "Use `self.assertQueryCount(N)` to guard against N+1 regressions.",
        ),
    ),
    "performance": TopicPlaybook(
        topic="performance",
        title="Odoo ORM & SQL Performance Engineering",
        summary="Eliminating N+1 queries, prefetching, grouping in SQL, indexes, and batching.",
        checklist=(
            "Never call `search()`, `search_count()`, or `browse(single_id)` inside `for rec in self:`.",
            "Count and sum for all records at once, grouped in SQL, not record by record.",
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
            "Use `gevent_port = 8072`, not the old name `longpolling_port`.",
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

    # With the same score the latest version comes first, and then the order of the list, which starts with what counts.
    scored.sort(key=lambda pair: (-pair[0], -_ver_num(pair[1].min_version)))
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

    in_topic = [r for r in GOTCHA_RULES if resolved in r.topics]
    rules = [r for r in in_topic if r.applies_to(version)]
    changed_here = _changes_in(version, rules)
    if resolved == "migrations":  # an upgrade goes version by version, so the older changes are in the older guides
        rules = [r for r in rules if r in changed_here or not r.do]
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
    advice = changed_here if resolved == "migrations" else in_topic
    lines.extend(f"- {item}" for item in (*pb.checklist, *_advice_for(version, advice)))
    if resolved == "migrations":
        lines.extend(["", _upgrade_note(version)])

    if rules:
        lines.extend(["", f"## Critical Gotchas & Canonical Patterns (Odoo {version})", ""])
        for r in rules:
            lines.extend(_format_rule_full(r))

    return "\n".join(lines)


def _advice_for(version: str, rules: list[GotchaRule]) -> list[str]:
    """What to write in this version, for everything that changed between versions."""
    vn = _ver_num(version)
    lines = (r.do if r.applies_to(version) else r.before if vn < _ver_num(r.min_version) else "" for r in rules)
    return list(dict.fromkeys(line for line in lines if line))


def _changes_in(version: str, rules: list[GotchaRule]) -> list[GotchaRule]:
    """The rules that came with this version."""
    return [r for r in rules if r.do and _ver_num(r.min_version) == _ver_num(version)]


def _upgrade_note(version: str) -> str:
    older = f"{int(_ver_num(version)) - 1}.0"
    if not (BUNDLED_DATA_DIR / f"{older}_to_{version}.yaml").is_file():
        return (
            f"sudoo has no list of what changed from {older} to {version}. Compare the two versions with `odoo_diff`."
        )
    return (
        f"The changes in this guide are the ones from {older} to {version}. An upgrade from an older version goes "
        f"through every version in between, so read the guide of each of them, and compare the models and views of "
        f"your module with `odoo_diff`."
    )


def _format_rule_full(r: GotchaRule) -> list[str]:
    versions = f"{r.min_version}+" if r.max_version == "99.0" else f"{r.min_version} to {r.max_version}"
    out = [
        f"### [{r.severity.upper()}] {r.title} (`{versions}`)",
        r.summary,
    ]
    if r.wrong:
        out.extend(["", "Avoid:", "```python", r.wrong, "```"])
    if r.right:
        out.extend(["", "Canonical:", "```python", r.right, "```"])
    out.append("")
    return out
