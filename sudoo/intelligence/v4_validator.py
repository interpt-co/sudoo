"""Snapshot-backed static, RelaxNG, XPath, OWL/JS, Security & Migration validator for custom Odoo modules."""

from __future__ import annotations

import ast
import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.playbooks import _ver_num


@dataclass
class CheckFinding:
    severity: str  # critical | warning | info
    category: str  # manifest | python | view | xpath | rng | security | owl_js | migration
    file: str
    line: int
    message: str
    fix: str = ""


@dataclass
class ModuleCheckReport:
    module_name: str
    target_version: str
    findings: list[CheckFinding] = field(default_factory=list)
    views_checked: int = 0
    xpaths_verified: int = 0
    rng_validated: int = 0

    @property
    def critical_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "critical")

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warning")


_RE_THREE_ARG_PATCH = re.compile(r"\bpatch\(\s*[^,]+,\s*['\"][^'\"]+['\"]\s*,")
_RE_FIELD_REG_ADD = re.compile(
    r"registry\s*\.\s*category\(\s*['\"]fields['\"]\s*\)\s*\.\s*add\(\s*['\"]([^'\"]+)['\"]\s*,\s*([A-Z]\w+)\s*\)"
)


def check_custom_module(
    module_path: Path,
    db: V4SnapshotDB,
    *,
    from_version: str | None = None,
) -> ModuleCheckReport:
    """Run deep static + snapshot-backed validation on a custom Odoo module."""
    module_path = module_path.expanduser().resolve()
    version = db.version
    vnum = _ver_num(version)
    report = ModuleCheckReport(module_name=module_path.name, target_version=version)

    # 1. Manifest checks
    manifest_data: dict = {}
    mpath = module_path / "__manifest__.py"
    if not mpath.is_file():
        report.findings.append(
            CheckFinding("critical", "manifest", "__manifest__.py", 1, "Missing __manifest__.py file.")
        )
    else:
        try:
            manifest_data = ast.literal_eval(mpath.read_text(encoding="utf-8"))
            if not isinstance(manifest_data, dict):
                report.findings.append(
                    CheckFinding(
                        "critical", "manifest", "__manifest__.py", 1, "__manifest__.py must evaluate to a dict."
                    )
                )
                manifest_data = {}
        except Exception as exc:
            report.findings.append(
                CheckFinding("critical", "manifest", "__manifest__.py", 1, f"Failed to parse __manifest__.py: {exc}")
            )

    if manifest_data:
        _check_manifest(module_path, manifest_data, db, vnum, report)

    # 1b. Python package __init__.py & subpackage import checks
    _check_package_inits(module_path, report)

    # 2. Python AST & ORM/Security/Performance checks
    defined_models: set[str] = set()
    inherited_models: dict[str, set[str]] = {}
    _check_python_files(module_path, db, vnum, defined_models, inherited_models, report)

    # 3. XML Views (RelaxNG + live XPath against SQLite v4), Security XML, Cron, Reports, Mail
    defined_xmlids: set[str] = set()
    _check_xml_files(module_path, db, vnum, defined_xmlids, report)

    # 4. Security ACL CSV checks
    _check_security_csv(module_path, db, defined_models, defined_xmlids, report)

    # 5. Frontend OWL / JS / Static QWeb checks
    _check_frontend_files(module_path, vnum, report)

    # 6. Migration scripts checks
    _check_migration_scripts(module_path, report)

    return report


