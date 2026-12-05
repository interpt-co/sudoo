"""Direct-query SQLite v4 store with FTS5, module-aware provenance, RelaxNG & full-stack Odoo indexes.

Zero full-RAM deserialization: opens per-version `.sqlite` files read-only and serves
every MCP query in milliseconds using indexed SQL + FTS5 + recursive view resolution.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from lxml import etree

logger = logging.getLogger(__name__)

V4_SCHEMA_VERSION = 4

V4_DDL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA temp_store = MEMORY;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS modules (
    name TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    version TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    edition TEXT NOT NULL DEFAULT 'community',
    rel_path TEXT NOT NULL DEFAULT '',
    load_rank INTEGER NOT NULL DEFAULT 0,
    depends_json TEXT NOT NULL DEFAULT '[]',
    data_json TEXT NOT NULL DEFAULT '[]',
    assets_json TEXT NOT NULL DEFAULT '{}',
    auto_install INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS models (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    model_type TEXT NOT NULL DEFAULT 'Model',
    inherit_chain_json TEXT NOT NULL DEFAULT '[]',
    inherits_map_json TEXT NOT NULL DEFAULT '{}',
    source_modules_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS model_fields (
    model_name TEXT NOT NULL,
    field_name TEXT NOT NULL,
    source_module TEXT NOT NULL,
    load_rank INTEGER NOT NULL DEFAULT 0,
    is_winner INTEGER NOT NULL DEFAULT 1,
    field_type TEXT NOT NULL DEFAULT '',
    comodel_name TEXT NOT NULL DEFAULT '',
    inverse_name TEXT NOT NULL DEFAULT '',
    related TEXT NOT NULL DEFAULT '',
    compute TEXT NOT NULL DEFAULT '',
    store INTEGER,
    required INTEGER NOT NULL DEFAULT 0,
    readonly INTEGER NOT NULL DEFAULT 0,
    string TEXT NOT NULL DEFAULT '',
    selection_json TEXT NOT NULL DEFAULT '[]',
    domain TEXT NOT NULL DEFAULT '',
    attrs_json TEXT NOT NULL DEFAULT '{}',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (model_name, field_name, source_module)
);
CREATE INDEX IF NOT EXISTS idx_mf_model ON model_fields(model_name, is_winner);
CREATE INDEX IF NOT EXISTS idx_mf_field ON model_fields(field_name);
CREATE INDEX IF NOT EXISTS idx_mf_comodel ON model_fields(comodel_name);

CREATE TABLE IF NOT EXISTS model_methods (
    model_name TEXT NOT NULL,
    method_name TEXT NOT NULL,
    source_module TEXT NOT NULL,
    load_rank INTEGER NOT NULL DEFAULT 0,
    is_winner INTEGER NOT NULL DEFAULT 1,
    signature TEXT NOT NULL DEFAULT '',
    decorators_json TEXT NOT NULL DEFAULT '[]',
    calls_super INTEGER NOT NULL DEFAULT 0,
    self_refs_json TEXT NOT NULL DEFAULT '[]',
    method_calls_json TEXT NOT NULL DEFAULT '[]',
    body_hash TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (model_name, method_name, source_module)
);
CREATE INDEX IF NOT EXISTS idx_mm_model ON model_methods(model_name, is_winner);
CREATE INDEX IF NOT EXISTS idx_mm_name ON model_methods(method_name);

CREATE TABLE IF NOT EXISTS model_constraints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_name TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    definition TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_mc_model ON model_constraints(model_name);

CREATE TABLE IF NOT EXISTS views (
    xml_id TEXT PRIMARY KEY,
    bare_id TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    view_type TEXT NOT NULL DEFAULT '',
    inherit_id TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 16,
    source_module TEXT NOT NULL DEFAULT '',
    load_rank INTEGER NOT NULL DEFAULT 0,
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0,
    arch TEXT NOT NULL DEFAULT '',
    field_refs_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_views_model ON views(model, view_type);
CREATE INDEX IF NOT EXISTS idx_views_inherit ON views(inherit_id);
CREATE INDEX IF NOT EXISTS idx_views_bare ON views(bare_id);

CREATE TABLE IF NOT EXISTS js_components (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    extends TEXT NOT NULL DEFAULT '',
    template TEXT NOT NULL DEFAULT '',
    props_json TEXT NOT NULL DEFAULT '[]',
    services_json TEXT NOT NULL DEFAULT '[]',
    hooks_json TEXT NOT NULL DEFAULT '[]',
    imports_json TEXT NOT NULL DEFAULT '[]',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jsc_name ON js_components(name);
CREATE INDEX IF NOT EXISTS idx_jsc_mod ON js_components(source_module);

CREATE TABLE IF NOT EXISTS js_registries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    reg_key TEXT NOT NULL,
    target_expr TEXT NOT NULL DEFAULT '',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jsr_cat ON js_registries(category, reg_key);
CREATE INDEX IF NOT EXISTS idx_jsr_key ON js_registries(reg_key);

CREATE TABLE IF NOT EXISTS js_patches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jsp_target ON js_patches(target);

CREATE TABLE IF NOT EXISTS qweb_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    t_name TEXT NOT NULL,
    t_inherit TEXT NOT NULL DEFAULT '',
    t_inherit_mode TEXT NOT NULL DEFAULT '',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0,
    arch TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_qweb_name ON qweb_templates(t_name);
CREATE INDEX IF NOT EXISTS idx_qweb_inherit ON qweb_templates(t_inherit);

CREATE TABLE IF NOT EXISTS asset_bundles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bundle_name TEXT NOT NULL,
    source_module TEXT NOT NULL,
    op TEXT NOT NULL DEFAULT 'append',
    pattern TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ab_bundle ON asset_bundles(bundle_name);
CREATE INDEX IF NOT EXISTS idx_ab_mod ON asset_bundles(source_module);

CREATE TABLE IF NOT EXISTS security_access (
    xml_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL,
    group_xml_id TEXT NOT NULL DEFAULT '',
    perm_read INTEGER NOT NULL DEFAULT 0,
    perm_write INTEGER NOT NULL DEFAULT 0,
    perm_create INTEGER NOT NULL DEFAULT 0,
    perm_unlink INTEGER NOT NULL DEFAULT 0,
    source_module TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sa_model ON security_access(model_name);
CREATE INDEX IF NOT EXISTS idx_sa_group ON security_access(group_xml_id);

CREATE TABLE IF NOT EXISTS security_rules (
    xml_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    domain_force TEXT NOT NULL DEFAULT '',
    groups_json TEXT NOT NULL DEFAULT '[]',
    is_global INTEGER NOT NULL DEFAULT 1,
    perm_read INTEGER NOT NULL DEFAULT 1,
    perm_write INTEGER NOT NULL DEFAULT 1,
    perm_create INTEGER NOT NULL DEFAULT 1,
    perm_unlink INTEGER NOT NULL DEFAULT 1,
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sr_model ON security_rules(model_name);

CREATE TABLE IF NOT EXISTS security_groups (
    xml_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    category_xml_id TEXT NOT NULL DEFAULT '',
    privilege_xml_id TEXT NOT NULL DEFAULT '',
    implied_ids_json TEXT NOT NULL DEFAULT '[]',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sg_priv ON security_groups(privilege_xml_id);

CREATE TABLE IF NOT EXISTS security_privileges (
    xml_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    category_xml_id TEXT NOT NULL DEFAULT '',
    source_module TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_pattern TEXT NOT NULL,
    controller_class TEXT NOT NULL,
    method_name TEXT NOT NULL,
    route_type TEXT NOT NULL DEFAULT 'http',
    auth TEXT NOT NULL DEFAULT 'user',
    methods_json TEXT NOT NULL DEFAULT '[]',
    csrf INTEGER NOT NULL DEFAULT 1,
    website INTEGER NOT NULL DEFAULT 0,
    signature TEXT NOT NULL DEFAULT '',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_routes_pattern ON routes(route_pattern);
CREATE INDEX IF NOT EXISTS idx_routes_mod ON routes(source_module);

CREATE TABLE IF NOT EXISTS artifacts (
    xml_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    model_name TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    fields_json TEXT NOT NULL DEFAULT '{}',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_art_kind_model ON artifacts(kind, model_name);
CREATE INDEX IF NOT EXISTS idx_art_mod ON artifacts(source_module);

CREATE TABLE IF NOT EXISTS rng_schemas (
    filename TEXT PRIMARY KEY,
    content TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS upgrade_util (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    submodule TEXT NOT NULL DEFAULT '',
    signature TEXT NOT NULL DEFAULT '',
    docstring TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_uu_name ON upgrade_util(name);

CREATE VIRTUAL TABLE IF NOT EXISTS fts_index USING fts5(
    kind,
    symbol,
    owner,
    source_module,
    summary,
    file_path,
    tokenize = "unicode61 tokenchars '_.'"
);
"""


