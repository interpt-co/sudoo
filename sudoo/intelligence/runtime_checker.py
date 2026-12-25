"""Runtime error detection: find broken views, orphaned records, invalid domains in a live DB."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from lxml import etree

from sudoo.intelligence.db_introspect import (
    parse_domain_expression,
    parse_python_code_refs,
)
from sudoo.intelligence.view_inheritance import find_nodes

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class RuntimeIssue:
    """A single runtime issue detected in the database."""

    category: str  # broken_view, orphaned_record, invalid_domain, broken_compute, missing_field
    severity: str  # critical, high, medium, low
    table: str  # source table
    record_id: int
    record_identifier: str  # xml_id or name
    description: str
    model: str = ""
    fix_suggestion: str = ""


@dataclass
class RuntimeCheckReport:
    """Complete runtime check report."""

    database: str
    odoo_version: str = ""
    issues: list[RuntimeIssue] = field(default_factory=list)
    views_checked: int = 0
    rules_checked: int = 0
    actions_checked: int = 0


# ---------------------------------------------------------------------------
# Runtime Checker
# ---------------------------------------------------------------------------


class RuntimeChecker:
    """Detect runtime errors in an Odoo database."""

    def check(self, conn) -> RuntimeCheckReport:
        """Run all runtime checks against a database connection.

        Args:
            conn: An open psycopg2 connection to the target database.

        Returns:
            RuntimeCheckReport with all detected issues.
        """
        report = RuntimeCheckReport(
            database=conn.info.dbname if hasattr(conn, "info") else "",
        )

        with conn.cursor() as cur:
            # Get version
            cur.execute("""
                SELECT latest_version FROM ir_module_module
                WHERE name = 'base' AND state = 'installed'
            """)
            row = cur.fetchone()
            if row and row[0]:
                parts = row[0].split(".")
                if len(parts) >= 2:
                    report.odoo_version = f"{parts[0]}.{parts[1]}"

            # Get available tables
            cur.execute("""
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = 'public'
            """)
            tables = {row[0] for row in cur.fetchall()}

            # Build field index for validation
            field_index = self._build_field_index(cur)

            if "ir_ui_view" in tables:
                self._check_broken_views(cur, report)

            if "ir_model_data" in tables:
                self._check_orphaned_records(cur, tables, report)

            if "ir_model_fields" in tables:
                self._check_invalid_domains(cur, tables, field_index, report)
                self._check_broken_computes(cur, field_index, report)

        return report

    def _build_field_index(self, cur) -> dict[str, set[str]]:
        """Build a model → field_names index from ir_model_fields."""
        cur.execute("SELECT model, name FROM ir_model_fields")
        index: dict[str, set[str]] = {}
        for row in cur.fetchall():
            index.setdefault(row[0], set()).add(row[1])
        return index

    def _check_broken_views(self, cur, report: RuntimeCheckReport) -> None:
        """Check for inherit views whose xpaths don't match the parent arch."""
        cur.execute("""
            SELECT child.id, child.name, COALESCE(child.model, ''),
                   COALESCE(child.arch_db, ''),
                   parent.id, COALESCE(parent.arch_db, ''),
                   COALESCE(imd.xmlid, '')
            FROM ir_ui_view child
            JOIN ir_ui_view parent ON parent.id = child.inherit_id
            LEFT JOIN (
                SELECT res_id, CONCAT(module, '.', name) AS xmlid
                FROM ir_model_data
                WHERE model = 'ir.ui.view'
            ) imd ON imd.res_id = child.id
            WHERE child.inherit_id IS NOT NULL
              AND child.active = true
              AND child.arch_db IS NOT NULL
              AND child.arch_db != ''
        """)

        rows = cur.fetchall()
        report.views_checked = len(rows)

        for row in rows:
            child_id, child_name, child_model, child_arch, parent_id, parent_arch, xml_id = row

            if not child_arch or not parent_arch:
                continue

            identifier = xml_id or child_name or f"view#{child_id}"

            # Parse child view for xpath expressions
            try:
                child_root = etree.fromstring(child_arch.encode() if isinstance(child_arch, str) else child_arch)
            except etree.XMLSyntaxError:
                try:
                    child_root = etree.fromstring(f"<data>{child_arch}</data>".encode())
                except etree.XMLSyntaxError:
                    continue

            # Parse parent arch
            try:
                parent_root = etree.fromstring(parent_arch.encode() if isinstance(parent_arch, str) else parent_arch)
            except etree.XMLSyntaxError:
                try:
                    parent_root = etree.fromstring(f"<data>{parent_arch}</data>".encode())
                except etree.XMLSyntaxError:
                    continue

            # Check each xpath in child against parent
            for xpath_elem in child_root.iter("xpath"):
                expr = xpath_elem.get("expr", "")
                if not expr:
                    continue

                try:
                    result = find_nodes(parent_root, expr)
                    if not result:
                        report.issues.append(
                            RuntimeIssue(
                                category="broken_view",
                                severity="high",
                                table="ir_ui_view",
                                record_id=child_id,
                                record_identifier=identifier,
                                description=f"XPath `{expr}` does not match any element in parent view #{parent_id}",
                                model=child_model,
                                fix_suggestion="Update the xpath to match the current parent view structure, or deactivate this view",
                            )
                        )
                except etree.XPathError:
                    report.issues.append(
                        RuntimeIssue(
                            category="broken_view",
                            severity="high",
                            table="ir_ui_view",
                            record_id=child_id,
                            record_identifier=identifier,
                            description=f"Invalid XPath expression: `{expr}`",
                            model=child_model,
                            fix_suggestion="Fix the xpath syntax",
                        )
                    )

    def _check_orphaned_records(self, cur, tables: set[str], report: RuntimeCheckReport) -> None:
        """Check for Studio ir_model_data entries whose target records no longer exist."""
        # Get all Studio model_data entries
        cur.execute("""
            SELECT id, CONCAT(module, '.', name) AS xmlid, model, res_id
            FROM ir_model_data
            WHERE module = 'studio_customization'
              AND res_id IS NOT NULL
        """)

        model_table_map = {
            "ir.ui.view": "ir_ui_view",
            "ir.actions.server": "ir_actions_server",
            "ir.actions.act_window": "ir_act_window",
            "ir.rule": "ir_rule",
            "ir.filters": "ir_filters",
            "ir.model": "ir_model",
            "ir.model.fields": "ir_model_fields",
            "base.automation": "base_automation",
            "mail.template": "mail_template",
        }

        for row in cur.fetchall():
            imd_id, xmlid, model, res_id = row
            table = model_table_map.get(model, model.replace(".", "_"))

            if table not in tables:
                continue

            cur.execute(f"SELECT 1 FROM {table} WHERE id = %s", (res_id,))  # noqa: S608
            if cur.fetchone() is None:
                report.issues.append(
                    RuntimeIssue(
                        category="orphaned_record",
                        severity="medium",
                        table="ir_model_data",
                        record_id=imd_id,
                        record_identifier=xmlid,
                        description=f"XMLID `{xmlid}` references `{model}` record #{res_id} which no longer exists",
                        model=model,
                        fix_suggestion="Delete the ir_model_data entry or recreate the target record",
                    )
                )

    def _check_invalid_domains(
        self,
        cur,
        tables: set[str],
        field_index: dict[str, set[str]],
        report: RuntimeCheckReport,
    ) -> None:
        """Check domain expressions in actions, rules, and filters for invalid field references."""
        checks = []

        # Window actions
        if "ir_act_window" in tables:
            cur.execute("""
                SELECT aw.id, COALESCE(aw.name, ''), aw.res_model, aw.domain,
                       COALESCE(imd.xmlid, '')
                FROM ir_act_window aw
                LEFT JOIN (
                    SELECT res_id, CONCAT(module, '.', name) AS xmlid
                    FROM ir_model_data
                    WHERE model = 'ir.actions.act_window'
                ) imd ON imd.res_id = aw.id
                WHERE aw.domain IS NOT NULL AND aw.domain != '' AND aw.domain != '[]'
            """)
            for row in cur.fetchall():
                checks.append(("ir_act_window", row[0], row[4] or row[1] or f"action#{row[0]}", row[2], row[3]))
            report.actions_checked += len(checks)

        # Record rules
        if "ir_rule" in tables:
            cur.execute("""
                SELECT r.id, COALESCE(r.name, ''), COALESCE(m.model, ''), r.domain_force,
                       COALESCE(imd.xmlid, '')
                FROM ir_rule r
                LEFT JOIN ir_model m ON m.id = r.model_id
                LEFT JOIN (
                    SELECT res_id, CONCAT(module, '.', name) AS xmlid
                    FROM ir_model_data
                    WHERE model = 'ir.rule'
                ) imd ON imd.res_id = r.id
                WHERE r.domain_force IS NOT NULL AND r.domain_force != '' AND r.domain_force != '[]'
                  AND r.active = true
            """)
            rule_rows = cur.fetchall()
            report.rules_checked = len(rule_rows)
            for row in rule_rows:
                checks.append(("ir_rule", row[0], row[4] or row[1] or f"rule#{row[0]}", row[2], row[3]))

        # Filters
        if "ir_filters" in tables:
            cur.execute("""
                SELECT f.id, COALESCE(f.name, ''), COALESCE(f.model_id, ''), f.domain,
                       COALESCE(imd.xmlid, '')
                FROM ir_filters f
                LEFT JOIN (
                    SELECT res_id, CONCAT(module, '.', name) AS xmlid
                    FROM ir_model_data
                    WHERE model = 'ir.filters'
                ) imd ON imd.res_id = f.id
                WHERE f.domain IS NOT NULL AND f.domain != '' AND f.domain != '[]'
            """)
            for row in cur.fetchall():
                checks.append(("ir_filters", row[0], row[4] or row[1] or f"filter#{row[0]}", row[2], row[3]))

        # Validate each domain
        for table, record_id, identifier, model, domain_str in checks:
            if not model or model not in field_index:
                continue

            model_fields = field_index[model]
            leaves = parse_domain_expression(domain_str)

            for field_name, _, _ in leaves:
                base_field = field_name.split(".")[0]
                if base_field not in model_fields:
                    report.issues.append(
                        RuntimeIssue(
                            category="invalid_domain",
                            severity="medium",
                            table=table,
                            record_id=record_id,
                            record_identifier=identifier,
                            description=f"Domain references field `{model}.{base_field}` which does not exist",
                            model=model,
                            fix_suggestion=f"Update the domain to use a valid field name for `{model}`",
                        )
                    )

    def _check_broken_computes(
        self,
        cur,
        field_index: dict[str, set[str]],
        report: RuntimeCheckReport,
    ) -> None:
        """Check Studio compute fields for broken field references in their code."""
        cur.execute("""
            SELECT f.name, f.model, f.compute
            FROM ir_model_fields f
            WHERE f.state = 'manual'
              AND f.compute IS NOT NULL
              AND f.compute != ''
        """)

        for row in cur.fetchall():
            field_name, model, compute_code = row

            if model not in field_index:
                continue

            model_fields = field_index[model]
            field_refs, _, _ = parse_python_code_refs(compute_code)

            for ref in field_refs:
                if ref not in model_fields:
                    report.issues.append(
                        RuntimeIssue(
                            category="broken_compute",
                            severity="high",
                            table="ir_model_fields",
                            record_id=0,
                            record_identifier=f"{model}.{field_name}",
                            description=f"Compute code for `{model}.{field_name}` references field `{ref}` which does not exist",
                            model=model,
                            fix_suggestion="Update the compute code to use a valid field name",
                        )
                    )