def _check_manifest(
    module_path: Path,
    manifest: dict,
    db: V4SnapshotDB,
    vnum: float,
    report: ModuleCheckReport,
) -> None:
    for dep in manifest.get("depends") or []:
        if db.get_module(dep) is None:
            report.findings.append(
                CheckFinding(
                    "warning",
                    "manifest",
                    "__manifest__.py",
                    1,
                    f"Dependency '{dep}' not found in Odoo {db.version} standard/enterprise addons.",
                    "Verify the module name or ensure it is another custom module in addons-path.",
                )
            )

    data_list = [str(x) for x in (manifest.get("data") or [])]
    csv_idx = None
    sec_xml_indices: list[int] = []
    for idx, rel in enumerate(data_list):
        if not (module_path / rel).is_file():
            report.findings.append(
                CheckFinding(
                    "critical", "manifest", "__manifest__.py", 1, f"Manifest data file missing on disk: '{rel}'"
                )
            )
        if rel.endswith("ir.model.access.csv"):
            csv_idx = idx
        elif "security/" in rel and rel.endswith(".xml"):
            sec_xml_indices.append(idx)
        if rel.startswith("static/") and rel.endswith(".xml"):
            report.findings.append(
                CheckFinding(
                    "critical",
                    "manifest",
                    "__manifest__.py",
                    1,
                    f"Static OWL template '{rel}' listed in manifest 'data' instead of 'assets'.",
                    "Move static/src/**/*.xml to 'assets': {'web.assets_backend': [...]}.",
                )
            )

    if csv_idx is not None and any(si > csv_idx for si in sec_xml_indices):
        report.findings.append(
            CheckFinding(
                "critical",
                "security",
                "__manifest__.py",
                1,
                "security/ir.model.access.csv is listed BEFORE security XML group definitions in manifest 'data'.",
                "List security/*.xml BEFORE security/ir.model.access.csv so group XMLIDs exist when ACLs load.",
            )
        )

    # Check assets globs match real files
    assets = manifest.get("assets") or {}
    if isinstance(assets, dict):
        for bname, entries in assets.items():
            if not isinstance(entries, list):
                continue
            for entry in entries:
                pat = entry[-1] if isinstance(entry, (list, tuple)) else entry
                if not isinstance(pat, str):
                    continue
                prefix = f"{module_path.name}/"
                if pat.startswith(prefix):
                    rel_pat = pat[len(prefix) :]
                    matched = list(module_path.glob(rel_pat))
                    if not matched:
                        report.findings.append(
                            CheckFinding(
                                "warning",
                                "manifest",
                                "__manifest__.py",
                                1,
                                f"Asset entry '{pat}' in bundle '{bname}' matches 0 files.",
                            )
                        )


def _parse_relative_imports(init_path: Path) -> set[str]:
    """Return top-level relative module names imported by an __init__.py file."""
    try:
        tree = ast.parse(init_path.read_text(encoding="utf-8", errors="replace"), filename=str(init_path))
    except SyntaxError:
        return set()
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level >= 1:
            if node.module:
                imported.add(node.module.split(".")[0])
            else:
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
    return imported


def _check_package_inits(module_path: Path, report: ModuleCheckReport) -> None:
    """Verify root __init__.py and Python subpackage imports so Odoo actually loads models & tests."""
    root_init = module_path / "__init__.py"
    code_subdirs = ("models", "controllers", "wizard", "wizards", "report", "reports")
    present_code_dirs = [d for d in code_subdirs if (module_path / d).is_dir() and any((module_path / d).glob("*.py"))]

    if not root_init.is_file():
        expected = "\n".join(f"from . import {d}" for d in present_code_dirs) or "# empty package init"
        report.findings.append(
            CheckFinding(
                "critical",
                "python",
                "__init__.py",
                1,
                "Missing root __init__.py; Odoo will NOT import Python models, controllers, or tests without it.",
                f"Create {module_path.name}/__init__.py with:\n{expected}",
            )
        )
        return

    root_imports = _parse_relative_imports(root_init)
    for d in present_code_dirs:
        if d not in root_imports:
            report.findings.append(
                CheckFinding(
                    "critical",
                    "python",
                    "__init__.py",
                    1,
                    f"Root __init__.py does not import '{d}' (contains Python files that Odoo will silently skip).",
                    f"Add `from . import {d}` to {module_path.name}/__init__.py.",
                )
            )
        sub_dir = module_path / d
        sub_init = sub_dir / "__init__.py"
        py_stems = sorted(p.stem for p in sub_dir.glob("*.py") if p.name != "__init__.py")
        if not py_stems:
            continue
        if not sub_init.is_file():
            expected = "\n".join(f"from . import {s}" for s in py_stems)
            report.findings.append(
                CheckFinding(
                    "critical",
                    "python",
                    f"{d}/__init__.py",
                    1,
                    f"Missing {d}/__init__.py; Odoo will NOT import {d}/*.py files.",
                    f"Create {d}/__init__.py with:\n{expected}",
                )
            )
        else:
            sub_imports = _parse_relative_imports(sub_init)
            missing = [s for s in py_stems if s not in sub_imports]
            if missing:
                report.findings.append(
                    CheckFinding(
                        "critical",
                        "python",
                        f"{d}/__init__.py",
                        1,
                        f"{d}/__init__.py does not import: {', '.join(missing)}.",
                        "Add `from . import " + ", ".join(missing) + f"` to {d}/__init__.py.",
                    )
                )


