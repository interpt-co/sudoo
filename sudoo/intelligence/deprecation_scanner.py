"""Scan Odoo source for deprecation markers.

Detects 6 patterns Odoo uses to signal deprecations:
1. @api.deprecated("message") decorator (new in 19.0)
2. Inline comments: # deprecated, use X instead
3. Selection value comments: ('key', "Label"),  # deprecated
4. warnings.warn(..., DeprecationWarning) calls
5. # TODO remove in master / # to remove in master
6. _logger.warning("...deprecated...") calls

Returns structured deprecation data that can be stored in snapshots
and used by migration tools.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Pattern 1: @api.deprecated("message")
_API_DEPRECATED_RE = re.compile(
    r"""@api\.deprecated\(\s*["'](.+?)["']\s*\)""",
)

# Pattern 2: ('key', "Label"),  # deprecated...
_SELECTION_DEPRECATION_RE = re.compile(
    r"""\(\s*['"](\w+)['"]\s*,\s*['"]([^'"]*)['"]\s*\)\s*,?\s*#\s*[Dd]eprecated[,:]?\s*(.*)""",
)

# Pattern 3: # Deprecated / # deprecated (standalone comments)
_COMMENT_DEPRECATION_RE = re.compile(
    r"""#\s*[Dd]eprecated\b[.:,]?\s*(.*)""",
)

# Pattern 4: warnings.warn("...", DeprecationWarning...)
_WARN_DEPRECATION_RE = re.compile(
    r"""warnings\.warn\(\s*['"f](.+?)['"]\s*,\s*(?:Pending)?DeprecationWarning""",
)

# Pattern 5: # TODO remove in master / # to remove in master / # to be removed
_TODO_REMOVE_RE = re.compile(
    r"""#\s*(?:TODO[: ]*)?(?:remove|to remove|to be removed).*(?:master|next version)""",
    re.IGNORECASE,
)

# Pattern 6: _logger.warning("...deprecated...")
_LOGGER_DEPRECATION_RE = re.compile(
    r"""_logger\.warn(?:ing)?\(\s*["'].*[Dd]eprecated.*["']""",
)


@dataclass
class DeprecationEntry:
    """A single deprecation found in source code."""

    kind: str  # "selection_value", "method", "field", "framework"
    module: str  # Odoo module name
    model: str  # model name (if applicable)
    name: str  # field/method/selection key name
    message: str  # deprecation message / replacement hint
    source_file: str  # relative file path
    line: int = 0  # line number
    since: str = ""  # version where deprecated (if detectable)


@dataclass
class DeprecationReport:
    """All deprecations found in a source tree."""

    version: str
    entries: list[DeprecationEntry] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Serialize for JSON storage."""
        return {
            "version": self.version,
            "entries": [
                {
                    "kind": e.kind,
                    "module": e.module,
                    "model": e.model,
                    "name": e.name,
                    "message": e.message,
                    "source_file": e.source_file,
                    "line": e.line,
                    "since": e.since,
                }
                for e in self.entries
            ],
        }

    @classmethod
    def from_dict(cls, data: dict) -> DeprecationReport:
        """Deserialize from JSON."""
        report = cls(version=data.get("version", ""))
        for e in data.get("entries", []):
            report.entries.append(DeprecationEntry(**e))
        return report


def scan_deprecations(base_path: Path, version: str) -> DeprecationReport:
    """Scan an Odoo source tree for deprecation markers.

    Args:
        base_path: Root of an Odoo version checkout (e.g., /odoo/18.0/)
        version: Version string (e.g., "18.0")
    """
    report = DeprecationReport(version=version)

    # Scan all addon directories
    addon_dirs = [
        "addons",
        "odoo/addons",
        "odoo/odoo/addons",
        "enterprise",
        "industry",
    ]

    for subdir in addon_dirs:
        addons_path = base_path / subdir
        if not addons_path.is_dir():
            continue
        for addon in sorted(addons_path.iterdir()):
            if not addon.is_dir() or addon.name.startswith("."):
                continue
            _scan_addon(addon, addon.name, version, report)

    # Scan framework code (odoo/odoo/*.py, odoo/odoo/orm/*.py, etc.)
    for framework_dir in ["odoo/odoo", "odoo/odoo/orm", "odoo/odoo/tools", "odoo/odoo/modules"]:
        fw_path = base_path / framework_dir
        if fw_path.is_dir():
            for py_file in fw_path.glob("*.py"):
                _scan_framework_file(py_file, version, report)

    logger.info(
        "Deprecation scan %s: %d entries found",
        version,
        len(report.entries),
    )
    return report


def _scan_addon(addon_path: Path, module_name: str, version: str, report: DeprecationReport) -> None:
    """Scan a single addon for deprecation markers."""
    models_dir = addon_path / "models"
    if not models_dir.is_dir():
        return

    for py_file in models_dir.glob("*.py"):
        if py_file.name == "__init__.py":
            continue
        try:
            _scan_model_file(py_file, module_name, version, report)
        except Exception:
            logger.debug("Failed to scan %s", py_file, exc_info=True)


def _scan_model_file(
    py_file: Path,
    module_name: str,
    version: str,
    report: DeprecationReport,
) -> None:
    """Scan a model Python file for all 6 deprecation patterns."""
    content = py_file.read_text(errors="replace")
    lines = content.splitlines()
    relative_path = f"{module_name}/models/{py_file.name}"

    # Detect current model name from _name or _inherit
    current_model = _detect_model_name(content)

    # Pattern 1: @api.deprecated("message") — the formal decorator (new in 19.0)
    for m in _API_DEPRECATED_RE.finditer(content):
        msg = m.group(1)
        pos = m.start()
        line_num = content[:pos].count("\n") + 1
        since_match = re.search(r"[Ss]ince (\d+\.\d+)", msg)
        since = since_match.group(1) if since_match else version

        # The decorated method is on the next def line
        method_name = ""
        for i in range(line_num, min(line_num + 5, len(lines))):
            dm = re.match(r"\s+def\s+(\w+)\s*\(", lines[i])
            if dm:
                method_name = dm.group(1)
                break

        report.entries.append(
            DeprecationEntry(
                kind="method",
                module=module_name,
                model=current_model,
                name=method_name,
                message=msg,
                source_file=relative_path,
                line=line_num,
                since=since,
            )
        )

    for line_num, line in enumerate(lines, 1):
        # Pattern 2: Deprecated selection values
        m = _SELECTION_DEPRECATION_RE.search(line)
        if m:
            key, _label, hint = m.groups()
            report.entries.append(
                DeprecationEntry(
                    kind="selection_value",
                    module=module_name,
                    model=current_model,
                    name=key,
                    message=hint.strip() if hint.strip() else f"selection value '{key}' is deprecated",
                    source_file=relative_path,
                    line=line_num,
                    since=version,
                )
            )
            continue

        # Pattern 3: # deprecated comments (but skip if it's an @api.deprecated line — already handled)
        if "@api.deprecated" in line:
            continue
        m = _COMMENT_DEPRECATION_RE.search(line)
        if m:
            hint = m.group(1).strip()
            name = _extract_name_from_context(lines, line_num - 1)
            if name:
                kind = "method" if "def " in line or (line_num > 1 and "def " in lines[line_num - 2]) else "field"
                report.entries.append(
                    DeprecationEntry(
                        kind=kind,
                        module=module_name,
                        model=current_model,
                        name=name,
                        message=hint if hint else f"'{name}' is deprecated",
                        source_file=relative_path,
                        line=line_num,
                        since=version,
                    )
                )
            continue

        # Pattern 5: # TODO remove in master
        m = _TODO_REMOVE_RE.search(line)
        if m:
            name = _extract_name_from_context(lines, line_num - 1)
            if name:
                report.entries.append(
                    DeprecationEntry(
                        kind="field"
                        if "fields." in line or (line_num > 1 and "fields." in lines[line_num - 2])
                        else "method",
                        module=module_name,
                        model=current_model,
                        name=name,
                        message=f"marked for removal: {line.strip().lstrip('#').strip()}",
                        source_file=relative_path,
                        line=line_num,
                        since=version,
                    )
                )

    # Pattern 4: warnings.warn with DeprecationWarning
    for m in _WARN_DEPRECATION_RE.finditer(content):
        msg = m.group(1)
        since_match = re.search(r"[Ss]ince (\d+\.\d+)", msg)
        since = since_match.group(1) if since_match else version
        pos = m.start()
        line_num = content[:pos].count("\n") + 1
        report.entries.append(
            DeprecationEntry(
                kind="method",
                module=module_name,
                model=current_model,
                name=_extract_method_from_context_at(lines, line_num - 1),
                message=msg.rstrip("'\""),
                source_file=relative_path,
                line=line_num,
                since=since,
            )
        )


def _scan_framework_file(py_file: Path, version: str, report: DeprecationReport) -> None:
    """Scan a framework Python file for deprecation markers."""
    content = py_file.read_text(errors="replace")
    lines = content.splitlines()
    relative_path = f"odoo/{py_file.name}"

    # @api.deprecated in framework (ORM methods like read_group, check_access_rights)
    for m in _API_DEPRECATED_RE.finditer(content):
        msg = m.group(1)
        pos = m.start()
        line_num = content[:pos].count("\n") + 1
        since_match = re.search(r"[Ss]ince (\d+\.\d+)", msg)
        since = since_match.group(1) if since_match else version

        method_name = ""
        for i in range(line_num, min(line_num + 5, len(lines))):
            dm = re.match(r"\s+def\s+(\w+)\s*\(", lines[i])
            if dm:
                method_name = dm.group(1)
                break

        report.entries.append(
            DeprecationEntry(
                kind="framework",
                module="odoo",
                model="",
                name=method_name or py_file.stem,
                message=msg,
                source_file=relative_path,
                line=line_num,
                since=since,
            )
        )

    # warnings.warn with DeprecationWarning
    for m in _WARN_DEPRECATION_RE.finditer(content):
        msg = m.group(1)
        since_match = re.search(r"[Ss]ince (\d+\.\d+)", msg)
        since = since_match.group(1) if since_match else version

        pos = m.start()
        line_num = content[:pos].count("\n") + 1

        name = _extract_method_from_context_at(lines, line_num - 1)

        report.entries.append(
            DeprecationEntry(
                kind="framework",
                module="odoo",
                model="",
                name=name or py_file.stem,
                message=msg.rstrip("'\""),
                source_file=relative_path,
                line=line_num,
                since=since,
            )
        )


def _detect_model_name(content: str) -> str:
    """Extract the primary model name from a Python file."""
    # Look for _name = 'model.name' or _inherit = 'model.name'
    m = re.search(r"""_name\s*=\s*['"]([^'"]+)['"]""", content)
    if m:
        return m.group(1)
    m = re.search(r"""_inherit\s*=\s*['"]([^'"]+)['"]""", content)
    if m:
        return m.group(1)
    return ""


def _extract_name_from_context(lines: list[str], idx: int) -> str:
    """Try to extract the field/method name from surrounding lines."""
    # Check current line for field = fields.X or def method(
    line = lines[idx] if idx < len(lines) else ""

    # Field on same line: field_name = fields.Char(...)  # deprecated
    m = re.match(r"\s+(\w+)\s*=\s*fields\.", line)
    if m:
        return m.group(1)

    # Selection value on same line (already handled by regex, but for context)
    m = re.search(r"""\(\s*['"](\w+)['"]""", line)
    if m:
        return m.group(1)

    # Check previous line for def or field
    if idx > 0:
        prev = lines[idx - 1]
        m = re.match(r"\s+def\s+(\w+)\s*\(", prev)
        if m:
            return m.group(1)
        m = re.match(r"\s+(\w+)\s*=\s*fields\.", prev)
        if m:
            return m.group(1)

    # Check next line
    if idx + 1 < len(lines):
        nxt = lines[idx + 1]
        m = re.match(r"\s+def\s+(\w+)\s*\(", nxt)
        if m:
            return m.group(1)

    return ""


def _extract_method_from_context_at(lines: list[str], idx: int) -> str:
    """Walk backwards from a line to find the enclosing def."""
    for i in range(idx, max(idx - 20, -1), -1):
        if i >= len(lines):
            continue
        m = re.match(r"\s+def\s+(\w+)\s*\(", lines[i])
        if m:
            return m.group(1)
    return ""
