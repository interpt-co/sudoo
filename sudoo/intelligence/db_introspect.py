"""Database introspection: extract Studio customizations and runtime state from PostgreSQL."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any

from lxml import etree

# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class StudioFieldDef:
    """A Studio-created field extracted from the database."""

    name: str
    model: str
    field_type: str
    relation: str = ""
    related: str = ""
    compute: str = ""
    depends: str = ""
    required: bool = False
    readonly: bool = False
    store: bool = True
    selection_keys: list[str] = field(default_factory=list)
    domain: str = ""
    state: str = ""  # 'manual' for Studio fields


@dataclass
class StudioViewDef:
    """A Studio-created view extracted from the database."""

    db_id: int
    name: str
    model: str
    view_type: str
    arch_db: str
    inherit_xml_id: str = ""
    priority: int = 16
    active: bool = True
    xml_id: str = ""
    xpath_expressions: list[str] = field(default_factory=list)
    field_references: list[str] = field(default_factory=list)
    position_operations: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class StudioServerAction:
    """A Studio-created server action."""

    db_id: int
    name: str
    model_name: str
    state: str  # 'code', 'object_write', 'object_create', etc.
    code: str = ""
    xml_id: str = ""
    field_references: list[str] = field(default_factory=list)
    method_calls: list[str] = field(default_factory=list)
    env_refs: list[str] = field(default_factory=list)


@dataclass
class StudioAutomation:
    """A Studio-created automated action."""

    db_id: int
    name: str
    model_name: str
    trigger: str = ""
    trigger_field_names: list[str] = field(default_factory=list)
    filter_domain: str = ""
    filter_pre_domain: str = ""
    xml_id: str = ""
    active: bool = True


@dataclass
class StudioWindowAction:
    """A Studio-created window action."""

    db_id: int
    name: str
    res_model: str
    domain: str = ""
    context: str = ""
    xml_id: str = ""


@dataclass
class StudioRecordRule:
    """A Studio-created record rule."""

    db_id: int
    name: str
    model_name: str
    domain_force: str = ""
    active: bool = True
    xml_id: str = ""


@dataclass
class StudioFilter:
    """A Studio-created filter."""

    db_id: int
    name: str
    model_id: str
    domain: str = ""
    context: str = ""
    xml_id: str = ""


@dataclass
class StudioMailTemplate:
    """A Studio-created mail template."""

    db_id: int
    name: str
    model: str
    body_html: str = ""
    subject: str = ""
    xml_id: str = ""
    field_references: list[str] = field(default_factory=list)


@dataclass
class StudioModel:
    """A Studio-created custom model."""

    model: str
    name: str
    state: str = "manual"
    transient: bool = False


@dataclass
class RuntimeFieldInfo:
    """Runtime field info from the database."""

    name: str
    model: str
    ttype: str
    relation: str = ""
    required: bool = False
    readonly: bool = False
    store: bool = True
    state: str = ""
    related: str = ""
    compute: str = ""
    depends: str = ""


@dataclass
class StudioCustomizations:
    """Container for all Studio customizations extracted from a database."""

    database: str
    odoo_version: str = ""
    fields: list[StudioFieldDef] = field(default_factory=list)
    views: list[StudioViewDef] = field(default_factory=list)
    server_actions: list[StudioServerAction] = field(default_factory=list)
    automations: list[StudioAutomation] = field(default_factory=list)
    window_actions: list[StudioWindowAction] = field(default_factory=list)
    record_rules: list[StudioRecordRule] = field(default_factory=list)
    filters: list[StudioFilter] = field(default_factory=list)
    mail_templates: list[StudioMailTemplate] = field(default_factory=list)
    custom_models: list[StudioModel] = field(default_factory=list)

    @property
    def fields_by_model(self) -> dict[str, list[StudioFieldDef]]:
        result: dict[str, list[StudioFieldDef]] = {}
        for f in self.fields:
            result.setdefault(f.model, []).append(f)
        return result

    @property
    def views_by_model(self) -> dict[str, list[StudioViewDef]]:
        result: dict[str, list[StudioViewDef]] = {}
        for v in self.views:
            result.setdefault(v.model, []).append(v)
        return result

    @property
    def total_records(self) -> int:
        return (
            len(self.fields)
            + len(self.views)
            + len(self.server_actions)
            + len(self.automations)
            + len(self.window_actions)
            + len(self.record_rules)
            + len(self.filters)
            + len(self.mail_templates)
            + len(self.custom_models)
        )


@dataclass
class RuntimeModelState:
    """Container for runtime model/field state from a database."""

    database: str
    odoo_version: str = ""
    models: dict[str, list[RuntimeFieldInfo]] = field(default_factory=dict)
    installed_modules: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Parsing helpers (reusable by studio_analyzer and runtime_checker)
# ---------------------------------------------------------------------------


def parse_domain_expression(domain_str: str) -> list[tuple[str, str, Any]]:
    """Parse a domain string into a list of (field, operator, value) tuples.

    Extracts leaf tuples from Odoo domain expressions, ignoring '&', '|', '!' operators.
    Returns empty list if parsing fails.
    """
    if not domain_str or not domain_str.strip():
        return []

    try:
        domain = ast.literal_eval(domain_str.strip())
    except (ValueError, SyntaxError):
        return []

    if not isinstance(domain, list):
        return []

    leaves: list[tuple[str, str, Any]] = []
    for item in domain:
        if isinstance(item, (tuple, list)) and len(item) == 3:
            field_name, operator, value = item
            if isinstance(field_name, str) and isinstance(operator, str):
                leaves.append((field_name, operator, value))
    return leaves


def parse_view_xpaths(arch_db: str) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Parse a view arch to extract xpath expressions, field references, and position operations.

    Returns:
        (xpath_expressions, field_references, [(xpath, position)])
    """
    xpath_expressions: list[str] = []
    field_references: list[str] = []
    position_operations: list[tuple[str, str]] = []

    if not arch_db or not arch_db.strip():
        return xpath_expressions, field_references, position_operations

    try:
        root = etree.fromstring(arch_db.encode() if isinstance(arch_db, str) else arch_db)
    except etree.XMLSyntaxError:
        try:
            root = etree.fromstring(f"<data>{arch_db}</data>".encode())
        except etree.XMLSyntaxError:
            return xpath_expressions, field_references, position_operations

    # Extract xpath elements
    for xpath_elem in root.iter("xpath"):
        expr = xpath_elem.get("expr", "")
        position = xpath_elem.get("position", "inside")
        if expr:
            xpath_expressions.append(expr)
            position_operations.append((expr, position))

    # Extract all field references (including inside xpath blocks)
    for field_elem in root.iter("field"):
        name = field_elem.get("name", "")
        if name and name not in field_references:
            field_references.append(name)

    # Also check for field references in xpath expressions themselves
    for expr in xpath_expressions:
        match = re.findall(r"""@name=['"]([\w.]+)['"]""", expr)
        for field_name in match:
            if field_name not in field_references:
                field_references.append(field_name)

    return xpath_expressions, field_references, position_operations


