"""Build full-stack SQLite v4 snapshots directly from ~/work/src/odoo/<version>.

Indexes EVERY Odoo layer with per-module provenance and topological load order:
- Python models (models/, wizard/, report/), fields, methods, constraints (models.Constraint & _sql_constraints)
- XML views (<record model="ir.ui.view"> AND <template>) in the files that the manifest lists
- OWL/JS components, registries, services, patches, static QWeb templates, manifest assets bundles
- Security: ir.model.access.csv, ir.rule, res.groups, res.groups.privilege
- Controllers/HTTP routes (including route type http/json/jsonrpc, auth, methods, csrf)
- Curated Odoo artifacts: ir.actions.*, ir.ui.menu, ir.cron, mail.template, ir.sequence
- Exact Odoo RelaxNG schemas (odoo/addons/base/rng/*.rng)
- upgrade-util public API (when available)
- Unified SQLite FTS5 search index
"""

from __future__ import annotations

import ast
import csv
import datetime as dt
import hashlib
import json
import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from lxml import etree

from sudoo.intelligence.module_parser import (
    _ast_to_str,
    _detect_super_calls,
    _extract_method_calls,
    _extract_route_patterns,
    _extract_self_field_refs,
    _find_route_decorator,
    _get_method_source,
    _parse_all_decorators,
    _parse_field_call,
    _parse_inherits_dict,
    _parse_parameters,
)
from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4_DDL, V4_SCHEMA_VERSION
from sudoo.intelligence.view_records import VIEW_COLUMNS, ViewCollector, qualify_xml_id
from sudoo.utils.paths import ODOO_MANIFEST_NAMES

logger = logging.getLogger(__name__)


def _cj(obj: Any) -> str:
    return json.dumps(obj, default=str, separators=(",", ":"))


# Artifact models we care about indexing (skip noisy demo/accounting/city rows)
CURATED_ARTIFACT_MODELS: dict[str, str] = {
    "ir.actions.act_window": "action_window",
    "ir.actions.server": "action_server",
    "ir.actions.report": "action_report",
    "ir.actions.client": "action_client",
    "ir.ui.menu": "menu",
    "ir.cron": "cron",
    "mail.template": "mail_template",
    "ir.sequence": "sequence",
}


# ---------------------------------------------------------------------------
# Manifest parser (including `assets`)
# ---------------------------------------------------------------------------


