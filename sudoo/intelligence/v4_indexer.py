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
import datetime as dt
import json
import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from lxml import etree

from sudoo.intelligence.data_records import RecordCollector
from sudoo.intelligence.field_definitions import merge_field
from sudoo.intelligence.js_components import read_components
from sudoo.intelligence.model_index import ModelCollector
from sudoo.intelligence.module_parser import _ast_to_str, _parse_parameters
from sudoo.intelligence.python_files import Names, PythonFile, module_python_files, read_python_file
from sudoo.intelligence.route_index import RouteCollector
from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4_DDL, V4_SCHEMA_VERSION
from sudoo.intelligence.view_records import VIEW_COLUMNS, ViewCollector
from sudoo.utils.paths import ODOO_MANIFEST_NAMES

logger = logging.getLogger(__name__)


def _cj(obj: Any) -> str:
    return json.dumps(obj, default=str, separators=(",", ":"))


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
# Python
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


def _orm_base(version_root: Path) -> PythonFile | None:
    """The file with the methods that every model has, such as `create` and `search`. No module holds it."""
    for path in ("odoo/odoo/orm/models.py", "odoo/odoo/models.py"):
        if (version_root / path).is_file():
            file = read_python_file(version_root / path, "base", "odoo.models")
            if file is not None:
                file.tree.body = [n for n in file.tree.body if isinstance(n, ast.ClassDef) and n.name == "BaseModel"]
            return file
    return None


# ---------------------------------------------------------------------------
# XML Views, Templates, Security (ACL / ir.rule / res.groups / privilege) & Artifacts
# ---------------------------------------------------------------------------


def _read_data_files(
    addon_dir: Path,
    rel_addon_root: str,
    module_name: str,
    load_rank: int,
    manifest: dict[str, Any],
    views: ViewCollector,
    records: RecordCollector,
) -> None:
    """Add the module's views, access rights and other records, in the order in which Odoo loads the files."""
    for name in dict.fromkeys(manifest["data"]):
        path = addon_dir / name
        file_rel = f"{rel_addon_root}/{name}"
        if path.name in ("ir.model.access.csv", "ir.access.csv") and path.is_file():
            records.add_access_file(path, module_name, file_rel)
        elif path.suffix == ".xml":
            try:
                root = etree.parse(str(path)).getroot()
            except (etree.XMLSyntaxError, OSError):
                continue
            views.add_file(root, module_name, load_rank, file_rel)
            records.add_xml(root, module_name, file_rel)


# ---------------------------------------------------------------------------
# OWL / JS / Static QWeb / Asset Bundles Parser
# ---------------------------------------------------------------------------