def _check_python_files(
    module_path: Path,
    db: V4SnapshotDB,
    vnum: float,
    defined_models: set[str],
    inherited_models: dict[str, set[str]],
    report: ModuleCheckReport,
) -> None:
    for py_file in sorted(module_path.glob("**/*.py")):
        if py_file.name == "__manifest__.py":
            continue
        rel = str(py_file.relative_to(module_path))
        src = py_file.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(src, filename=rel)
        except SyntaxError as exc:
            report.findings.append(
                CheckFinding("critical", "python", rel, exc.lineno or 1, f"Python syntax error: {exc.msg}")
            )
            continue

        is_controller_file = "controllers/" in rel
        is_test_file = "tests/" in rel

        # Import checks
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("odoo.osv"):
                        sev = "critical" if vnum >= 20.0 else "warning"
                        report.findings.append(
                            CheckFinding(
                                sev,
                                "python",
                                rel,
                                node.lineno,
                                f"Import '{alias.name}' is {'REMOVED in Odoo 20.0' if vnum >= 20.0 else 'deprecated in 19.0+'}.",
                                "Use `from odoo.fields import Domain` (Domain.AND, Domain.OR, ~Domain(...)).",
                            )
                        )
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("odoo.osv"):
                sev = "critical" if vnum >= 20.0 else "warning"
                report.findings.append(
                    CheckFinding(
                        sev,
                        "python",
                        rel,
                        node.lineno,
                        f"Import from '{node.module}' is {'REMOVED in Odoo 20.0' if vnum >= 20.0 else 'deprecated in 19.0+'}.",
                        "Use `from odoo.fields import Domain`.",
                    )
                )

        # Class-level checks
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue

            model_name = None
            inherits: list[str] = []
            is_transient_or_abstract = any(
                "TransientModel" in ast.unparse(b) or "AbstractModel" in ast.unparse(b) for b in node.bases
            )

            for item in node.body:
                if isinstance(item, ast.Assign):
                    for t in item.targets:
                        if not isinstance(t, ast.Name):
                            continue
                        if (
                            t.id == "_name"
                            and isinstance(item.value, ast.Constant)
                            and isinstance(item.value.value, str)
                        ):
                            model_name = item.value.value
                        elif t.id == "_inherit":
                            if isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                                inherits.append(item.value.value)
                            elif isinstance(item.value, (ast.List, ast.Tuple)):
                                for e in item.value.elts:
                                    if isinstance(e, ast.Constant) and isinstance(e.value, str):
                                        inherits.append(e.value)
                        elif t.id == "_sql_constraints" and vnum >= 19.0:
                            report.findings.append(
                                CheckFinding(
                                    "warning",
                                    "python",
                                    rel,
                                    item.lineno,
                                    "`_sql_constraints` is deprecated in Odoo 19.0+.",
                                    "Use `_my_uniq = models.Constraint('unique (...)', 'Message')`.",
                                )
                            )

            if model_name and not is_transient_or_abstract and model_name not in inherits:
                defined_models.add(model_name)

            eff_model = model_name or (inherits[0] if inherits else None)
            if eff_model and inherits:
                inherited_models.setdefault(eff_model, set()).update(inherits)

            # Check methods
            for item in node.body:
                if not isinstance(item, ast.FunctionDef):
                    continue
                dec_strs = [ast.unparse(d) for d in item.decorator_list]

                # create() without @api.model_create_multi
                if item.name == "create" and eff_model and not any("model_create_multi" in d for d in dec_strs):
                    report.findings.append(
                        CheckFinding(
                            "critical",
                            "python",
                            rel,
                            item.lineno,
                            f"`{eff_model}.create()` is missing `@api.model_create_multi`.",
                            "Decorate with `@api.model_create_multi` and iterate `for vals in vals_list:`.",
                        )
                    )

                # Controller route type='json' in 19.0+
                if is_controller_file and vnum >= 19.0:
                    for d in dec_strs:
                        if "route(" in d and ("type='json'" in d or 'type="json"' in d):
                            report.findings.append(
                                CheckFinding(
                                    "warning",
                                    "python",
                                    rel,
                                    item.lineno,
                                    "Controller `@http.route` uses deprecated `type='json'` in Odoo 19.0+.",
                                    "Use `type='jsonrpc'`.",
                                )
                            )

                # Inspect AST calls inside method
                for sub in ast.walk(item):
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                        if sub.func.attr == "read_group" and vnum >= 17.0:
                            report.findings.append(
                                CheckFinding(
                                    "warning",
                                    "python",
                                    rel,
                                    sub.lineno,
                                    "Call to deprecated `.read_group()`.",
                                    "Use `._read_group(domain, groupby=[...], aggregates=[...])` (returns tuples).",
                                )
                            )
                        if sub.func.attr == "sudo" and is_controller_file:
                            report.findings.append(
                                CheckFinding(
                                    "warning",
                                    "security",
                                    rel,
                                    sub.lineno,
                                    "`.sudo()` used inside HTTP controller — risk of bypassing ACLs/record rules.",
                                    "Remove `.sudo()` or verify explicit `check_access()` / record ownership.",
                                )
                            )

                # N+1 detection: search() / search_count() inside `for ... in self:`
                for sub in ast.walk(item):
                    if isinstance(sub, ast.For) and isinstance(sub.iter, ast.Name) and sub.iter.id == "self":
                        for inner in ast.walk(sub):
                            if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute):
                                if inner.func.attr in ("search", "search_count"):
                                    report.findings.append(
                                        CheckFinding(
                                            "warning",
                                            "python",
                                            rel,
                                            inner.lineno,
                                            f"Potential N+1 query: `.{inner.func.attr}()` called inside `for ... in self:` loop.",
                                            "Batch outside the loop with `_read_group(..., groupby=[...], aggregates=[...])`.",
                                        )
                                    )

                # Check @api.depends / @api.constrains fields against target snapshot for inherited standard models
                if eff_model:
                    snap_model = db.get_model(eff_model)
                    if snap_model is not None:
                        known_fields = set(snap_model["fields"].keys())
                        # Also allow locally defined fields in this class
                        for ci in node.body:
                            if isinstance(ci, ast.Assign):
                                for ct in ci.targets:
                                    if isinstance(ct, ast.Name):
                                        known_fields.add(ct.id)
                        for dec in item.decorator_list:
                            if (
                                isinstance(dec, ast.Call)
                                and isinstance(dec.func, ast.Attribute)
                                and dec.func.attr in ("depends", "constrains", "onchange")
                            ):
                                for arg in dec.args:
                                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                        root_f = arg.value.split(".")[0]
                                        if root_f and root_f not in known_fields and not root_f.startswith("_"):
                                            hint = _suggest_renamed_field(eff_model, root_f, vnum)
                                            report.findings.append(
                                                CheckFinding(
                                                    "critical",
                                                    "python",
                                                    rel,
                                                    dec.lineno,
                                                    f"Field '{root_f}' in `@api.{dec.func.attr}` does not exist on `{eff_model}` in Odoo {db.version}.",
                                                    hint
                                                    or f"Call `odoo_model('{eff_model}', '{db.version}')` to verify exact field names.",
                                                )
                                            )

        # Cross-cutting 19.0+ test/model pitfall: res.users groups_id -> group_ids
        if vnum >= 19.0 and ("'groups_id'" in src or '"groups_id"' in src):
            if "res.users" in src or is_test_file:
                report.findings.append(
                    CheckFinding(
                        "critical",
                        "security",
                        rel,
                        1,
                        "`groups_id` on `res.users` was REMOVED in Odoo 19.0+.",
                        "Use `group_ids` instead of `groups_id`.",
                    )
                )