def parse_python_code_refs(code: str) -> tuple[list[str], list[str], list[str]]:
    """Parse Python code to extract field references, method calls, and env model refs.

    Returns:
        (field_references, method_calls, env_model_refs)
    """
    field_references: list[str] = []
    method_calls: list[str] = []
    env_refs: list[str] = []

    if not code or not code.strip():
        return field_references, method_calls, env_refs

    try:
        tree = ast.parse(code)
    except SyntaxError:
        # Fall back to regex for partial/broken code
        return _parse_python_code_refs_regex(code)

    for node in ast.walk(tree):
        # record.field_name or self.field_name
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in ("record", "records", "self", "rec"):
                if not node.attr.startswith("_"):
                    if node.attr not in field_references:
                        field_references.append(node.attr)

        # record.method_name() or self.method_name()
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name):
                if node.func.value.id in ("record", "records", "self", "rec"):
                    if node.func.attr not in method_calls:
                        method_calls.append(node.func.attr)

        # self.env['model.name'] or env['model.name']
        if isinstance(node, ast.Subscript):
            value = node.value
            is_env = False
            # env['model']
            if isinstance(value, ast.Name) and value.id == "env":
                is_env = True
            # self.env['model']
            elif isinstance(value, ast.Attribute) and value.attr == "env":
                if isinstance(value.value, ast.Name) and value.value.id == "self":
                    is_env = True

            if is_env and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                if node.slice.value not in env_refs:
                    env_refs.append(node.slice.value)

    return field_references, method_calls, env_refs