def _parse_manifest_full(addon_dir: Path) -> dict[str, Any] | None:
    mpath = None
    for name in ODOO_MANIFEST_NAMES:
        cand = addon_dir / name
        if cand.is_file():
            mpath = cand
            break
    if mpath is None:
        return None
    try:
        raw = ast.literal_eval(mpath.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    depends = [str(x) for x in (raw.get("depends") or []) if isinstance(x, str)]
    # `True` stands for all of depends. A module for some countries only installs itself for a company there.
    auto_install = raw.get("auto_install") or []
    installs_with = [str(x) for x in auto_install] if isinstance(auto_install, (list, tuple, set)) else depends
    return {
        "name": str(raw.get("name") or addon_dir.name),
        "version": str(raw.get("version") or ""),
        "category": str(raw.get("category") or ""),
        "summary": str(raw.get("summary") or "")[:300],
        "depends": depends,
        "data": [str(x) for x in (raw.get("data") or []) if isinstance(x, str)],
        "assets": raw.get("assets") if isinstance(raw.get("assets"), dict) else {},
        "auto_install": 1 if auto_install else 0,
        "installs_with": [] if raw.get("countries") else installs_with,
    }


def _load_order(modules: dict[str, dict[str, Any]], version: str) -> dict[str, int]:
    """The place of every module in the order in which Odoo loads them.

    Odoo sorts by the longest way down to `base`, then by name over all modules at the same distance.
    From 19.0 a `test_` module follows directly after the last module it depends on.
    """
    tests_follow = version not in ("16.0", "17.0", "18.0")
    keys: dict[str, tuple[int, str]] = {}

    def sort_key(name: str, path: tuple[str, ...] = ()) -> tuple[int, str]:
        if name in keys:
            return keys[name]
        # Only `base` stands alone: a module that names no dependency still needs it. ``path`` stops a circle.
        path = (*path, name)
        depends = [dep for dep in modules[name]["depends"] if dep in modules] or ["base"]
        last = max((sort_key(dep, path) for dep in depends if dep in modules and dep not in path), default=(-1, ""))
        follows = tests_follow and name.startswith("test_")
        keys[name] = (last[0], f"{last[1]} {name}") if follows else (last[0] + 1, name)
        return keys[name]

    return {name: rank for rank, name in enumerate(sorted(modules, key=sort_key))}


# ---------------------------------------------------------------------------
# Python Model / Constraint / Controller Parsers
# ---------------------------------------------------------------------------


def _format_signature(func_node: ast.FunctionDef) -> str:
    params = _parse_parameters(func_node)
    parts: list[str] = []
    for p in params:
        s = p.name
        if p.kind == "var_positional":
            s = f"*{s}"
        elif p.kind == "var_keyword":
            s = f"**{s}"
        if p.annotation:
            s += f": {p.annotation}"
        if p.default:
            s += f"={p.default}"
        parts.append(s)
    ret = f" -> {_ast_to_str(func_node.returns)}" if func_node.returns else ""
    return f"({', '.join(parts)}){ret}"


_FOLDERS_WITHOUT_MODELS = {"tests", "static", "controllers", "migrations", "upgrades", "i18n"}


def _parse_addon_models(
    addon_dir: Path,
    rel_addon_root: str,
    module_name: str,
    load_rank: int,
) -> tuple[dict[str, dict[str, Any]], list[tuple], list[tuple], list[tuple]]:
    """Parse the Python files of a module for models, fields, methods, constraints."""
    models_meta: dict[str, dict[str, Any]] = {}
    field_rows: list[tuple] = []
    method_rows: list[tuple] = []
    constraint_rows: list[tuple] = []

    # Most models stand in models/, but Odoo has some in model/, populate/ and other folders.
    folders = [d for d in sorted(addon_dir.iterdir()) if d.is_dir() and d.name not in _FOLDERS_WITHOUT_MODELS]
    folders.sort(key=lambda d: d.name != "models")
    py_files = [*sorted(addon_dir.glob("*.py")), *(path for d in folders for path in sorted(d.glob("**/*.py")))]

    for py_file in py_files:
        if py_file.name in ("__init__.py", *ODOO_MANIFEST_NAMES):
            continue
        try:
            src = py_file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src)
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        src_lines = src.splitlines()
        file_rel = f"{rel_addon_root}/{py_file.relative_to(addon_dir)}"

        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue

            model_type = "Model"
            for base in node.bases:
                bs = _ast_to_str(base)
                if "TransientModel" in bs:
                    model_type = "TransientModel"
                elif "AbstractModel" in bs:
                    model_type = "AbstractModel"

            model_name: str | None = None
            inherit: list[str] = []
            inherits_map: dict[str, str] = {}
            description = ""
            local_fields: list[tuple[str, Any, int]] = []
            local_constraints: list[tuple[str, str, str, str, int]] = []

            for item in node.body:
                # `name: Type = value` counts like `name = value`: res.partner writes its relations that way.
                if isinstance(item, (ast.Assign, ast.AnnAssign)) and item.value is not None:
                    for target in item.targets if isinstance(item, ast.Assign) else [item.target]:
                        if not isinstance(target, ast.Name):
                            continue
                        tname = target.id
                        if (
                            tname == "_name"
                            and isinstance(item.value, ast.Constant)
                            and isinstance(item.value.value, str)
                        ):
                            model_name = item.value.value
                        elif (
                            tname == "_description"
                            and isinstance(item.value, ast.Constant)
                            and isinstance(item.value.value, str)
                        ):
                            description = item.value.value
                        elif tname == "_inherit":
                            if isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                                inherit.append(item.value.value)
                            elif isinstance(item.value, (ast.List, ast.Tuple)):
                                for elt in item.value.elts:
                                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                        inherit.append(elt.value)
                        elif tname == "_inherits" and isinstance(item.value, ast.Dict):
                            inherits_map.update(_parse_inherits_dict(item.value))
                        elif tname == "_sql_constraints" and isinstance(item.value, (ast.List, ast.Tuple)):
                            for elt in item.value.elts:
                                if isinstance(elt, (ast.Tuple, ast.List)) and len(elt.elts) >= 2:
                                    cname = _ast_to_str(elt.elts[0]).strip("'\"")
                                    cdef = _ast_to_str(elt.elts[1]).strip("'\"")
                                    cmsg = _ast_to_str(elt.elts[2]).strip("'\"") if len(elt.elts) >= 3 else ""
                                    local_constraints.append((cname, "sql_constraint", cdef, cmsg, item.lineno))
                        elif isinstance(item.value, ast.Call):
                            # Check models.Constraint / models.UniqueIndex / models.Index
                            fn_str = _ast_to_str(item.value.func)
                            if fn_str in (
                                "models.Constraint",
                                "Constraint",
                                "models.UniqueIndex",
                                "UniqueIndex",
                                "models.Index",
                                "Index",
                            ):
                                ckind = fn_str.split(".")[-1]
                                cdef = _ast_to_str(item.value.args[0]).strip("'\"") if item.value.args else ""
                                cmsg = _ast_to_str(item.value.args[1]).strip("'\"") if len(item.value.args) > 1 else ""
                                local_constraints.append((tname, ckind, cdef, cmsg, item.lineno))
                            else:
                                fdef = _parse_field_call(tname, item.value)
                                if fdef is not None:
                                    local_fields.append((tname, fdef, item.lineno))
                                    # `delegate=True` is another way to write `_inherits` (ir.cron takes its name so).
                                    if fdef.comodel_name and "delegate" in fdef.attrs:
                                        inherits_map[fdef.comodel_name] = tname

            eff_name = model_name or (inherit[0] if inherit else None)
            if not eff_name:
                continue

            mm = models_meta.setdefault(
                eff_name,
                {
                    "description": description,
                    "model_type": model_type,
                    "inherit": [],
                    "inherits": {},
                },
            )
            if description and not mm["description"]:
                mm["description"] = description
            if model_type != "Model":
                mm["model_type"] = model_type
            for inh in inherit:
                if inh not in mm["inherit"]:
                    mm["inherit"].append(inh)
            mm["inherits"].update(inherits_map)

            for fname, fdef, lineno in local_fields:
                store_val = None if fdef.store is None else (1 if fdef.store else 0)
                field_rows.append(
                    (
                        eff_name,
                        fname,
                        module_name,
                        load_rank,
                        0,  # is_winner computed after all modules scanned
                        fdef.field_type,
                        fdef.comodel_name,
                        fdef.inverse_name,
                        fdef.related,
                        fdef.compute,
                        store_val,
                        1 if fdef.required else 0,
                        1 if fdef.readonly else 0,
                        fdef.string,
                        _cj(fdef.selection_keys),
                        fdef.domain,
                        _cj(fdef.attrs),
                        file_rel,
                        lineno,
                    )
                )

            for cname, ckind, cdef, cmsg, lineno in local_constraints:
                constraint_rows.append((eff_name, cname, ckind, cdef, cmsg, module_name, file_rel, lineno))

            for item in node.body:
                if not isinstance(item, ast.FunctionDef):
                    continue
                sig = _format_signature(item)
                decs = [d.raw for d in _parse_all_decorators(item)]
                calls_super = 1 if _detect_super_calls(item) else 0
                self_refs = _extract_self_field_refs(item)
                mcalls = _extract_method_calls(item)
                msrc = _get_method_source(item, src_lines)
                # Cap individual method source stored in SQLite to 8 KB to keep DB compact
                if len(msrc) > 8000:
                    msrc = msrc[:8000] + "\n# ... (truncated; use odoo_read_source for full method)"
                bhash = hashlib.sha256(msrc.encode("utf-8", errors="replace")).hexdigest()[:16] if msrc else ""
                method_rows.append(
                    (
                        eff_name,
                        item.name,
                        module_name,
                        load_rank,
                        0,
                        sig,
                        _cj(decs),
                        calls_super,
                        _cj(self_refs[:50]),
                        _cj(mcalls[:50]),
                        bhash,
                        msrc,
                        file_rel,
                        item.lineno,
                    )
                )

    return models_meta, field_rows, method_rows, constraint_rows