def _suggest_renamed_field(model: str, field: str, vnum: float) -> str:
    renames = {
        ("sale.order.line", "tax_id"): "Renamed to `tax_ids` in Odoo 19.0+.",
        ("sale.order.line", "product_uom"): "Renamed to `product_uom_id` in Odoo 19.0+.",
        ("sale.order.line", "product_packaging_id"): "Removed in Odoo 19.0+ (unified into UoM).",
        ("stock.picking", "move_ids_without_package"): "Removed in Odoo 19.0+; use `move_ids`.",
        ("res.users", "groups_id"): "Renamed to `group_ids` in Odoo 19.0+.",
        ("res.groups", "category_id"): "Removed in Odoo 19.0+; use `privilege_id` referencing `res.groups.privilege`.",
        ("res.groups", "users"): "Renamed to `user_ids` in Odoo 19.0+.",
        (
            "product.template",
            "detailed_type",
        ): "Merged into `type` ('consu', 'service', 'combo') + `is_storable` in 18.0+.",
    }
    return renames.get((model, field), "")


def _check_xml_files(
    module_path: Path,
    db: V4SnapshotDB,
    vnum: float,
    defined_xmlids: set[str],
    report: ModuleCheckReport,
) -> None:
    for xml_file in sorted(module_path.glob("**/*.xml")):
        rel = str(xml_file.relative_to(module_path))
        if rel.startswith("static/"):
            continue
        try:
            tree = etree.parse(str(xml_file))
        except etree.XMLSyntaxError as exc:
            report.findings.append(CheckFinding("critical", "view", rel, exc.lineno or 1, f"XML syntax error: {exc}"))
            continue

        root = tree.getroot()
        for rec in root.iter("record"):
            rid = rec.get("id") or ""
            rmodel = rec.get("model") or ""
            if rid:
                defined_xmlids.add(rid)
                defined_xmlids.add(f"{module_path.name}.{rid}")

            # 1. ir.ui.view checks (RelaxNG + XPath + legacy syntax)
            if rmodel == "ir.ui.view":
                report.views_checked += 1
                inherit_ref = ""
                arch_field = None
                for fe in rec.findall("field"):
                    if fe.get("name") == "inherit_id":
                        inherit_ref = fe.get("ref") or ""
                    elif fe.get("name") == "arch":
                        arch_field = fe

                # An inherited view can hold several changes next to each other, and comments between them
                changes = [node for node in arch_field if isinstance(node.tag, str)] if arch_field is not None else []
                if not changes:
                    continue

                arch_root = changes[0]
                arch_str = "".join(etree.tostring(node, encoding="unicode") for node in changes)

                # Legacy syntax checks
                if vnum >= 18.0 and any(node.xpath("descendant-or-self::tree") for node in changes):
                    report.findings.append(
                        CheckFinding(
                            "critical",
                            "view",
                            rel,
                            arch_root.sourceline or 1,
                            f"View `{rid}` uses legacy `<tree>` tag (rejected in Odoo {db.version}).",
                            "Replace `<tree>` with `<list>` (including inside xpaths!).",
                        )
                    )
                if vnum >= 17.0 and ("attrs=" in arch_str or "states=" in arch_str):
                    report.findings.append(
                        CheckFinding(
                            "critical",
                            "view",
                            rel,
                            arch_root.sourceline or 1,
                            f"View `{rid}` uses removed `attrs=` or `states=` attribute.",
                            'Replace with inline Python expressions: `invisible="..."`, `readonly="..."`, `required="..."`.',
                        )
                    )
                if vnum >= 18.0 and "kanban-box" in arch_str:
                    report.findings.append(
                        CheckFinding(
                            "critical",
                            "view",
                            rel,
                            arch_root.sourceline or 1,
                            f'Kanban view `{rid}` uses removed `t-name="kanban-box"`.',
                            'Use `<t t-name="card">` in Odoo 18.0+.',
                        )
                    )

                # Official RelaxNG validation on non-inherited base views!
                if not inherit_ref and arch_root.tag in (
                    "list",
                    "tree",
                    "search",
                    "calendar",
                    "pivot",
                    "graph",
                    "activity",
                ):
                    rng_errors = db.validate_view_rng(arch_root)
                    report.rng_validated += rng_errors is not None
                    for rerr in rng_errors or ():
                        fix_hint = ""
                        if arch_root.tag == "search" and "Invalid attribute" in rerr and "element group" in rerr:
                            fix_hint = "In Odoo 19.0+, `<group>` inside `<search>` must have NO `expand` or `string` attributes — use bare `<group>`!"
                        report.findings.append(
                            CheckFinding(
                                "critical",
                                "rng",
                                rel,
                                arch_root.sourceline or 1,
                                f"RelaxNG schema violation in `{rid}` (<{arch_root.tag}>): {rerr}",
                                fix_hint,
                            )
                        )

                # Live XPath verification against resolved target view in SQLite v4!
                if inherit_ref:
                    resolved = db.resolve_view(inherit_ref)
                    if resolved is None:
                        if "." in inherit_ref and not inherit_ref.startswith(f"{module_path.name}."):
                            report.findings.append(
                                CheckFinding(
                                    "warning",
                                    "xpath",
                                    rel,
                                    rec.sourceline or 1,
                                    f"Parent view `{inherit_ref}` not found in Odoo {db.version} snapshot.",
                                )
                            )
                    else:
                        for xp in arch_field.iter("xpath"):
                            expr = xp.get("expr") or ""
                            if not expr:
                                continue
                            report.xpaths_verified += 1
                            res = db.test_xpath(resolved["arch"], expr)
                            if not res["valid"] and res.get("tested", True):
                                hint = ""
                                if "move_ids_without_package" in expr and vnum >= 19.0:
                                    hint = "In Odoo 19.0+, `move_ids_without_package` was removed; target `//field[@name='move_ids']/list/...`."
                                elif "tax_id" in expr and "tax_ids" not in expr and vnum >= 19.0:
                                    hint = "In Odoo 19.0+, `sale.order.line` renamed `tax_id` to `tax_ids`."
                                elif "/tree" in expr and vnum >= 18.0:
                                    hint = "Replace `/tree` with `/list` in your xpath."
                                report.findings.append(
                                    CheckFinding(
                                        "critical",
                                        "xpath",
                                        rel,
                                        xp.sourceline or 1,
                                        f"XPath `{expr}` in `{rid}` matched 0 elements on resolved `{inherit_ref}` ({res['error']}).",
                                        hint
                                        or f"Call `odoo_view('{inherit_ref}', '{db.version}')` to inspect exact arch anchors.",
                                    )
                                )

            # 2. ir.actions.act_window view_mode 'tree' check
            elif rmodel == "ir.actions.act_window" and vnum >= 18.0:
                for fe in rec.findall("field"):
                    if fe.get("name") == "view_mode" and "tree" in (fe.text or ""):
                        report.findings.append(
                            CheckFinding(
                                "critical",
                                "view",
                                rel,
                                fe.sourceline or 1,
                                f"Action `{rid}` uses `tree` in `view_mode` (`{fe.text}`).",
                                "Replace `tree` with `list` in `view_mode`.",
                            )
                        )

            # 3. ir.cron removed fields in 18.0+
            elif rmodel == "ir.cron" and vnum >= 18.0:
                for fe in rec.findall("field"):
                    if fe.get("name") in ("numbercall", "doall"):
                        report.findings.append(
                            CheckFinding(
                                "critical",
                                "view",
                                rel,
                                fe.sourceline or 1,
                                f"`ir.cron` record `{rid}` sets removed field `{fe.get('name')}` (removed in Odoo 18.0+).",
                                f'Remove `<field name="{fe.get("name")}">` completely.',
                            )
                        )

            # 4. res.groups 19.0+ breaking changes & ir.rule removal in 20.0+
            elif rmodel == "ir.rule" and vnum >= 20.0:
                report.findings.append(
                    CheckFinding(
                        "critical",
                        "security",
                        rel,
                        rec.sourceline or 1,
                        f"`ir.rule` model was REMOVED in Odoo 20.0 (record `{rid}` will crash with KeyError: 'ir.rule'!).",
                        "Unified into `ir.access` (`security/ir.access.csv` with columns `id,name,model_id,group_id/id,operation,domain`). Empty `group_id/id` = global restriction (e.g. multi-company); non-empty `group_id/id` = group permission with optional `domain`.",
                    )
                )

            elif rmodel == "res.groups" and vnum >= 19.0:
                for fe in rec.findall("field"):
                    if fe.get("name") == "category_id":
                        report.findings.append(
                            CheckFinding(
                                "critical",
                                "security",
                                rel,
                                fe.sourceline or 1,
                                f"`res.groups` record `{rid}` sets removed field `category_id` (removed in Odoo 19.0+).",
                                'Define a `res.groups.privilege` record (with `category_id`) and reference it via `<field name="privilege_id" ref="..."/>` on `res.groups`.',
                            )
                        )
                    elif fe.get("name") == "users":
                        report.findings.append(
                            CheckFinding(
                                "critical",
                                "security",
                                rel,
                                fe.sourceline or 1,
                                f"`res.groups` record `{rid}` uses removed field `users` (renamed to `user_ids` in 19.0+).",
                                'Rename `<field name="users">` to `<field name="user_ids">`.',
                            )
                        )

            # 5. ir.actions.report groups_id -> group_ids in 19.0+
            elif rmodel == "ir.actions.report" and vnum >= 19.0:
                for fe in rec.findall("field"):
                    if fe.get("name") == "groups_id":
                        report.findings.append(
                            CheckFinding(
                                "critical",
                                "view",
                                rel,
                                fe.sourceline or 1,
                                f"`ir.actions.report` record `{rid}` uses removed `groups_id` (renamed to `group_ids` in 19.0+).",
                                "Rename `groups_id` to `group_ids`.",
                            )
                        )

            # 6. mail.template legacy Jinja2 check
            elif rmodel == "mail.template" and "${object." in etree.tostring(rec, encoding="unicode"):
                report.findings.append(
                    CheckFinding(
                        "critical",
                        "view",
                        rel,
                        rec.sourceline or 1,
                        f"`mail.template` record `{rid}` uses legacy Jinja2 `${{object.*}}` syntax.",
                        'Use QWeb `<t t-out="object.field"/>` in `body_html` and `{{ object.field }}` in text fields.',
                    )
                )