def _sanitize_fts_query(raw: str) -> str:
    """Turn arbitrary user/agent search text into a safe FTS5 MATCH expression."""
    tokens = re.findall(r"[A-Za-z0-9_.]+", raw or "")
    if not tokens:
        return ""
    parts = [f'"{tok}"*' for tok in tokens[:8]]
    return " AND ".join(parts)


class V4SnapshotDB:
    """Fast, read-only, direct-query handle for one Odoo version's SQLite v4 snapshot."""

    def __init__(self, path: Path) -> None:
        self.path = path
        # immutable=1 guarantees read-only access on readOnlyRootFilesystem containers without -shm/-wal files.
        self._conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        meta = dict(self._conn.execute("SELECT key, value FROM meta").fetchall())
        sv = int(meta.get("schema_version", "0"))
        if sv != V4_SCHEMA_VERSION:
            self._conn.close()
            raise ValueError(f"Expected SQLite v4 schema (got v{sv}) at {path}")
        self.version: str = meta.get("odoo_version", path.stem)
        self.source_root: str = meta.get("source_root", "")
        self.built_at: str = meta.get("built_at", "")
        self._depends_cache: dict[str, list[str]] | None = None
        self._rng_cache: dict[str, etree.RelaxNG] = {}

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------
    # Module dependency closure
    # ------------------------------------------------------------------

    def expand_installed_modules(self, roots: list[str] | None) -> frozenset[str] | None:
        if not roots:
            return None
        if self._depends_cache is None:
            self._depends_cache = {
                r["name"]: json.loads(r["depends_json"])
                for r in self._conn.execute("SELECT name, depends_json FROM modules")
            }
        closed: set[str] = set()
        stack = list(roots)
        while stack:
            m = stack.pop()
            if m in closed:
                continue
            closed.add(m)
            for dep in self._depends_cache.get(m, []):
                if dep not in closed:
                    stack.append(dep)
        return frozenset(closed)

    # ------------------------------------------------------------------
    # Unified FTS5 + exact search
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        kind: str = "all",
        module: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        fts_q = _sanitize_fts_query(query)
        if not fts_q:
            return []

        where = ["fts_index MATCH ?"]
        params: list[Any] = [fts_q]
        if kind and kind != "all":
            where.append("kind = ?")
            params.append(kind)
        if module:
            where.append("source_module = ?")
            params.append(module)

        sql = (
            "SELECT kind, symbol, owner, source_module, summary, file_path, bm25(fts_index) AS rank "
            f"FROM fts_index WHERE {' AND '.join(where)} ORDER BY rank LIMIT ?"
        )
        params.append(limit)
        try:
            rows = self._conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.OperationalError:
            # Fallback to LIKE if unusual token syntax
            like = f"%{query.strip()}%"
            rows = self._conn.execute(
                "SELECT kind, symbol, owner, source_module, summary, file_path "
                "FROM fts_index WHERE symbol LIKE ? OR owner LIKE ? LIMIT ?",
                (like, like, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Models, Fields, Methods, Constraints
    # ------------------------------------------------------------------

    def get_model(
        self,
        model_name: str,
        *,
        installed: frozenset[str] | None = None,
    ) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM models WHERE name = ?", (model_name,)).fetchone()
        if row is None:
            return None

        # Effective fields (winner per field_name after optional installed filter)
        field_rows = self._conn.execute(
            "SELECT * FROM model_fields WHERE model_name = ? ORDER BY field_name, load_rank ASC",
            (model_name,),
        ).fetchall()
        fields_eff: dict[str, dict[str, Any]] = {}
        for fr in field_rows:
            if installed is not None and fr["source_module"] not in installed:
                continue
            fields_eff[fr["field_name"]] = dict(fr)

        method_rows = self._conn.execute(
            "SELECT model_name, method_name, source_module, load_rank, signature, decorators_json, "
            "calls_super, file_path, line_no FROM model_methods WHERE model_name = ? "
            "ORDER BY method_name, load_rank ASC",
            (model_name,),
        ).fetchall()
        methods_eff: dict[str, dict[str, Any]] = {}
        method_stacks: dict[str, list[str]] = {}
        for mr in method_rows:
            if installed is not None and mr["source_module"] not in installed:
                continue
            mname = mr["method_name"]
            methods_eff[mname] = dict(mr)
            method_stacks.setdefault(mname, []).append(mr["source_module"])

        constraints = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM model_constraints WHERE model_name = ?", (model_name,)
            ).fetchall()
            if installed is None or r["source_module"] in installed
        ]

        return {
            "name": row["name"],
            "description": row["description"],
            "model_type": row["model_type"],
            "inherit_chain": json.loads(row["inherit_chain_json"]),
            "inherits_map": json.loads(row["inherits_map_json"]),
            "source_modules": [
                m for m in json.loads(row["source_modules_json"]) if installed is None or m in installed
            ],
            "fields": fields_eff,
            "methods": methods_eff,
            "method_stacks": method_stacks,
            "constraints": constraints,
        }

    def suggest_models(self, query: str, limit: int = 8) -> list[str]:
        q = f"%{query.strip()}%"
        rows = self._conn.execute(
            "SELECT name FROM models WHERE name LIKE ? ORDER BY length(name) LIMIT ?",
            (q, limit),
        ).fetchall()
        return [r["name"] for r in rows]

    def get_method_stack(
        self,
        model_name: str,
        method_name: str,
        *,
        installed: frozenset[str] | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM model_methods WHERE model_name = ? AND method_name = ? ORDER BY load_rank ASC",
            (model_name, method_name),
        ).fetchall()
        stack = [dict(r) for r in rows if installed is None or r["source_module"] in installed]

        # Also check mixin models in inherit_chain if not overridden or for base context
        m_row = self._conn.execute("SELECT inherit_chain_json FROM models WHERE name = ?", (model_name,)).fetchone()
        if m_row:
            for parent in json.loads(m_row["inherit_chain_json"]):
                if parent == model_name:
                    continue
                p_rows = self._conn.execute(
                    "SELECT * FROM model_methods WHERE model_name = ? AND method_name = ? ORDER BY load_rank ASC",
                    (parent, method_name),
                ).fetchall()
                for pr in p_rows:
                    if installed is not None and pr["source_module"] not in installed:
                        continue
                    d = dict(pr)
                    d["from_mixin"] = parent
                    stack.insert(0, d)
        return stack

    # ------------------------------------------------------------------
    # Views & Live XPath Validation
    # ------------------------------------------------------------------

    def find_views_for_model(
        self,
        model_name: str,
        view_type: str | None = None,
        *,
        installed: frozenset[str] | None = None,
    ) -> list[dict[str, Any]]:
        if view_type:
            rows = self._conn.execute(
                "SELECT xml_id, model, view_type, inherit_id, priority, source_module, file_path, line_no "
                "FROM views WHERE model = ? AND view_type = ? ORDER BY (inherit_id != ''), priority ASC, load_rank ASC",
                (model_name, view_type),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT xml_id, model, view_type, inherit_id, priority, source_module, file_path, line_no "
                "FROM views WHERE model = ? ORDER BY view_type, (inherit_id != ''), priority ASC, load_rank ASC",
                (model_name,),
            ).fetchall()
        return [dict(r) for r in rows if installed is None or r["source_module"] in installed]

    def get_view_row(self, xml_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM views WHERE xml_id = ?", (xml_id,)).fetchone()
        if row is not None:
            return dict(row)
        # Fallback bare xml_id match
        row = self._conn.execute("SELECT * FROM views WHERE bare_id = ? LIMIT 1", (xml_id,)).fetchone()
        return dict(row) if row is not None else None

    def resolve_view(
        self,
        target: str,
        *,
        view_type: str | None = None,
        installed: frozenset[str] | None = None,
    ) -> dict[str, Any] | None:
        """Resolve either an xml_id or a (model, view_type) to its full inherited arch."""
        base = self.get_view_row(target)
        if base is None:
            # Treat target as a model name and pick primary root view
            candidates = self.find_views_for_model(target, view_type or "form", installed=installed)
            roots = [c for c in candidates if not c["inherit_id"]]
            pick = roots[0] if roots else (candidates[0] if candidates else None)
            if pick is None:
                return None
            base = self.get_view_row(pick["xml_id"])
            if base is None:
                return None

        # Walk up to true base view if caller passed an inherited view
        while base and base["inherit_id"]:
            parent = self.get_view_row(base["inherit_id"])
            if parent is None or parent["xml_id"] == base["xml_id"]:
                break
            base = parent

        if installed is not None and base["source_module"] not in installed:
            return None

        # Collect all descendants via BFS on inherit_id
        chain: list[dict[str, Any]] = [base]
        seen = {base["xml_id"]}
        frontier = [base["xml_id"], base["bare_id"]]
        while frontier:
            cur_id = frontier.pop(0)
            if not cur_id:
                continue
            children = self._conn.execute(
                "SELECT * FROM views WHERE inherit_id = ? ORDER BY priority ASC, load_rank ASC",
                (cur_id,),
            ).fetchall()
            for ch in children:
                cid = ch["xml_id"]
                if cid in seen:
                    continue
                if installed is not None and ch["source_module"] not in installed:
                    continue
                seen.add(cid)
                d = dict(ch)
                chain.append(d)
                frontier.append(cid)
                if d["bare_id"]:
                    frontier.append(d["bare_id"])

        resolved_arch = _apply_view_chain(base["arch"], chain[1:])
        return {
            "xml_id": base["xml_id"],
            "model": base["model"],
            "view_type": base["view_type"],
            "source_module": base["source_module"],
            "file_path": base["file_path"],
            "line_no": base["line_no"],
            "chain": [
                {
                    "xml_id": v["xml_id"],
                    "source_module": v["source_module"],
                    "priority": v["priority"],
                    "file_path": v["file_path"],
                }
                for v in chain
            ],
            "arch": resolved_arch,
        }

    def test_xpath(self, resolved_arch: str, xpath_expr: str) -> dict[str, Any]:
        """Evaluate a proposed XPath expression directly against a resolved view arch."""
        try:
            root = etree.fromstring(resolved_arch.encode("utf-8"))
        except etree.XMLSyntaxError as exc:
            return {"valid": False, "error": f"Resolved arch XML error: {exc}", "matches": []}
        try:
            matches = root.xpath(xpath_expr)
        except etree.XPathEvalError as exc:
            return {"valid": False, "error": f"Invalid XPath syntax: {exc}", "matches": []}

        previews: list[str] = []
        for m in matches[:5]:
            if isinstance(m, etree._Element):
                attrs = " ".join(f'{k}="{v}"' for k, v in list(m.attrib.items())[:5])
                previews.append(f"<{m.tag}{' ' + attrs if attrs else ''}>")
            else:
                previews.append(str(m)[:120])
        return {
            "valid": len(matches) > 0,
            "match_count": len(matches),
            "matches": previews,
            "error": "" if matches else "XPath matched 0 elements in resolved arch.",
        }

    # ------------------------------------------------------------------
    # RelaxNG Validation using exact embedded Odoo *.rng schemas
    # ------------------------------------------------------------------

    def validate_view_rng(self, arch_elem: etree._Element, view_type: str) -> list[str]:
        """Validate a view root element against this Odoo version's official RelaxNG schema."""
        vtype_map = {
            "list": "list_view.rng",
            "tree": "list_view.rng",
            "search": "search_view.rng",
            "calendar": "calendar_view.rng",
            "pivot": "pivot_view.rng",
            "graph": "graph_view.rng",
            "activity": "activity_view.rng",
        }
        rng_name = vtype_map.get(view_type)
        if not rng_name:
            return []

        rng = self._get_rng(rng_name)
        if rng is None:
            return []

        if rng.validate(arch_elem):
            return []
        return [str(err) for err in rng.error_log][:8]

    def _get_rng(self, filename: str) -> etree.RelaxNG | None:
        if filename in self._rng_cache:
            return self._rng_cache[filename]
        row = self._conn.execute("SELECT content FROM rng_schemas WHERE filename = ?", (filename,)).fetchone()
        if row is None:
            return None
        all_rngs = {
            r["filename"]: r["content"]
            for r in self._conn.execute("SELECT filename, content FROM rng_schemas").fetchall()
        }

        class _DBResolver(etree.Resolver):
            def resolve(self, url, pubid, context):
                fname = Path(url).name
                if fname in all_rngs:
                    return self.resolve_string(all_rngs[fname], context)
                return None

        parser = etree.XMLParser()
        parser.resolvers.add(_DBResolver())
        try:
            doc = etree.fromstring(row["content"].encode("utf-8"), parser=parser)
            compiled = etree.RelaxNG(doc)
            self._rng_cache[filename] = compiled
            return compiled
        except Exception as exc:
            logger.debug("Could not compile RNG %s: %s", filename, exc)
            return None

    # ------------------------------------------------------------------
    # Frontend (OWL / JS / Registries / Patches / QWeb / Assets)
    # ------------------------------------------------------------------

    def query_frontend(
        self,
        query: str,
        *,
        kind: str = "all",
        module: str | None = None,
        limit: int = 20,
    ) -> dict[str, list[dict[str, Any]]]:
        like = f"%{query.strip()}%"
        out: dict[str, list[dict[str, Any]]] = {}
        mod_clause = " AND source_module = ?" if module else ""
        mod_params = [module] if module else []

        if kind in ("all", "components", "component"):
            rows = self._conn.execute(
                f"SELECT * FROM js_components WHERE (name LIKE ? OR template LIKE ? OR extends LIKE ?){mod_clause} LIMIT ?",
                [like, like, like, *mod_params, limit],
            ).fetchall()
            out["components"] = [dict(r) for r in rows]

        if kind in ("all", "registries", "registry", "services", "fields", "systray"):
            if kind in ("services", "fields", "systray"):
                rows = self._conn.execute(
                    f"SELECT * FROM js_registries WHERE category = ? AND (reg_key LIKE ? OR target_expr LIKE ?){mod_clause} LIMIT ?",
                    [kind, like, like, *mod_params, limit],
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT * FROM js_registries WHERE (category LIKE ? OR reg_key LIKE ? OR target_expr LIKE ?){mod_clause} LIMIT ?",
                    [like, like, like, *mod_params, limit],
                ).fetchall()
            out["registries"] = [dict(r) for r in rows]

        if kind in ("all", "patches", "patch"):
            rows = self._conn.execute(
                f"SELECT * FROM js_patches WHERE target LIKE ?{mod_clause} LIMIT ?",
                [like, *mod_params, limit],
            ).fetchall()
            out["patches"] = [dict(r) for r in rows]

        if kind in ("all", "templates", "qweb"):
            rows = self._conn.execute(
                f"SELECT t_name, t_inherit, t_inherit_mode, source_module, file_path, line_no, substr(arch, 1, 600) AS arch "
                f"FROM qweb_templates WHERE (t_name LIKE ? OR t_inherit LIKE ?){mod_clause} LIMIT ?",
                [like, like, *mod_params, limit],
            ).fetchall()
            out["qweb_templates"] = [dict(r) for r in rows]

        if kind in ("all", "assets", "bundles"):
            rows = self._conn.execute(
                f"SELECT * FROM asset_bundles WHERE (bundle_name LIKE ? OR pattern LIKE ? OR source_module LIKE ?){mod_clause} LIMIT ?",
                [like, like, like, *mod_params, limit],
            ).fetchall()
            out["asset_bundles"] = [dict(r) for r in rows]

        return out

    # ------------------------------------------------------------------
    # Security (ACLs, ir.rule, res.groups, res.groups.privilege)
    # ------------------------------------------------------------------

    def query_security(
        self,
        target: str,
        *,
        installed: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        like = f"%{target.strip()}%"
        acls = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM security_access WHERE model_name = ? OR model_name LIKE ? OR group_xml_id LIKE ? OR source_module = ? LIMIT 40",
                (target, like, like, target),
            ).fetchall()
            if installed is None or r["source_module"] in installed
        ]
        rules = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM security_rules WHERE model_name = ? OR model_name LIKE ? OR xml_id LIKE ? OR source_module = ? LIMIT 30",
                (target, like, like, target),
            ).fetchall()
            if installed is None or r["source_module"] in installed
        ]
        groups = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM security_groups WHERE xml_id = ? OR xml_id LIKE ? OR name LIKE ? OR source_module = ? LIMIT 30",
                (target, like, like, target),
            ).fetchall()
            if installed is None or r["source_module"] in installed
        ]
        privileges = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM security_privileges WHERE xml_id LIKE ? OR name LIKE ? OR source_module = ? LIMIT 20",
                (like, like, target),
            ).fetchall()
            if installed is None or r["source_module"] in installed
        ]
        return {
            "acls": acls,
            "rules": rules,
            "groups": groups,
            "privileges": privileges,
        }

    # ------------------------------------------------------------------
    # Routes, Artifacts (actions, menus, crons, reports, mail), Modules, Upgrade-Util
    # ------------------------------------------------------------------

    def query_routes(self, query: str = "", module: str | None = None, limit: int = 25) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        if query:
            like = f"%{query.strip()}%"
            where.append("(route_pattern LIKE ? OR controller_class LIKE ? OR method_name LIKE ?)")
            params.extend([like, like, like])
        if module:
            where.append("source_module = ?")
            params.append(module)
        params.append(limit)
        rows = self._conn.execute(f"SELECT * FROM routes WHERE {' AND '.join(where)} LIMIT ?", params).fetchall()
        return [dict(r) for r in rows]

    def query_artifacts(
        self,
        *,
        kind: str = "all",
        model: str | None = None,
        module: str | None = None,
        query: str = "",
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        if kind and kind != "all":
            where.append("kind = ?")
            params.append(kind)
        if model:
            where.append("model_name = ?")
            params.append(model)
        if module:
            where.append("source_module = ?")
            params.append(module)
        if query:
            like = f"%{query.strip()}%"
            where.append("(xml_id LIKE ? OR name LIKE ? OR fields_json LIKE ?)")
            params.extend([like, like, like])
        params.append(limit)
        rows = self._conn.execute(f"SELECT * FROM artifacts WHERE {' AND '.join(where)} LIMIT ?", params).fetchall()
        return [dict(r) for r in rows]

    def get_module(self, module_name: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM modules WHERE name = ?", (module_name,)).fetchone()
        return dict(row) if row is not None else None

    def query_upgrade_util(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        if query:
            like = f"%{query.strip()}%"
            rows = self._conn.execute(
                "SELECT * FROM upgrade_util WHERE name LIKE ? OR submodule LIKE ? OR docstring LIKE ? LIMIT ?",
                (like, like, like, limit),
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM upgrade_util LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, int]:
        tables = (
            "modules",
            "models",
            "model_fields",
            "model_methods",
            "model_constraints",
            "views",
            "js_components",
            "js_registries",
            "js_patches",
            "qweb_templates",
            "asset_bundles",
            "security_access",
            "security_rules",
            "security_groups",
            "security_privileges",
            "routes",
            "artifacts",
            "rng_schemas",
            "upgrade_util",
        )
        return {t: int(self._conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in tables}


# ---------------------------------------------------------------------------
# Lightweight View Inheritance Applier (XPath + direct node positioning)
# ---------------------------------------------------------------------------


def _unwrap_arch(arch_str: str) -> etree._Element | None:
    if not arch_str or not arch_str.strip():
        return None
    try:
        elem = etree.fromstring(arch_str.encode("utf-8"))
    except etree.XMLSyntaxError:
        try:
            elem = etree.fromstring(f"<data>{arch_str}</data>".encode())
        except etree.XMLSyntaxError:
            return None
    # Unwrap <field name="arch" type="xml"> wrapper if present
    if elem.tag == "field" and elem.get("name") == "arch" and len(elem):
        return elem[0]
    return elem


def _apply_view_chain(base_arch: str, inherit_views: list[dict[str, Any]]) -> str:
    root = _unwrap_arch(base_arch)
    if root is None:
        return base_arch or ""
    root = copy.deepcopy(root)

    for iv in inherit_views:
        patch_root = _unwrap_arch(iv.get("arch") or "")
        if patch_root is None:
            continue
        ops = list(patch_root) if patch_root.tag == "data" else [patch_root]
        for op in ops:
            if not isinstance(op.tag, str):
                continue
            if op.tag == "xpath":
                expr = op.get("expr") or ""
                pos = op.get("position") or "inside"
                _apply_single_spec(root, expr, pos, op)
            elif op.get("position"):
                pos = op.get("position") or "inside"
                name = op.get("name")
                expr = f"//{op.tag}[@name='{name}']" if name else f"//{op.tag}"
                _apply_single_spec(root, expr, pos, op)

    return etree.tostring(root, encoding="unicode", pretty_print=True)


def _apply_single_spec(root: etree._Element, expr: str, pos: str, spec: etree._Element) -> None:
    if not expr:
        return
    try:
        matches = root.xpath(expr)
    except Exception:
        return
    if not matches or not isinstance(matches[0], etree._Element):
        return
    target = matches[0]
    parent = target.getparent()

    if pos == "attributes":
        for attr_el in spec.findall("attribute"):
            aname = attr_el.get("name")
            if not aname:
                continue
            val = (attr_el.text or "").strip()
            if attr_el.get("add") or attr_el.get("remove"):
                sep = attr_el.get("separator") or ","
                cur = [p.strip() for p in (target.get(aname) or "").split(sep) if p.strip()]
                if attr_el.get("remove"):
                    cur = [p for p in cur if p != attr_el.get("remove")]
                if attr_el.get("add") and attr_el.get("add") not in cur:
                    cur.append(attr_el.get("add") or "")
                target.set(aname, sep.join(cur))
            elif val:
                target.set(aname, val)
            elif aname in target.attrib:
                del target.attrib[aname]
        return

    children = [copy.deepcopy(c) for c in spec if isinstance(c.tag, str)]
    if pos == "inside":
        for c in children:
            target.append(c)
    elif pos == "after" and parent is not None:
        idx = list(parent).index(target) + 1
        for offset, c in enumerate(children):
            parent.insert(idx + offset, c)
    elif pos == "before" and parent is not None:
        idx = list(parent).index(target)
        for offset, c in enumerate(children):
            parent.insert(idx + offset, c)
    elif pos == "replace" and parent is not None:
        idx = list(parent).index(target)
        parent.remove(target)
        for offset, c in enumerate(children):
            parent.insert(idx + offset, c)
    elif pos == "move":
        pass