def _parse_python_code_refs_regex(code: str) -> tuple[list[str], list[str], list[str]]:
    """Fallback regex-based parser for Python code that doesn't parse with ast."""
    field_references: list[str] = []
    method_calls: list[str] = []
    env_refs: list[str] = []

    # record.field_name patterns
    for match in re.finditer(r"(?:record|records|self|rec)\.(\w+)", code):
        attr = match.group(1)
        if not attr.startswith("_") and attr not in field_references:
            field_references.append(attr)

    # method calls: record.method()
    for match in re.finditer(r"(?:record|records|self|rec)\.(\w+)\s*\(", code):
        method = match.group(1)
        if method not in method_calls:
            method_calls.append(method)

    # Remove method calls from field references (they overlap)
    field_references = [f for f in field_references if f not in method_calls]

    # env['model.name'] patterns
    for match in re.finditer(r"""env\s*\[\s*['"]([\w.]+)['"]\s*\]""", code):
        model = match.group(1)
        if model not in env_refs:
            env_refs.append(model)

    return field_references, method_calls, env_refs


def parse_template_field_refs(body: str, subject: str = "") -> list[str]:
    """Extract field references from mail template body and subject.

    Looks for patterns like:
    - {{object.field_name}}
    - ${object.field_name}
    - t-esc="object.field_name"
    - t-field="object.field_name"
    - t-value="object.field_name"
    """
    refs: list[str] = []
    text = f"{body or ''} {subject or ''}"

    if not text.strip():
        return refs

    # {{object.field}} or {{object.field.subfield}}
    for match in re.finditer(r"\{\{.*?object\.(\w+(?:\.\w+)*).*?\}\}", text):
        ref = match.group(1)
        if ref not in refs:
            refs.append(ref)

    # ${object.field} or ${object.field.subfield}
    for match in re.finditer(r"\$\{.*?object\.(\w+(?:\.\w+)*).*?\}", text):
        ref = match.group(1)
        if ref not in refs:
            refs.append(ref)

    # t-esc="object.field" or t-field="object.field" or t-value="object.field"
    for match in re.finditer(r't-(?:esc|field|value)\s*=\s*["\'](?:object|doc|o)\.(\w+(?:\.\w+)*?)["\']', text):
        ref = match.group(1)
        if ref not in refs:
            refs.append(ref)

    return refs


# ---------------------------------------------------------------------------
# Database introspection functions
# ---------------------------------------------------------------------------


def _get_studio_xmlids(cur) -> dict[str, tuple[str, int]]:
    """Get all Studio-created xmlids: {xmlid: (model, res_id)}."""
    cur.execute("""
        SELECT CONCAT(module, '.', name) AS xmlid, model, res_id
        FROM ir_model_data
        WHERE module = 'studio_customization'
          AND res_id IS NOT NULL
    """)
    result: dict[str, tuple[str, int]] = {}
    for row in cur.fetchall():
        result[row[0]] = (row[1], row[2])
    return result


def _build_xmlid_lookup(cur, model: str, res_ids: list[int]) -> dict[int, str]:
    """Build a reverse lookup: res_id → xmlid for a given model."""
    if not res_ids:
        return {}
    cur.execute(
        """
        SELECT res_id, CONCAT(module, '.', name) AS xmlid
        FROM ir_model_data
        WHERE model = %s AND res_id = ANY(%s)
        ORDER BY module = 'studio_customization' DESC
    """,
        (model, res_ids),
    )
    result: dict[int, str] = {}
    for row in cur.fetchall():
        if row[0] not in result:  # First match wins (studio_customization first)
            result[row[0]] = row[1]
    return result


def _extract_studio_fields(cur) -> list[StudioFieldDef]:
    """Extract Studio-created fields from ir_model_fields."""
    cur.execute("""
        SELECT f.name, f.model, f.ttype, f.relation,
               f.related, f.compute, f.depends,
               f.required, f.readonly, f.store,
               f.selection_ids, f.domain, f.state
        FROM ir_model_fields f
        WHERE f.state = 'manual'
          AND (f.name LIKE 'x_studio_%%'
               OR f.id IN (
                   SELECT res_id FROM ir_model_data
                   WHERE module = 'studio_customization'
                     AND model = 'ir.model.fields'
               ))
    """)
    fields: list[StudioFieldDef] = []
    for row in cur.fetchall():
        fields.append(
            StudioFieldDef(
                name=row[0],
                model=row[1],
                field_type=row[2] or "",
                relation=row[3] or "",
                related=row[4] or "",
                compute=row[5] or "",
                depends=row[6] or "",
                required=bool(row[7]),
                readonly=bool(row[8]),
                store=bool(row[9]) if row[9] is not None else True,
                domain=row[11] or "",
                state=row[12] or "",
            )
        )
    return fields


