"""AST-based parser for Odoo upgrade scripts.

Extracts ``add_to_migration_reports(message, category, format)`` calls from
the upgrade-util migration scripts tree, returning structured report entries.
"""

from __future__ import annotations

import ast
import logging
import re
import warnings
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# Pattern to extract module and version from migration script paths:
# migrations/{module}/{version}/{script}.py
_PATH_RE = re.compile(r"migrations/([^/]+)/([^/]+)/")


@dataclass
class MigrationReportEntry:
    """A single ``add_to_migration_reports()`` call extracted from an upgrade script."""

    message: str
    category: str = "Other"
    format: str = "text"
    source_file: str = ""
    module: str = ""
    migration_version: str = ""
    is_dynamic: bool = False


def parse_upgrade_reports(upgrade_path: Path) -> list[MigrationReportEntry]:
    """Walk all migration scripts under *upgrade_path* and extract report entries.

    Parameters
    ----------
    upgrade_path:
        Root of the upgrade repository (contains a ``migrations/`` directory).

    Returns
    -------
    list[MigrationReportEntry]
        All extracted entries, one per ``add_to_migration_reports()`` call.
    """
    migrations_dir = upgrade_path / "migrations"
    if not migrations_dir.is_dir():
        # Try the path itself as the migrations dir
        if (upgrade_path / next(upgrade_path.iterdir(), Path("__nope__")).name).is_dir():
            migrations_dir = upgrade_path
        else:
            logger.warning("No migrations/ directory found under %s", upgrade_path)
            return []

    entries: list[MigrationReportEntry] = []

    for py_file in sorted(migrations_dir.rglob("*.py")):
        rel = py_file.relative_to(upgrade_path).as_posix()
        m = _PATH_RE.search(rel)
        module = m.group(1) if m else ""
        version = m.group(2) if m else ""

        try:
            source = py_file.read_text(errors="replace")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(source, filename=str(py_file))
        except SyntaxError:
            logger.debug("Syntax error in %s, skipping", py_file)
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not _is_report_call(node):
                continue

            entry = _extract_entry(node, source)
            entry.source_file = rel
            entry.module = module
            entry.migration_version = version
            entries.append(entry)

    return entries


def migration_version_target(migration_version: str) -> int | None:
    """Map a migration script version to the Odoo major version it targets.

    Upgrade scripts in ``migrations/{module}/{ver}/`` run when upgrading *to*
    that version.  The mapping:

    * ``0.0.0`` → 0 (always-run, included in every snapshot)
    * ``saas~X.Y.Z`` or ``N.saas~X.Y.Z`` → X + 1
      (saas~16.5 is between 16.0 and 17.0, so it runs during the 16→17 upgrade)
    * ``X.0.Y.Z`` → X  (a release version for Odoo X.0)

    Returns ``None`` if the version string can't be parsed.
    """
    v = migration_version.strip()
    if v == "0.0.0":
        return 0

    # saas~X.Y… (possibly prefixed like 10.saas~18.1.0)
    m = re.search(r"saas~(\d+)", v)
    if m:
        return int(m.group(1)) + 1

    # X.0.Y.Z — standard Odoo major version
    m = re.match(r"(\d+)\.0\.", v)
    if m:
        return int(m.group(1))

    return None


def filter_reports_for_version(entries: list[MigrationReportEntry], target_version: str) -> list[MigrationReportEntry]:
    """Keep only entries whose migration version targets <= *target_version*."""
    try:
        snapshot_major = int(target_version.split(".")[0])
    except (ValueError, IndexError):
        return entries

    result = []
    for entry in entries:
        target = migration_version_target(entry.migration_version)
        if target is not None and target <= snapshot_major:
            result.append(entry)
    return result


def _is_report_call(node: ast.Call) -> bool:
    """Return True if *node* is a call to ``add_to_migration_reports``."""
    func = node.func
    # Direct call: add_to_migration_reports(...)
    if isinstance(func, ast.Name) and func.id == "add_to_migration_reports":
        return True
    # Attribute call: util.add_to_migration_reports(...)
    return isinstance(func, ast.Attribute) and func.attr == "add_to_migration_reports"


def _extract_entry(node: ast.Call, source: str) -> MigrationReportEntry:
    """Extract message/category/format from an ``add_to_migration_reports`` call node."""
    # Build a map of keyword arguments
    kwargs: dict[str, ast.expr] = {}
    for kw in node.keywords:
        if kw.arg:
            kwargs[kw.arg] = kw.value

    # Resolve positional arguments
    args = list(node.args)

    # message
    msg_node = kwargs.get("message", args[0] if len(args) > 0 else None)
    message, is_dynamic = _resolve_string(msg_node, source) if msg_node else ("", False)

    # category
    cat_node = kwargs.get("category", args[1] if len(args) > 1 else None)
    category = "Other"
    if cat_node:
        cat_str, _ = _resolve_string(cat_node, source)
        if cat_str:
            category = cat_str

    # format
    fmt_node = kwargs.get("format", args[2] if len(args) > 2 else None)
    fmt = "text"
    if fmt_node:
        fmt_str, _ = _resolve_string(fmt_node, source)
        if fmt_str in ("text", "html", "md", "rst"):
            fmt = fmt_str

    return MigrationReportEntry(
        message=message,
        category=category,
        format=fmt,
        is_dynamic=is_dynamic,
    )


def _resolve_string(node: ast.expr | None, source: str) -> tuple[str, bool]:
    """Try to extract a string value from an AST node.

    Returns (string_value, is_dynamic).  For dynamic expressions the template
    skeleton is returned with placeholders replaced by ``{...}``.
    """
    if node is None:
        return "", False

    # Constant string
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, False

    # f-string (JoinedStr)
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append("{...}")
        return "".join(parts), True

    # str.format() call — e.g. "...{}...".format(x)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        template, _ = _resolve_string(node.func.value, source)
        if template:
            return template, True

    # %-formatting — "..." % (x, y)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        template, _ = _resolve_string(node.left, source)
        if template:
            return template, True

    # String concatenation with +
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, ld = _resolve_string(node.left, source)
        right, rd = _resolve_string(node.right, source)
        if left or right:
            return left + right, ld or rd

    # Call to dedent() or similar wrapping — try the first positional arg
    if isinstance(node, ast.Call) and node.args:
        return _resolve_string(node.args[0], source)

    # Dict or other non-string — use source segment as repr
    if hasattr(node, "lineno") and hasattr(node, "end_lineno"):
        try:
            return ast.get_source_segment(source, node) or "<dynamic>", True
        except Exception:
            pass

    # Name reference (variable) — can't resolve statically
    if isinstance(node, ast.Name):
        return f"<var:{node.id}>", True

    return "<dynamic>", True