def _check_security_csv(
    module_path: Path,
    db: V4SnapshotDB,
    defined_models: set[str],
    defined_xmlids: set[str],
    report: ModuleCheckReport,
) -> None:
    vnum = _ver_num(db.version)
    legacy_csv = module_path / "security" / "ir.model.access.csv"
    v20_csv = module_path / "security" / "ir.access.csv"
    covered_models: set[str] = set()

    if vnum >= 20.0 and legacy_csv.is_file():
        report.findings.append(
            CheckFinding(
                "critical",
                "security",
                "security/ir.model.access.csv",
                1,
                "`ir.model.access` was REMOVED in Odoo 20.0 and replaced by unified `ir.access` (`security/ir.access.csv`).",
                "Replace `security/ir.model.access.csv` and `<record model='ir.rule'>` with `security/ir.access.csv` (`id,name,model_id,group_id/id,operation,domain`).",
            )
        )

    csv_path = v20_csv if (vnum >= 20.0 and v20_csv.is_file()) else legacy_csv
    if csv_path.is_file():
        try:
            with csv_path.open(encoding="utf-8", errors="replace", newline="") as fh:
                reader = csv.DictReader(fh)
                for lineno, row in enumerate(reader, start=2):
                    mref = (row.get("model_id") or row.get("model_id/id") or row.get("model_id:id") or "").strip()
                    mclean = mref.split(".")[-1]
                    if mclean.startswith("model_"):
                        mclean = mclean[6:].replace("_", ".")
                    elif "." in mref:
                        mclean = mref
                    if mclean:
                        covered_models.add(mclean)
                    grp = (row.get("group_id/id") or row.get("group_id:id") or "").strip()
                    if grp:
                        qgrp = grp if "." in grp else f"{module_path.name}.{grp}"
                        if grp not in defined_xmlids and qgrp not in defined_xmlids:
                            sec = db.query_security(qgrp)
                            if not any(g["xml_id"] == qgrp for g in sec["groups"]):
                                report.findings.append(
                                    CheckFinding(
                                        "warning",
                                        "security",
                                        str(csv_path.relative_to(module_path)),
                                        lineno,
                                        f"Group '{grp}' not found in module XML or Odoo {db.version} snapshot.",
                                    )
                                )
        except Exception as exc:
            report.findings.append(
                CheckFinding("critical", "security", str(csv_path.relative_to(module_path)), 1, f"Invalid CSV: {exc}")
            )

    expected_csv = "security/ir.access.csv" if vnum >= 20.0 else "security/ir.model.access.csv"
    for m in sorted(defined_models):
        if m not in covered_models:
            report.findings.append(
                CheckFinding(
                    "warning",
                    "security",
                    expected_csv,
                    1,
                    f"New model `{m}` has no access rule in `{expected_csv}`.",
                    f"Add an `{expected_csv}` row (and register it in manifest 'data') or non-admin users cannot access it.",
                )
            )