def _extract_studio_views(cur) -> list[StudioViewDef]:
    """Extract Studio-created views from ir_ui_view."""
    cur.execute("""
        SELECT v.id, v.name, COALESCE(v.model, ''), v.type,
               COALESCE(v.arch_db, ''),
               COALESCE(pv.xml_id, ''),
               v.priority, v.active,
               COALESCE(imd.xmlid, '')
        FROM ir_ui_view v
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xml_id
            FROM ir_model_data
            WHERE model = 'ir.ui.view'
        ) pv ON pv.res_id = v.inherit_id
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xmlid
            FROM ir_model_data
            WHERE model = 'ir.ui.view'
        ) imd ON imd.res_id = v.id
        WHERE v.id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'studio_customization'
              AND model = 'ir.ui.view'
        )
    """)
    views: list[StudioViewDef] = []
    for row in cur.fetchall():
        arch_db = row[4]
        xpaths, field_refs, pos_ops = parse_view_xpaths(arch_db)
        views.append(
            StudioViewDef(
                db_id=row[0],
                name=row[1] or "",
                model=row[2],
                view_type=row[3] or "",
                arch_db=arch_db,
                inherit_xml_id=row[5],
                priority=row[6] or 16,
                active=bool(row[7]) if row[7] is not None else True,
                xml_id=row[8],
                xpath_expressions=xpaths,
                field_references=field_refs,
                position_operations=pos_ops,
            )
        )
    return views


def _extract_studio_server_actions(cur) -> list[StudioServerAction]:
    """Extract Studio-created server actions."""
    cur.execute("""
        SELECT sa.id, COALESCE(sa.name, ''), COALESCE(m.model, ''),
               sa.state, COALESCE(sa.code, ''),
               COALESCE(imd.xmlid, '')
        FROM ir_actions_server sa
        LEFT JOIN ir_model m ON m.id = sa.model_id
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xmlid
            FROM ir_model_data
            WHERE model = 'ir.actions.server'
        ) imd ON imd.res_id = sa.id
        WHERE sa.id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'studio_customization'
              AND model = 'ir.actions.server'
        )
    """)
    actions: list[StudioServerAction] = []
    for row in cur.fetchall():
        code = row[4]
        field_refs, method_calls, env_refs = parse_python_code_refs(code)
        actions.append(
            StudioServerAction(
                db_id=row[0],
                name=row[1],
                model_name=row[2],
                state=row[3] or "",
                code=code,
                xml_id=row[5],
                field_references=field_refs,
                method_calls=method_calls,
                env_refs=env_refs,
            )
        )
    return actions


def _extract_studio_automations(cur) -> list[StudioAutomation]:
    """Extract Studio-created automated actions."""
    cur.execute("""
        SELECT ba.id, COALESCE(ba.name, ''), COALESCE(m.model, ''),
               COALESCE(ba.trigger, ''),
               COALESCE(ba.trigger_field_ids_str, ''),
               COALESCE(ba.filter_domain, ''),
               COALESCE(ba.filter_pre_domain, ''),
               COALESCE(imd.xmlid, ''),
               ba.active
        FROM base_automation ba
        LEFT JOIN ir_model m ON m.id = ba.model_id
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xmlid
            FROM ir_model_data
            WHERE model = 'base.automation'
        ) imd ON imd.res_id = ba.id
        WHERE ba.id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'studio_customization'
              AND model = 'base.automation'
        )
    """)
    automations: list[StudioAutomation] = []
    for row in cur.fetchall():
        trigger_fields_str = row[4]
        trigger_field_names = (
            [f.strip() for f in trigger_fields_str.split(",") if f.strip()] if trigger_fields_str else []
        )
        automations.append(
            StudioAutomation(
                db_id=row[0],
                name=row[1],
                model_name=row[2],
                trigger=row[3],
                trigger_field_names=trigger_field_names,
                filter_domain=row[5],
                filter_pre_domain=row[6],
                xml_id=row[7],
                active=bool(row[8]) if row[8] is not None else True,
            )
        )
    return automations