_RE_JS_IMPORT = re.compile(
    r"import\s+(?:(?P<default>\w+)\s*,?\s*)?(?:\{(?P<named>[^}]+)\}\s*)?from\s+[\"'](?P<src>[^\"']+)[\"']"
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

        comp_rows += [
            (
                component.name,
                component.extends,
                component.template,
                _cj(component.props),
                _cj(component.services),
                _cj(component.hooks),
                _cj(imports),
                module_name,
                file_rel,
                component.line,
            )
            for component in read_components(content)
        ]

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


def _by_name(rows: list[dict[str, Any]], name: str) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """All definitions of each field or method of a model together, in the order in which they are loaded."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault((row["model_name"], row[name]), []).append(row)
    return grouped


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

    names = Names()
    models = ModelCollector(names, _format_signature)
    views = ViewCollector()
    records = RecordCollector(version)
    routes = RouteCollector(names, _format_signature)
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

        # Python models and controllers
        if mod_name == "base" and (orm_base := _orm_base(version_root)):
            models.add_file(orm_base, str(orm_base.path.relative_to(version_root)), rank)
        for file in module_python_files(addon_dir):
            file_rel = f"{rel_root}/{file.path.relative_to(addon_dir)}"
            names.add(file)
            models.add_file(file, file_rel, rank)
            routes.add_file(file, file_rel)

        # Views, security, artifacts
        _read_data_files(addon_dir, rel_root, mod_name, rank, mf, views, records)

        # Frontend OWL/JS/QWeb/Assets
        co_r, rg_r, pa_r, qw_r, bu_r = _parse_addon_frontend(addon_dir, rel_root, mod_name, mf["assets"])
        all_comps.extend(co_r)
        all_regs.extend(rg_r)
        all_patches.extend(pa_r)
        all_qweb.extend(qw_r)
        all_bundles.extend(bu_r)

    record_rows = records.rows(models.models)
    route_rows = routes.rows()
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
                for m, d in models.models.items()
            ],
        )
        for table, rows in (
            ("model_classes", models.classes),
            ("model_fields", models.fields),
            ("model_methods", models.methods),
            ("model_constraints", models.constraints),
            ("routes", route_rows),
            *record_rows.items(),
        ):
            if rows:
                columns = ", ".join(rows[0])
                values = ", ".join(f":{column}" for column in rows[0])
                cur.executemany(f"INSERT OR REPLACE INTO {table}({columns}) VALUES ({values})", rows)
        view_rows = views.rows()
        cur.executemany(
            f"INSERT INTO views({', '.join(VIEW_COLUMNS)}) VALUES ({', '.join('?' * len(VIEW_COLUMNS))})", view_rows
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

        # Populate unified FTS5 search index
        fts_rows: list[tuple[str, str, str, str, str, str]] = []
        for m, d in models.models.items():
            fts_rows.append(("model", m, d["model_type"], ",".join(d["source_modules"][:5]), d["description"], ""))
        # A field or method is listed once, under the module that has it first.
        for (model, name), rows in _by_name(models.fields, "field_name").items():
            field = merge_field(rows)
            summary = f"{field['field_type']}({field['comodel_name']}) {field['string']}".strip()
            fts_rows.append(("field", name, model, field["source_module"], summary, field["file_path"]))
        for (model, name), rows in _by_name(models.methods, "method_name").items():
            first, last = rows[0], rows[-1]
            fts_rows.append(("method", name, model, first["source_module"], last["signature"], first["file_path"]))
        for r in cur.execute("SELECT xml_id, model, view_type, source_module, file_path FROM views"):
            fts_rows.append(("view", r[0], r[1], r[3], r[2], r[4]))
        for r in cur.execute("SELECT name, extends, template, source_module, file_path FROM js_components"):
            fts_rows.append(("owl_component", r[0], r[1], r[3], r[2], r[4]))
        for r in cur.execute("SELECT category, reg_key, target_expr, source_module, file_path FROM js_registries"):
            fts_rows.append(("js_registry", r[1], r[0], r[3], r[2], r[4]))
        for r in cur.execute("SELECT xml_id, name, privilege_xml_id, source_module, file_path FROM security_groups"):
            fts_rows.append(("security_group", r[0], r[2], r[3], r[1], r[4]))
        for r in route_rows:
            summary = f"type={r['route_type'] or 'inherited'} auth={r['auth'] or 'inherited'}"
            symbol, owner = r["route_pattern"] or r["method_name"], f"{r['controller_class']}.{r['method_name']}"
            fts_rows.append(("route", symbol, owner, r["source_module"], summary, r["file_path"]))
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
        "models": len(models.models),
        "fields": len(models.fields),
        "methods": len(models.methods),
        "constraints": len(models.constraints),
        "views": len(view_rows),
        "js_components": len(all_comps),
        "js_registries": len(all_regs),
        "qweb_templates": len(all_qweb),
        "asset_bundles": len(all_bundles),
        **{table: len(rows) for table, rows in record_rows.items()},
        "routes": len(route_rows),
        "rng_schemas": len(rng_rows),
        "upgrade_util": len(uu_rows),
        "elapsed_s": round(elapsed, 1),
    }
    logger.info("Built v4 snapshot %s -> %s in %.1fs: %s", version, out_path, elapsed, stats)
    return stats