def _check_frontend_files(module_path: Path, vnum: float, report: ModuleCheckReport) -> None:
    static_src = module_path / "static" / "src"
    if not static_src.is_dir():
        return

    for js_file in sorted(static_src.glob("**/*.js")):
        rel = str(js_file.relative_to(module_path))
        txt = js_file.read_text(encoding="utf-8", errors="replace")
        if vnum >= 17.0:
            for m in _RE_THREE_ARG_PATCH.finditer(txt):
                ln = txt[: m.start()].count("\n") + 1
                report.findings.append(
                    CheckFinding(
                        "critical",
                        "owl_js",
                        rel,
                        ln,
                        "Legacy 3-argument `patch(target, 'name', {...})` used (removed in Odoo 17.0+).",
                        "Use 2-argument `patch(Target.prototype, { ... })` with `super.method(...)`.",
                    )
                )
            for m in _RE_FIELD_REG_ADD.finditer(txt):
                ln = txt[: m.start()].count("\n") + 1
                report.findings.append(
                    CheckFinding(
                        "warning",
                        "owl_js",
                        rel,
                        ln,
                        f"Field widget `{m.group(1)}` registers class `{m.group(2)}` directly instead of a descriptor object.",
                        "Pass `{ component: MyWidget, supportedTypes: [...] }` to `registry.category('fields').add(...)`.",
                    )
                )

    for xml_file in sorted(static_src.glob("**/*.xml")):
        rel = str(xml_file.relative_to(module_path))
        try:
            tree = etree.parse(str(xml_file))
            if tree.getroot().tag != "templates":
                report.findings.append(
                    CheckFinding(
                        "warning",
                        "owl_js",
                        rel,
                        1,
                        f'Static QWeb template root tag is `<{tree.getroot().tag}>`, expected `<templates xml:space="preserve">`.',
                    )
                )
        except etree.XMLSyntaxError as exc:
            report.findings.append(
                CheckFinding("critical", "owl_js", rel, exc.lineno or 1, f"Invalid static QWeb XML: {exc}")
            )


def _check_migration_scripts(module_path: Path, report: ModuleCheckReport) -> None:
    mig_dir = module_path / "migrations"
    if not mig_dir.is_dir():
        return
    for py_file in sorted(mig_dir.glob("**/*.py")):
        rel = str(py_file.relative_to(module_path))
        txt = py_file.read_text(encoding="utf-8", errors="replace")
        if "def migrate(" not in txt:
            report.findings.append(
                CheckFinding("critical", "migration", rel, 1, "Migration script missing `def migrate(cr, version):`.")
            )
        if "RENAME COLUMN" in txt.upper() and not any(
            k in txt for k in ("information_schema", "column_exists", "pg_attribute")
        ):
            report.findings.append(
                CheckFinding(
                    "warning",
                    "migration",
                    rel,
                    1,
                    "Migration runs `RENAME COLUMN` without an existence guard (not idempotent!).",
                    "Check `information_schema.columns` or `util.column_exists(cr, table, col)` before renaming.",
                )
            )