def _extract_studio_window_actions(cur) -> list[StudioWindowAction]:
    """Extract Studio-created window actions."""
    cur.execute("""
        SELECT aw.id, COALESCE(aw.name, ''), COALESCE(aw.res_model, ''),
               COALESCE(aw.domain, ''), COALESCE(aw.context, ''),
               COALESCE(imd.xmlid, '')
        FROM ir_act_window aw
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xmlid
            FROM ir_model_data
            WHERE model = 'ir.actions.act_window'
        ) imd ON imd.res_id = aw.id
        WHERE aw.id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'studio_customization'
              AND model = 'ir.actions.act_window'
        )
    """)
    actions: list[StudioWindowAction] = []
    for row in cur.fetchall():
        actions.append(
            StudioWindowAction(
                db_id=row[0],
                name=row[1],
                res_model=row[2],
                domain=row[3],
                context=row[4],
                xml_id=row[5],
            )
        )
    return actions


def _extract_studio_record_rules(cur) -> list[StudioRecordRule]:
    """Extract Studio-created record rules."""
    cur.execute("""
        SELECT r.id, COALESCE(r.name, ''), COALESCE(m.model, ''),
               COALESCE(r.domain_force, ''), r.active,
               COALESCE(imd.xmlid, '')
        FROM ir_rule r
        LEFT JOIN ir_model m ON m.id = r.model_id
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xmlid
            FROM ir_model_data
            WHERE model = 'ir.rule'
        ) imd ON imd.res_id = r.id
        WHERE r.id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'studio_customization'
              AND model = 'ir.rule'
        )
    """)
    rules: list[StudioRecordRule] = []
    for row in cur.fetchall():
        rules.append(
            StudioRecordRule(
                db_id=row[0],
                name=row[1],
                model_name=row[2],
                domain_force=row[3],
                active=bool(row[4]) if row[4] is not None else True,
                xml_id=row[5],
            )
        )
    return rules


def _extract_studio_filters(cur) -> list[StudioFilter]:
    """Extract Studio-created filters."""
    cur.execute("""
        SELECT f.id, COALESCE(f.name, ''), COALESCE(f.model_id, ''),
               COALESCE(f.domain, ''), COALESCE(f.context, ''),
               COALESCE(imd.xmlid, '')
        FROM ir_filters f
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xmlid
            FROM ir_model_data
            WHERE model = 'ir.filters'
        ) imd ON imd.res_id = f.id
        WHERE f.id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'studio_customization'
              AND model = 'ir.filters'
        )
    """)
    filters: list[StudioFilter] = []
    for row in cur.fetchall():
        filters.append(
            StudioFilter(
                db_id=row[0],
                name=row[1],
                model_id=row[2],
                domain=row[3],
                context=row[4],
                xml_id=row[5],
            )
        )
    return filters


def _extract_studio_mail_templates(cur) -> list[StudioMailTemplate]:
    """Extract Studio-created mail templates."""
    cur.execute("""
        SELECT mt.id, COALESCE(mt.name, ''), COALESCE(mt.model, ''),
               COALESCE(mt.body_html, ''), COALESCE(mt.subject, ''),
               COALESCE(imd.xmlid, '')
        FROM mail_template mt
        LEFT JOIN (
            SELECT res_id, CONCAT(module, '.', name) AS xmlid
            FROM ir_model_data
            WHERE model = 'mail.template'
        ) imd ON imd.res_id = mt.id
        WHERE mt.id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'studio_customization'
              AND model = 'mail.template'
        )
    """)
    templates: list[StudioMailTemplate] = []
    for row in cur.fetchall():
        body = row[3]
        subject = row[4]
        field_refs = parse_template_field_refs(body, subject)
        templates.append(
            StudioMailTemplate(
                db_id=row[0],
                name=row[1],
                model=row[2],
                body_html=body,
                subject=subject,
                xml_id=row[5],
                field_references=field_refs,
            )
        )
    return templates


def _extract_studio_custom_models(cur) -> list[StudioModel]:
    """Extract Studio-created custom models."""
    cur.execute("""
        SELECT model, name, state, transient
        FROM ir_model
        WHERE state = 'manual'
          AND (model LIKE 'x_studio.%%'
               OR id IN (
                   SELECT res_id FROM ir_model_data
                   WHERE module = 'studio_customization'
                     AND model = 'ir.model'
               ))
    """)
    models: list[StudioModel] = []
    for row in cur.fetchall():
        models.append(
            StudioModel(
                model=row[0],
                name=row[1] or "",
                state=row[2] or "manual",
                transient=bool(row[3]),
            )
        )
    return models