def _parse_addon_routes(addon_dir: Path, rel_addon_root: str, module_name: str) -> list[tuple]:
    ctrl_dir = addon_dir / "controllers"
    if not ctrl_dir.is_dir():
        return []
    rows: list[tuple] = []
    for py_file in sorted(ctrl_dir.glob("**/*.py")):
        if py_file.name == "__init__.py":
            continue
        try:
            src = py_file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src)
        except Exception:
            continue
        file_rel = f"{rel_addon_root}/{py_file.relative_to(addon_dir)}"
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            if not any("Controller" in _ast_to_str(b) for b in node.bases):
                continue
            for item in node.body:
                if not isinstance(item, ast.FunctionDef):
                    continue
                rdec = _find_route_decorator(item)
                if rdec is None:
                    continue
                patterns = _extract_route_patterns(rdec)
                rtype = "http"
                auth = "user"
                methods: list[str] = []
                csrf = 1
                website = 0
                for kw in rdec.keywords:
                    if kw.arg == "type" and isinstance(kw.value, ast.Constant):
                        rtype = str(kw.value.value)
                    elif kw.arg == "auth" and isinstance(kw.value, ast.Constant):
                        auth = str(kw.value.value)
                    elif kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                        methods = [str(e.value) for e in kw.value.elts if isinstance(e, ast.Constant)]
                    elif kw.arg == "csrf" and isinstance(kw.value, ast.Constant):
                        csrf = 1 if kw.value.value else 0
                    elif kw.arg == "website" and isinstance(kw.value, ast.Constant):
                        website = 1 if kw.value.value else 0
                sig = _format_signature(item)
                for pat in patterns or [""]:
                    rows.append(
                        (
                            pat,
                            node.name,
                            item.name,
                            rtype,
                            auth,
                            _cj(methods),
                            csrf,
                            website,
                            sig,
                            module_name,
                            file_rel,
                            item.lineno,
                        )
                    )
    return rows


# ---------------------------------------------------------------------------
# XML Views, Templates, Security (ACL / ir.rule / res.groups / privilege) & Artifacts
# ---------------------------------------------------------------------------


def _xml_files(addon_dir: Path, manifest: dict[str, Any]) -> list[Path]:
    """The XML files that Odoo loads when it installs a module, in this order. It does not look at any other file."""
    return [addon_dir / name for name in dict.fromkeys(manifest["data"]) if name.endswith(".xml")]


def _model_ref(ref: str) -> str:
    """`sale.model_sale_order` becomes `model_sale_order`. A plain model name stays as it is."""
    short = ref.strip().split(".")[-1]
    return short if short.startswith("model_") else ref.strip()


def _with_model_names(rows: list[tuple], models: dict[str, Any]) -> list[tuple]:
    """Replace `model_l10n_latam_document_type` by the name of the model, in the third column of each row.

    An external id has an underscore for every dot, so only the list of models tells them apart.
    """
    names = {f"model_{name.replace('.', '_')}": name for name in models}
    return [
        (*row[:2], names.get(row[2], row[2].removeprefix("model_").replace("_", ".")), *row[3:])
        if row[2].startswith("model_")
        else row
        for row in rows
    ]