def _extract_runtime_fields(cur) -> dict[str, list[RuntimeFieldInfo]]:
    """Extract all field definitions from ir_model_fields for installed modules."""
    cur.execute("""
        SELECT f.name, f.model, f.ttype, f.relation,
               f.required, f.readonly, f.store, f.state,
               f.related, f.compute, f.depends
        FROM ir_model_fields f
        JOIN ir_model m ON m.id = f.model_id
        ORDER BY f.model, f.name
    """)
    models: dict[str, list[RuntimeFieldInfo]] = {}
    for row in cur.fetchall():
        info = RuntimeFieldInfo(
            name=row[0],
            model=row[1],
            ttype=row[2] or "",
            relation=row[3] or "",
            required=bool(row[4]),
            readonly=bool(row[5]),
            store=bool(row[6]) if row[6] is not None else True,
            state=row[7] or "",
            related=row[8] or "",
            compute=row[9] or "",
            depends=row[10] or "",
        )
        models.setdefault(row[1], []).append(info)
    return models


def _extract_installed_modules(cur) -> list[str]:
    """Extract list of installed module names."""
    cur.execute("""
        SELECT name FROM ir_module_module
        WHERE state IN ('installed', 'to upgrade', 'to remove')
        ORDER BY name
    """)
    return [row[0] for row in cur.fetchall()]


def _get_database_version(cur) -> str:
    """Get the Odoo version from the database."""
    cur.execute("""
        SELECT latest_version FROM ir_module_module
        WHERE name = 'base' AND state = 'installed'
    """)
    row = cur.fetchone()
    if row and row[0]:
        parts = row[0].split(".")
        if len(parts) >= 2:
            return f"{parts[0]}.{parts[1]}"
    return ""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def introspect_studio(conn) -> StudioCustomizations:
    """Extract all Studio customizations from a database connection.

    Args:
        conn: An open psycopg2 connection to the target database.

    Returns:
        StudioCustomizations with all extracted records.
    """
    with conn.cursor() as cur:
        version = _get_database_version(cur)

        # Check if required tables exist
        cur.execute("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name IN ('ir_model_data', 'ir_model_fields', 'ir_ui_view',
                                 'ir_actions_server', 'base_automation', 'ir_act_window',
                                 'ir_rule', 'ir_filters', 'mail_template', 'ir_model')
        """)
        existing_tables = {row[0] for row in cur.fetchall()}

        fields = _extract_studio_fields(cur) if "ir_model_fields" in existing_tables else []
        views = _extract_studio_views(cur) if "ir_ui_view" in existing_tables else []
        server_actions = _extract_studio_server_actions(cur) if "ir_actions_server" in existing_tables else []
        automations = _extract_studio_automations(cur) if "base_automation" in existing_tables else []
        window_actions = _extract_studio_window_actions(cur) if "ir_act_window" in existing_tables else []
        record_rules = _extract_studio_record_rules(cur) if "ir_rule" in existing_tables else []
        filters = _extract_studio_filters(cur) if "ir_filters" in existing_tables else []
        mail_templates = _extract_studio_mail_templates(cur) if "mail_template" in existing_tables else []
        custom_models = _extract_studio_custom_models(cur) if "ir_model" in existing_tables else []

    return StudioCustomizations(
        database=conn.info.dbname if hasattr(conn, "info") else "",
        odoo_version=version,
        fields=fields,
        views=views,
        server_actions=server_actions,
        automations=automations,
        window_actions=window_actions,
        record_rules=record_rules,
        filters=filters,
        mail_templates=mail_templates,
        custom_models=custom_models,
    )


def introspect_runtime(conn) -> RuntimeModelState:
    """Extract runtime model/field state from a database connection.

    Args:
        conn: An open psycopg2 connection to the target database.

    Returns:
        RuntimeModelState with all models, fields, and installed modules.
    """
    with conn.cursor() as cur:
        version = _get_database_version(cur)
        models = _extract_runtime_fields(cur)
        installed = _extract_installed_modules(cur)

    return RuntimeModelState(
        database=conn.info.dbname if hasattr(conn, "info") else "",
        odoo_version=version,
        models=models,
        installed_modules=installed,
    )