def _parse_addon_xml_and_security(
    addon_dir: Path,
    rel_addon_root: str,
    module_name: str,
    load_rank: int,
    manifest: dict[str, Any],
    views: ViewCollector,
) -> tuple[list[tuple], list[tuple], list[tuple], list[tuple], list[tuple]]:
    """Add the module's views to ``views`` and parse its ACL CSV, security XML and curated artifacts."""
    acl_rows: list[tuple] = []
    rule_rows: list[tuple] = []
    group_rows: list[tuple] = []
    priv_rows: list[tuple] = []
    artifact_rows: list[tuple] = []

    # 1a. ir.model.access.csv (Odoo <= 19.0)
    for csv_path in sorted(addon_dir.glob("**/ir.model.access.csv")):
        try:
            with csv_path.open(encoding="utf-8", errors="replace", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    rid = (row.get("id") or "").strip()
                    if not rid:
                        continue
                    grp = (row.get("group_id:id") or row.get("group_id/id") or "").strip()
                    if grp and "." not in grp:
                        grp = f"{module_name}.{grp}"
                    acl_rows.append(
                        (
                            qualify_xml_id(rid, module_name),
                            (row.get("name") or "").strip(),
                            _model_ref(row.get("model_id:id") or row.get("model_id/id") or ""),
                            grp,
                            1 if (row.get("perm_read") or "").strip() == "1" else 0,
                            1 if (row.get("perm_write") or "").strip() == "1" else 0,
                            1 if (row.get("perm_create") or "").strip() == "1" else 0,
                            1 if (row.get("perm_unlink") or "").strip() == "1" else 0,
                            module_name,
                        )
                    )
        except Exception:
            continue

    # 1b. ir.access.csv (Odoo 20.0+ unified ACL + record-rule model `ir.access`)
    for csv_path in sorted(addon_dir.glob("**/ir.access.csv")):
        file_rel_csv = f"{rel_addon_root}/{csv_path.relative_to(addon_dir)}"
        try:
            with csv_path.open(encoding="utf-8", errors="replace", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    rid = (row.get("id") or "").strip()
                    if not rid:
                        continue
                    m_clean = _model_ref(row.get("model_id") or row.get("model_id/id") or row.get("model_id:id") or "")
                    grp = (row.get("group_id/id") or row.get("group_id:id") or "").strip()
                    if grp and "." not in grp:
                        grp = f"{module_name}.{grp}"
                    op = (row.get("operation") or "").strip().lower()
                    dom = (row.get("domain") or "").strip()
                    qid = qualify_xml_id(rid, module_name)
                    pr = 1 if "r" in op else 0
                    pw = 1 if "u" in op else 0
                    pc = 1 if "c" in op else 0
                    pd = 1 if "d" in op else 0
                    acl_rows.append((qid, (row.get("name") or "").strip(), m_clean, grp, pr, pw, pc, pd, module_name))
                    if dom or not grp:
                        rule_rows.append(
                            (
                                qid,
                                (row.get("name") or rid).strip(),
                                m_clean,
                                dom or "[(1, '=', 1)]",
                                _cj([grp] if grp else []),
                                0 if grp else 1,
                                pr,
                                pw,
                                pc,
                                pd,
                                module_name,
                                file_rel_csv,
                            )
                        )
        except Exception:
            continue

    # 2. XML files
    for xml_file in _xml_files(addon_dir, manifest):
        try:
            tree = etree.parse(str(xml_file))
        except Exception:
            continue
        root = tree.getroot()
        file_rel = f"{rel_addon_root}/{xml_file.relative_to(addon_dir)}"

        # 2a. <template> and <record model="ir.ui.view">
        views.add_file(root, module_name, load_rank, file_rel)

        # 2b. <menuitem id="..." .../> shorthand -> curated menu artifact
        for mi in root.iter("menuitem"):
            mid = (mi.get("id") or "").strip()
            if not mid:
                continue
            qmid = qualify_xml_id(mid, module_name)
            fdict = {k: v for k, v in mi.attrib.items() if k != "id"}
            artifact_rows.append((qmid, "menu", "", mi.get("name") or mid, _cj(fdict), module_name, file_rel))

        # 2c. <record id="..." model="...">
        for rec in root.iter("record"):
            rmodel = (rec.get("model") or "").strip()
            rid = (rec.get("id") or "").strip()
            if not rmodel or not rid or rmodel == "ir.ui.view":
                continue
            qid = qualify_xml_id(rid, module_name)

            # Extract fields dict for security / curated artifacts
            fvals: dict[str, str] = {}
            for fe in rec.findall("field"):
                fn = fe.get("name") or ""
                if not fn:
                    continue
                if fe.get("ref"):
                    fvals[fn] = f"ref({fe.get('ref')})"
                elif fe.get("eval"):
                    fvals[fn] = f"eval({fe.get('eval')})"
                elif fe.text and fe.text.strip():
                    fvals[fn] = fe.text.strip()[:500]

            if rmodel == "ir.rule":
                mname = _model_ref(fvals.get("model_id", "").removeprefix("ref(").rstrip(")"))
                grps_raw = fvals.get("groups", "")
                grps = re.findall(r"ref\(['\"]([^'\"]+)['\"]\)", grps_raw)
                grps = [qualify_xml_id(g, module_name) for g in grps]
                is_global = 0 if grps else 1
                if "global" in fvals and "False" in fvals["global"]:
                    is_global = 0
                rule_rows.append(
                    (
                        qid,
                        fvals.get("name", rid),
                        mname,
                        fvals.get("domain_force", ""),
                        _cj(grps),
                        is_global,
                        0 if fvals.get("perm_read") in ("0", "False", "eval(False)") else 1,
                        0 if fvals.get("perm_write") in ("0", "False", "eval(False)") else 1,
                        0 if fvals.get("perm_create") in ("0", "False", "eval(False)") else 1,
                        0 if fvals.get("perm_unlink") in ("0", "False", "eval(False)") else 1,
                        module_name,
                        file_rel,
                    )
                )
            elif rmodel == "res.groups":
                cat = fvals.get("category_id", "").replace("ref(", "").rstrip(")")
                priv = fvals.get("privilege_id", "").replace("ref(", "").rstrip(")")
                if priv and "." not in priv:
                    priv = f"{module_name}.{priv}"
                implied = [
                    qualify_xml_id(g, module_name)
                    for g in re.findall(r"ref\(['\"]([^'\"]+)['\"]\)", fvals.get("implied_ids", ""))
                ]
                group_rows.append((qid, fvals.get("name", rid), cat, priv, _cj(implied), module_name, file_rel))
            elif rmodel == "res.groups.privilege":
                cat = fvals.get("category_id", "").replace("ref(", "").rstrip(")")
                priv_rows.append((qid, fvals.get("name", rid), cat, module_name))
            elif rmodel in CURATED_ARTIFACT_MODELS:
                kind = CURATED_ARTIFACT_MODELS[rmodel]
                tmodel = fvals.get("res_model") or fvals.get("model") or ""
                if not tmodel and "model_" in fvals.get("model_id", ""):
                    tmodel = _model_ref(fvals["model_id"].removeprefix("ref(").rstrip(")"))
                artifact_rows.append((qid, kind, tmodel, fvals.get("name", rid), _cj(fvals), module_name, file_rel))

    return acl_rows, rule_rows, group_rows, priv_rows, artifact_rows


# ---------------------------------------------------------------------------
# OWL / JS / Static QWeb / Asset Bundles Parser
# ---------------------------------------------------------------------------

_RE_JS_CLASS = re.compile(r"class\s+(\w+)\s+extends\s+([\w.]+)")
_RE_JS_IMPORT = re.compile(
    r"import\s+(?:(?P<default>\w+)\s*,?\s*)?(?:\{(?P<named>[^}]+)\}\s*)?from\s+[\"'](?P<src>[^\"']+)[\"']"
)
_RE_JS_STATIC_TMPL = re.compile(r"static\s+template\s*=\s*[\"']([^\"']+)[\"']")
_RE_JS_PROPS = re.compile(r"static\s+props\s*=\s*\{([^}]{1,1500})\}", re.DOTALL)
_RE_JS_PROP_KEY = re.compile(r"^\s*[\"']?(\w+)[\"']?\s*:", re.MULTILINE)
_RE_JS_SERVICE = re.compile(r"useService\(\s*[\"']([^\"']+)[\"']\s*\)")
_RE_JS_HOOK = re.compile(
    r"\b(useState|useRef|useEffect|onWillStart|onMounted|onWillUnmount|onPatched|onWillUpdateProps|useSubEnv|useEnv|useComponent)\s*\("
)
_RE_JS_REG = re.compile(
    r"registry\s*\.\s*category\(\s*[\"']([^\"']+)[\"']\s*\)\s*\.\s*add\(\s*[\"']([^\"']+)[\"']\s*,\s*([^,\)\n]+)"
)
_RE_JS_PATCH = re.compile(r"\bpatch\(\s*([\w.]+(?:\.prototype)?)\s*,")


def _parse_addon_frontend(
    addon_dir: Path,
    rel_addon_root: str,
    module_name: str,
    assets_dict: dict[str, Any],
) -> tuple[list[tuple], list[tuple], list[tuple], list[tuple], list[tuple]]:
    comp_rows: list[tuple] = []
    reg_rows: list[tuple] = []
    patch_rows: list[tuple] = []
    qweb_rows: list[tuple] = []
    bundle_rows: list[tuple] = []

    # 1. Manifest assets
    for bname, entries in (assets_dict or {}).items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, str):
                bundle_rows.append((str(bname), module_name, "append", entry))
            elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
                bundle_rows.append((str(bname), module_name, str(entry[0]), str(entry[-1])))

    static_src = addon_dir / "static" / "src"
    if not static_src.is_dir():
        return comp_rows, reg_rows, patch_rows, qweb_rows, bundle_rows

    # 2. JS files
    for js_file in sorted(static_src.glob("**/*.js")):
        try:
            content = js_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        file_rel = f"{rel_addon_root}/{js_file.relative_to(addon_dir)}"
        imports = [m.group("src") for m in _RE_JS_IMPORT.finditer(content)][:25]

        for m in _RE_JS_CLASS.finditer(content):
            cname, cext = m.group(1), m.group(2)
            lineno = content[: m.start()].count("\n") + 1
            body = content[m.end() : m.end() + 4000]
            tmpl = ""
            tm = _RE_JS_STATIC_TMPL.search(body)
            if tm:
                tmpl = tm.group(1)
            else:
                ta = re.search(rf"\b{re.escape(cname)}\.template\s*=\s*[\"']([^\"']+)[\"']", content)
                if ta:
                    tmpl = ta.group(1)
            props: list[str] = []
            pm = _RE_JS_PROPS.search(body)
            if pm:
                props = _RE_JS_PROP_KEY.findall(pm.group(1))[:30]
            services = sorted(set(_RE_JS_SERVICE.findall(body)))
            hooks = sorted(set(_RE_JS_HOOK.findall(body)))
            comp_rows.append(
                (cname, cext, tmpl, _cj(props), _cj(services), _cj(hooks), _cj(imports), module_name, file_rel, lineno)
            )

        for m in _RE_JS_REG.finditer(content):
            lineno = content[: m.start()].count("\n") + 1
            reg_rows.append((m.group(1), m.group(2), m.group(3).strip()[:120], module_name, file_rel, lineno))

        for m in _RE_JS_PATCH.finditer(content):
            lineno = content[: m.start()].count("\n") + 1
            patch_rows.append((m.group(1), module_name, file_rel, lineno))

    # 3. Static QWeb XML templates
    for xml_file in sorted(static_src.glob("**/*.xml")):
        try:
            tree = etree.parse(str(xml_file))
        except Exception:
            continue
        file_rel = f"{rel_addon_root}/{xml_file.relative_to(addon_dir)}"
        for tnode in tree.getroot().iter("t"):
            tname = (tnode.get("t-name") or "").strip()
            tinh = (tnode.get("t-inherit") or "").strip()
            if not tname and not tinh:
                continue
            arch = etree.tostring(tnode, encoding="unicode", pretty_print=True)
            if len(arch) > 6000:
                arch = arch[:6000]
            qweb_rows.append(
                (
                    tname or tinh,
                    tinh,
                    (tnode.get("t-inherit-mode") or "").strip(),
                    module_name,
                    file_rel,
                    tnode.sourceline or 0,
                    arch,
                )
            )

    return comp_rows, reg_rows, patch_rows, qweb_rows, bundle_rows


# ---------------------------------------------------------------------------
# Upgrade-Util & RelaxNG Indexing
# ---------------------------------------------------------------------------


def _parse_upgrade_util(upgrade_util_dir: Path | None) -> list[tuple]:
    if not upgrade_util_dir or not upgrade_util_dir.is_dir():
        return []
    util_dir = upgrade_util_dir / "util"
    if not util_dir.is_dir():
        util_dir = upgrade_util_dir
    rows: list[tuple] = []
    for py_file in sorted(util_dir.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        try:
            src = py_file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src)
        except Exception:
            continue
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                sig = _format_signature(node)
                doc = (ast.get_docstring(node) or "").strip()[:500]
                rows.append((node.name, py_file.stem, sig, doc, str(py_file), node.lineno))
    return rows


def _collect_rng_schemas(version_root: Path) -> list[tuple[str, str]]:
    rng_dir = version_root / "odoo" / "odoo" / "addons" / "base" / "rng"
    if not rng_dir.is_dir():
        rng_dir = version_root / "odoo" / "addons" / "base" / "rng"
    if not rng_dir.is_dir():
        return []
    rows: list[tuple[str, str]] = []
    for rf in sorted(rng_dir.glob("*.rng")):
        try:
            rows.append((rf.name, rf.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return rows


# ---------------------------------------------------------------------------
# Main Builder
# ---------------------------------------------------------------------------


def build_v4_snapshot(
    version_root: Path,
    version: str,
    out_path: Path,
    *,
    upgrade_util_dir: Path | None = None,
    community_only: bool = False,
) -> dict[str, int]:
    """Build a complete indexed SQLite v4 snapshot from an Odoo version checkout."""
    t0 = time.monotonic()
    version_root = version_root.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".sqlite.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    # Discover all addons with edition metadata
    edition_dirs = [
        ("core", version_root / "odoo" / "odoo" / "addons"),
        ("community", version_root / "odoo" / "addons"),
    ]
    if not community_only:
        edition_dirs.extend(
            [
                ("enterprise", version_root / "enterprise"),
                ("industry", version_root / "industry"),
                ("theme", version_root / "design-themes"),
            ]
        )
    addon_entries: dict[str, tuple[str, Path, dict[str, Any]]] = {}
    for edition, root_dir in edition_dirs:
        if not root_dir.is_dir():
            continue
        for cand in sorted(root_dir.iterdir()):
            if not cand.is_dir() or cand.name.startswith("."):
                continue
            if cand.name in addon_entries:
                continue
            mf = _parse_manifest_full(cand)
            if mf is not None:
                addon_entries[cand.name] = (edition, cand, mf)

    load_ranks = _load_order({m: info[2] for m, info in addon_entries.items()}, version)
    logger.info("Building v4 snapshot for Odoo %s: %d addons discovered", version, len(addon_entries))

    # Aggregated model registry
    models_agg: dict[str, dict[str, Any]] = {}
    model_parents: list[tuple[str, str, str]] = []
    all_fields: list[tuple] = []
    all_methods: list[tuple] = []
    all_constraints: list[tuple] = []
    views = ViewCollector()
    all_acls: list[tuple] = []
    all_rules: list[tuple] = []
    all_groups: list[tuple] = []
    all_privs: list[tuple] = []
    all_artifacts: list[tuple] = []
    all_routes: list[tuple] = []
    all_comps: list[tuple] = []
    all_regs: list[tuple] = []
    all_patches: list[tuple] = []
    all_qweb: list[tuple] = []
    all_bundles: list[tuple] = []
    module_rows: list[tuple] = []

    for mod_name in sorted(addon_entries, key=lambda m: load_ranks[m]):
        edition, addon_dir, mf = addon_entries[mod_name]
        rank = load_ranks[mod_name]
        rel_root = str(addon_dir.relative_to(version_root))

        module_rows.append(
            (
                mod_name,
                mf["name"],
                mf["version"],
                mf["category"],
                mf["summary"],
                edition,
                rel_root,
                rank,
                _cj(mf["depends"]),
                _cj(mf["data"]),
                _cj(mf["assets"]),
                mf["auto_install"],
                _cj(mf["installs_with"]),
            )
        )

        # Python models/fields/methods/constraints
        m_meta, f_rows, meth_rows, c_rows = _parse_addon_models(addon_dir, rel_root, mod_name, rank)
        for mname, md in m_meta.items():
            agg = models_agg.setdefault(
                mname,
                {
                    "description": "",
                    "model_type": "Model",
                    "inherit": [],
                    "inherits": {},
                    "source_modules": [],
                },
            )
            if md["description"] and not agg["description"]:
                agg["description"] = md["description"]
            if md["model_type"] != "Model":
                agg["model_type"] = md["model_type"]
            for inh in md["inherit"]:
                if inh not in agg["inherit"]:
                    agg["inherit"].append(inh)
            agg["inherits"].update(md["inherits"])
            parents = [parent for parent in [*md["inherit"], *md["inherits"]] if parent != mname]
            model_parents += [(mname, parent, mod_name) for parent in parents]
            if mod_name not in agg["source_modules"]:
                agg["source_modules"].append(mod_name)

        all_fields.extend(f_rows)
        all_methods.extend(meth_rows)
        all_constraints.extend(c_rows)

        # Routes
        all_routes.extend(_parse_addon_routes(addon_dir, rel_root, mod_name))

        # Views, security, artifacts
        a_r, r_r, g_r, p_r, art_r = _parse_addon_xml_and_security(addon_dir, rel_root, mod_name, rank, mf, views)
        all_acls.extend(a_r)
        all_rules.extend(r_r)
        all_groups.extend(g_r)
        all_privs.extend(p_r)
        all_artifacts.extend(art_r)

        # Frontend OWL/JS/QWeb/Assets
        co_r, rg_r, pa_r, qw_r, bu_r = _parse_addon_frontend(addon_dir, rel_root, mod_name, mf["assets"])
        all_comps.extend(co_r)
        all_regs.extend(rg_r)
        all_patches.extend(pa_r)
        all_qweb.extend(qw_r)
        all_bundles.extend(bu_r)

    all_acls = _with_model_names(all_acls, models_agg)
    all_rules = _with_model_names(all_rules, models_agg)
    all_artifacts = _with_model_names(all_artifacts, models_agg)
    rng_rows = _collect_rng_schemas(version_root)
    uu_rows = _parse_upgrade_util(upgrade_util_dir)

    # Write SQLite DB in a single fast transaction
    conn = sqlite3.connect(str(tmp_path))
    try:
        conn.executescript(V4_DDL)
        cur = conn.cursor()
        cur.executemany(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            [
                ("schema_version", str(V4_SCHEMA_VERSION)),
                ("data_revision", str(V4_DATA_REVISION)),
                ("odoo_version", version),
                ("edition", "community" if community_only else "full"),
                ("source_root", "community" if community_only else str(version_root)),
                ("built_at", dt.datetime.now(dt.timezone.utc).isoformat()),
            ],
        )
        cur.executemany(
            "INSERT OR REPLACE INTO modules VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            module_rows,
        )
        cur.executemany(
            "INSERT OR REPLACE INTO models VALUES (?,?,?,?,?,?)",
            [
                (m, d["description"], d["model_type"], _cj(d["inherit"]), _cj(d["inherits"]), _cj(d["source_modules"]))
                for m, d in models_agg.items()
            ],
        )
        cur.executemany("INSERT OR IGNORE INTO model_parents VALUES (?,?,?)", model_parents)
        cur.executemany(
            "INSERT OR REPLACE INTO model_fields VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", all_fields
        )
        cur.executemany("INSERT OR REPLACE INTO model_methods VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", all_methods)
        cur.executemany(
            "INSERT INTO model_constraints(model_name,name,kind,definition,message,source_module,file_path,line_no) VALUES (?,?,?,?,?,?,?,?)",
            all_constraints,
        )
        view_rows = views.rows()
        cur.executemany(
            f"INSERT INTO views({', '.join(VIEW_COLUMNS)}) VALUES ({', '.join('?' * len(VIEW_COLUMNS))})", view_rows
        )
        cur.executemany("INSERT OR REPLACE INTO security_access VALUES (?,?,?,?,?,?,?,?,?)", all_acls)
        cur.executemany("INSERT OR REPLACE INTO security_rules VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", all_rules)
        cur.executemany("INSERT OR REPLACE INTO security_groups VALUES (?,?,?,?,?,?,?)", all_groups)
        cur.executemany("INSERT OR REPLACE INTO security_privileges VALUES (?,?,?,?)", all_privs)
        cur.executemany("INSERT OR REPLACE INTO artifacts VALUES (?,?,?,?,?,?,?)", all_artifacts)
        cur.executemany(
            "INSERT INTO routes(route_pattern,controller_class,method_name,route_type,auth,methods_json,csrf,website,signature,source_module,file_path,line_no) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            all_routes,
        )
        cur.executemany(
            "INSERT INTO js_components(name,extends,template,props_json,services_json,hooks_json,imports_json,source_module,file_path,line_no) VALUES (?,?,?,?,?,?,?,?,?,?)",
            all_comps,
        )
        cur.executemany(
            "INSERT INTO js_registries(category,reg_key,target_expr,source_module,file_path,line_no) VALUES (?,?,?,?,?,?)",
            all_regs,
        )
        cur.executemany(
            "INSERT INTO js_patches(target,source_module,file_path,line_no) VALUES (?,?,?,?)",
            all_patches,
        )
        cur.executemany(
            "INSERT INTO qweb_templates(t_name,t_inherit,t_inherit_mode,source_module,file_path,line_no,arch) VALUES (?,?,?,?,?,?,?)",
            all_qweb,
        )
        cur.executemany(
            "INSERT INTO asset_bundles(bundle_name,source_module,op,pattern) VALUES (?,?,?,?)",
            all_bundles,
        )
        cur.executemany("INSERT OR REPLACE INTO rng_schemas VALUES (?,?)", rng_rows)
        cur.executemany(
            "INSERT INTO upgrade_util(name,submodule,signature,docstring,file_path,line_no) VALUES (?,?,?,?,?,?)",
            uu_rows,
        )

        # Mark winning (highest load_rank) field & method per (model, name)
        cur.execute(
            """
            UPDATE model_fields SET is_winner = 1
            WHERE rowid IN (
                SELECT rowid FROM (
                    SELECT rowid, ROW_NUMBER() OVER (PARTITION BY model_name, field_name ORDER BY load_rank DESC) AS rn
                    FROM model_fields
                ) WHERE rn = 1
            )
            """
        )
        cur.execute(
            """
            UPDATE model_methods SET is_winner = 1
            WHERE rowid IN (
                SELECT rowid FROM (
                    SELECT rowid, ROW_NUMBER() OVER (PARTITION BY model_name, method_name ORDER BY load_rank DESC) AS rn
                    FROM model_methods
                ) WHERE rn = 1
            )
            """
        )

        # Populate unified FTS5 search index
        fts_rows: list[tuple[str, str, str, str, str, str]] = []
        for m, d in models_agg.items():
            fts_rows.append(("model", m, d["model_type"], ",".join(d["source_modules"][:5]), d["description"], ""))
        for r in cur.execute(
            "SELECT model_name, field_name, field_type, comodel_name, string, source_module, file_path FROM model_fields WHERE is_winner = 1"
        ):
            summary = f"{r[2]}({r[3]}) {r[4]}".strip()
            fts_rows.append(("field", r[1], r[0], r[5], summary, r[6]))
        for r in cur.execute(
            "SELECT model_name, method_name, signature, source_module, file_path FROM model_methods WHERE is_winner = 1"
        ):
            fts_rows.append(("method", r[1], r[0], r[3], r[2], r[4]))
        for r in cur.execute("SELECT xml_id, model, view_type, source_module, file_path FROM views"):
            fts_rows.append(("view", r[0], r[1], r[3], r[2], r[4]))
        for r in cur.execute("SELECT name, extends, template, source_module, file_path FROM js_components"):
            fts_rows.append(("owl_component", r[0], r[1], r[3], r[2], r[4]))
        for r in cur.execute("SELECT category, reg_key, target_expr, source_module, file_path FROM js_registries"):
            fts_rows.append(("js_registry", r[1], r[0], r[3], r[2], r[4]))
        for r in cur.execute("SELECT xml_id, name, privilege_xml_id, source_module, file_path FROM security_groups"):
            fts_rows.append(("security_group", r[0], r[2], r[3], r[1], r[4]))
        for r in cur.execute(
            "SELECT route_pattern, controller_class, method_name, route_type, auth, source_module, file_path FROM routes"
        ):
            fts_rows.append(("route", r[0], f"{r[1]}.{r[2]}", r[5], f"type={r[3]} auth={r[4]}", r[6]))
        for r in cur.execute("SELECT xml_id, kind, model_name, name, source_module, file_path FROM artifacts"):
            fts_rows.append((r[1], r[0], r[2], r[4], r[3], r[5]))
        for r in cur.execute("SELECT name, submodule, signature, docstring, file_path FROM upgrade_util"):
            fts_rows.append(("upgrade_util", r[0], r[1], "upgrade-util", f"{r[2]} {r[3][:120]}", r[4]))

        cur.executemany(
            "INSERT INTO fts_index(kind, symbol, owner, source_module, summary, file_path) VALUES (?,?,?,?,?,?)",
            fts_rows,
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode = DELETE")
    finally:
        conn.close()

    tmp_path.replace(out_path)
    elapsed = time.monotonic() - t0
    stats = {
        "modules": len(module_rows),
        "models": len(models_agg),
        "fields": len(all_fields),
        "methods": len(all_methods),
        "constraints": len(all_constraints),
        "views": len(view_rows),
        "js_components": len(all_comps),
        "js_registries": len(all_regs),
        "qweb_templates": len(all_qweb),
        "asset_bundles": len(all_bundles),
        "security_access": len(all_acls),
        "security_rules": len(all_rules),
        "security_groups": len(all_groups),
        "security_privileges": len(all_privs),
        "routes": len(all_routes),
        "artifacts": len(all_artifacts),
        "rng_schemas": len(rng_rows),
        "upgrade_util": len(uu_rows),
        "elapsed_s": round(elapsed, 1),
    }
    logger.info("Built v4 snapshot %s -> %s in %.1fs: %s", version, out_path, elapsed, stats)
    return stats
