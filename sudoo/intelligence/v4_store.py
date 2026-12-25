"""Direct-query SQLite v4 store with FTS5, module-aware provenance, RelaxNG & full-stack Odoo indexes.

Zero full-RAM deserialization: opens per-version `.sqlite` files read-only and serves
every MCP query in milliseconds using indexed SQL + FTS5 + recursive view resolution.
"""

from __future__ import annotations

import difflib
import json
import logging
import shlex
import sqlite3
from pathlib import Path
from typing import Any

from lxml import etree

from sudoo.intelligence.data_records import for_modules
from sudoo.intelligence.symbol_search import search_symbols
from sudoo.intelligence.view_inheritance import combine_views, find_nodes, format_arch

logger = logging.getLogger(__name__)

# The table layout. A released sudoo opens only files with its own number, so columns may be added under
# the same number, but a change that an older sudoo cannot read needs a new one.
V4_SCHEMA_VERSION = 4
# How complete the content is. Raise it when snapshots must be built and published again. Files of an
# older revision still work and are replaced as soon as the new ones are published.
# 2: views know their mode, whether they are active, their name and their creation order, and are not cut.
#    Access rights, rules and actions carry the real name of their model, and annotated fields are there.
#    Modules know which others make Odoo install them, and models which module makes them build on another one.
#    The view that Odoo creates for a web page is there.
#    Methods have their whole text, also beyond 8,000 characters. Fields know their inverse field and what is given as
#    code (compute, domain), and `attrs_json` of a selection has the values that a module adds.
V4_DATA_REVISION = 2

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
    auto_install INTEGER NOT NULL DEFAULT 0,
    installs_with_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS models (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    model_type TEXT NOT NULL DEFAULT 'Model',
    inherit_chain_json TEXT NOT NULL DEFAULT '[]',
    inherits_map_json TEXT NOT NULL DEFAULT '{}',
    source_modules_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS model_parents (
    model_name TEXT NOT NULL,
    parent_name TEXT NOT NULL,
    source_module TEXT NOT NULL,
    PRIMARY KEY (model_name, parent_name, source_module)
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
    field_refs_json TEXT NOT NULL DEFAULT '[]',
    name TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'primary',
    active INTEGER NOT NULL DEFAULT 1,
    seq INTEGER NOT NULL DEFAULT 0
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
    source_module TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1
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
    file_path TEXT NOT NULL DEFAULT '',
    changes_json TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_sr_model ON security_rules(model_name);

CREATE TABLE IF NOT EXISTS security_groups (
    xml_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    category_xml_id TEXT NOT NULL DEFAULT '',
    privilege_xml_id TEXT NOT NULL DEFAULT '',
    implied_ids_json TEXT NOT NULL DEFAULT '[]',
    source_module TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    changes_json TEXT NOT NULL DEFAULT '[]'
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
    line_no INTEGER NOT NULL DEFAULT 0,
    overrides TEXT NOT NULL DEFAULT ''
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
    file_path TEXT NOT NULL DEFAULT '',
    changes_json TEXT NOT NULL DEFAULT '[]'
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


# Gives a revision 1 file the tables and columns of revision 2. A <template> carries its mode and its
# state in its own opening tag. For other views the file does not say it, so they count as normal changes.
_REVISION_1_TABLES = """
CREATE TEMP VIEW modules AS SELECT *, '[]' AS installs_with_json FROM main.modules;
CREATE TEMP VIEW model_parents AS
SELECT name AS model_name, value AS parent_name, '' AS source_module FROM main.models, json_each(inherit_chain_json)
UNION ALL SELECT name, key, '' FROM main.models, json_each(inherits_map_json);
CREATE TEMP VIEW views AS
SELECT v.*, '' AS name, rowid AS seq,
    CASE WHEN inherit_id = '' OR (view_type = 'qweb' AND substr(arch, 1, instr(arch, '>')) LIKE '% primary="True"%')
        THEN 'primary' ELSE 'extension' END AS mode,
    NOT (view_type = 'qweb' AND substr(arch, 1, instr(arch, '>')) LIKE '% active="False"%') AS active
FROM main.views AS v
"""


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
        self.data_revision = int(meta.get("data_revision", "1"))
        if self.data_revision < 2:
            self._conn.execute("PRAGMA temp_store = MEMORY")  # the container has a read-only disk
            self._conn.executescript(_REVISION_1_TABLES)
        self.built_at: str = meta.get("built_at", "")
        # The snapshots that download by themselves hold Odoo Community only.
        self.is_community: bool = "community" in (meta.get("edition"), self.source_root)
        self._depends_cache: dict[str, list[str]] | None = None
        self._rng_cache: dict[str, etree.RelaxNG | None] = {}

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
    # What this snapshot covers
    # ------------------------------------------------------------------

    @property
    def label(self) -> str:
        return f"Odoo {self.version} Community" if self.is_community else f"Odoo {self.version}"

    @property
    def coverage_note(self) -> str:
        """What to add to a "not found" answer, or "" when the snapshot holds every edition."""
        if not self.is_community:
            return ""
        return (
            "This index covers Odoo Community only. If this belongs to Odoo Enterprise or to a custom module, it can "
            "exist and is only not visible here, so do not conclude that it was removed. With an Enterprise source "
            f"checkout, `sudoo snapshot build-v4 {self.version}` builds an index that includes it."
        )

    # ------------------------------------------------------------------
    # Which module brings what (used by the module check)
    # ------------------------------------------------------------------

    def module_depends(self) -> dict[str, list[str]]:
        rows = self._conn.execute("SELECT name, depends_json FROM modules")
        return {r["name"]: json.loads(r["depends_json"]) for r in rows}

    def installs_with(self, module_name: str) -> list[str]:
        """The modules that together make Odoo install this one by itself. Empty when it never does that."""
        row = self._conn.execute("SELECT installs_with_json FROM modules WHERE name = ?", (module_name,)).fetchone()
        return json.loads(row["installs_with_json"]) if row else []

    def model_modules(self, model_name: str) -> list[str]:
        """The Odoo modules that define or extend a model, the one that defines it first."""
        row = self._conn.execute("SELECT source_modules_json FROM models WHERE name = ?", (model_name,)).fetchone()
        return json.loads(row["source_modules_json"]) if row else []

    def model_parents(self, model_name: str) -> list[tuple[str, str]]:
        """The models a model takes fields from, through `_inherit` or `_inherits`, each with the module that says so.

        Data of an older revision does not know the module: it is "" there.
        """
        rows = self._conn.execute(
            "SELECT parent_name, source_module FROM model_parents WHERE model_name = ? AND parent_name != model_name",
            (model_name,),
        )
        return [(r["parent_name"], r["source_module"]) for r in rows]

    def model_field_rows(self, model_name: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT field_name, source_module, comodel_name, compute FROM model_fields WHERE model_name = ? "
            "ORDER BY load_rank",
            (model_name,),
        )
        return [dict(r) for r in rows]

    def get_view(self, xml_id: str) -> dict[str, Any] | None:
        """One view by its complete external id, without guessing."""
        row = self._conn.execute("SELECT * FROM views WHERE xml_id = ?", (xml_id,)).fetchone()
        return dict(row) if row else None

    def has_group(self, xml_id: str) -> bool:
        return self._conn.execute("SELECT 1 FROM security_groups WHERE xml_id = ?", (xml_id,)).fetchone() is not None

    # ------------------------------------------------------------------
    # Search by name and full text
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        kind: str = "all",
        module: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        return search_symbols(self._conn, query, kind=kind, module=module, limit=limit)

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

        # Every definition of a field in the order in which Odoo loads them. The last one wins.
        field_stacks = self._field_definitions(model_name, installed)
        for ancestor in self._ancestors(model_name) if field_stacks else ():
            for name, definitions in self._field_definitions(ancestor, installed).items():
                if name in field_stacks:  # a model that defines a field again goes on from what its parent says
                    field_stacks[name] = definitions + field_stacks[name]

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
            "fields": {name: stack[-1] for name, stack in field_stacks.items()},
            "field_stacks": field_stacks,
            "methods": methods_eff,
            "method_stacks": method_stacks,
            "constraints": constraints,
        }

    def suggest_models(self, query: str, limit: int = 8) -> list[str]:
        """Models with this text in their name, then models that are spelled almost like it."""
        wanted = query.strip().lower()
        names = [r["name"] for r in self._conn.execute("SELECT name FROM models ORDER BY length(name), name")]
        similar = difflib.get_close_matches(wanted, names, n=limit, cutoff=0.7)
        return list(dict.fromkeys([name for name in names if wanted in name] + similar))[:limit]

    def _field_definitions(self, model_name: str, installed: frozenset[str] | None) -> dict[str, list[dict[str, Any]]]:
        rows = self._conn.execute(
            "SELECT * FROM model_fields WHERE model_name = ? ORDER BY field_name, load_rank", (model_name,)
        )
        definitions: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if installed is None or row["source_module"] in installed:
                definitions.setdefault(row["field_name"], []).append(dict(row))
        return definitions

    def _ancestors(self, model_name: str, *, linked: bool = False) -> list[str]:
        """The models that a model builds on by `_inherit`, the nearest first. `linked` adds those of `_inherits`."""
        models = [model_name]
        for name in models:  # grows while it is read
            row = self._conn.execute(
                "SELECT inherit_chain_json, inherits_map_json FROM models WHERE name = ?", (name,)
            ).fetchone()
            parents = [*json.loads(row[0]), *(json.loads(row[1]) if linked else [])] if row else []
            models.extend(parent for parent in dict.fromkeys(parents) if parent not in models)
        return models[1:]

    def inherited_names(self, model_name: str) -> dict[str, dict[str, str]]:
        """The fields and methods that a model has from other models, each with the model that defines it."""
        sources = {
            # Of the records it is linked to by `_inherits` a model has the fields, not the methods.
            "field": self._ancestors(model_name, linked=True),
            "method": [*self._ancestors(model_name), "base"],  # every model builds on `base`
        }
        found: dict[str, dict[str, str]] = {"field": {}, "method": {}}
        for kind, models in sources.items():
            for model in models:
                query = f"SELECT DISTINCT {kind}_name FROM model_{kind}s WHERE model_name = ?"
                for (name,) in self._conn.execute(query, (model,)):
                    found[kind].setdefault(name, model)
        return found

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

    @property
    def update_command(self) -> str:
        """The command that puts current data in the place of this file. A download never replaces Enterprise data."""
        command = ["sudoo", "snapshot", "pull", self.version]
        if not self.is_community:
            command = ["sudoo", "snapshot", "build-v4", self.version, "--source", str(Path(self.source_root).parent)]
        return shlex.join([*command, "--output", str(self.path.parent)])

    @property
    def outdated_note(self) -> str:
        """What to add to an answer about a screen when this file is older than the program, else ""."""
        if self.data_revision >= V4_DATA_REVISION:
            return ""
        return (
            f"The local Odoo {self.version} data is an older edition: long templates are cut, and changes of separate "
            "copies of a screen can be mixed into the original, so check a surprising result in the Odoo source. "
            f"To get the current data run `{self.update_command}` and start sudoo again."
        )

    def find_views_for_model(
        self,
        model_name: str,
        view_type: str | None = None,
        *,
        installed: frozenset[str] | None = None,
    ) -> list[dict[str, Any]]:
        """The views of a model. Within a type the one that Odoo opens by default comes first."""
        # Odoo renamed the list screen from "tree" to "list" in 18.0. Both words mean the same here.
        types = ["list", "tree"] if view_type in ("list", "tree") else [view_type] if view_type else []
        of_type = f"AND view_type IN ({', '.join('?' * len(types))}) " if types else ""
        rows = self._conn.execute(
            "SELECT xml_id, model, view_type, inherit_id, mode, active, priority, source_module, file_path, line_no "
            f"FROM views WHERE model = ? {of_type}"
            "ORDER BY view_type, mode = 'primary' DESC, active DESC, priority, name, seq",
            (model_name, *types),
        ).fetchall()
        return [dict(r) for r in rows if installed is None or r["source_module"] in installed]

    def get_view_row(self, xml_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM views WHERE xml_id = ?", (xml_id,)).fetchone()
        if row is not None:
            return dict(row)
        # Fallback bare xml_id match
        row = self._conn.execute("SELECT * FROM views WHERE bare_id = ? LIMIT 1", (xml_id,)).fetchone()
        return dict(row) if row is not None else None

    def get_view_changes(self, xml_id: str) -> list[dict[str, Any]]:
        """The views that change this one directly, in the order Odoo applies them."""
        rows = self._conn.execute("SELECT * FROM views WHERE inherit_id = ? ORDER BY priority, seq", (xml_id,))
        return [dict(r) for r in rows]

    def _view_lineage(self, view: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The screen a view belongs to, and what this screen is made of: the original view, then every copy of it."""
        screen: dict[str, Any] | None = None
        lineage: list[dict[str, Any]] = []
        seen: set[str] = set()
        current: dict[str, Any] | None = view
        while current is not None and current["xml_id"] not in seen:
            seen.add(current["xml_id"])
            parent = self.get_view_row(current["inherit_id"]) if current["inherit_id"] else None
            if current["mode"] == "primary" or parent is None:
                screen = screen or current
                lineage.insert(0, current)
            current = parent
        return screen or view, lineage or [view]

    def resolve_view(
        self,
        target: str,
        *,
        view_type: str | None = None,
        installed: frozenset[str] | None = None,
    ) -> dict[str, Any] | None:
        """Build the full screen for an xml_id or a (model, view_type), with every change that Odoo applies to it."""
        view = self.get_view_row(target)
        if view is None:
            # Treat target as a model name and take the view that Odoo opens by default
            candidates = self.find_views_for_model(target, view_type or "form", installed=installed)
            view = self.get_view_row(candidates[0]["xml_id"]) if candidates else None
        if view is None:
            return None
        screen, lineage = self._view_lineage(view)
        if installed is not None and any(v["source_module"] not in installed for v in lineage):
            return None

        def changes_of(parent: dict[str, Any]) -> list[dict[str, Any]]:
            changes = self.get_view_changes(parent["xml_id"])
            return [c for c in changes if installed is None or c["source_module"] in installed]

        result = combine_views(lineage, changes_of, self.version)
        return {
            "xml_id": screen["xml_id"],
            "requested": view["xml_id"],
            "active": bool(screen["active"]),
            "model": screen["model"],
            "view_type": screen["view_type"],
            "source_module": screen["source_module"],
            "file_path": screen["file_path"],
            "line_no": screen["line_no"],
            "chain": [_view_reference(v) for v in result.applied],
            "copies": [_view_reference(v) for v in result.copies],
            "switched_off": [_view_reference(v) for v in result.switched_off],
            "refused": [{**_view_reference(v), "change": message} for v, message in result.refused],
            "unreadable": [_view_reference(v) for v in result.unreadable],
            "arch": lineage[0]["arch"] if result.root is None else format_arch(result.root),
        }

    def test_xpath(self, resolved_arch: str, xpath_expr: str) -> dict[str, Any]:
        """Evaluate a proposed XPath expression directly against a resolved view arch."""
        try:
            root = etree.fromstring(resolved_arch.encode("utf-8"))
        except etree.XMLSyntaxError:
            error = f"Not tested: the local data has only a part of this view. {self.outdated_note}".strip()
            return {"valid": False, "tested": False, "error": error, "matches": []}
        try:
            matches = find_nodes(root, xpath_expr)
        except etree.XPathError as exc:
            return {"valid": False, "error": f"Invalid XPath syntax: {exc}", "matches": []}

        previews: list[str] = []
        elements: list[dict[str, str]] = []
        for m in matches[:5]:
            if isinstance(m, etree._Element):
                attrs = " ".join(f'{k}="{v}"' for k, v in list(m.attrib.items())[:5])
                previews.append(f"<{m.tag}{' ' + attrs if attrs else ''}>")
                xml = etree.tostring(m, encoding="unicode", pretty_print=True, with_tail=False)
                elements.append({"place": _place(m), "xml": xml.rstrip()})
            else:
                previews.append(str(m)[:120])
        return {
            "valid": len(matches) > 0,
            "match_count": len(matches),
            "matches": previews,
            "elements": elements,
            "error": "" if matches else "XPath matched 0 elements in resolved arch.",
        }

    # ------------------------------------------------------------------
    # RelaxNG Validation using exact embedded Odoo *.rng schemas
    # ------------------------------------------------------------------

    def validate_view_rng(self, arch_elem: etree._Element) -> list[str] | None:
        """Validate a view root element against this Odoo version's official RelaxNG schema.

        Returns the schema errors (empty when the view is valid), or None when Odoo has no schema
        for this kind of view in this version, or when the schema could not be loaded.
        """
        rng = self._get_rng(f"{arch_elem.tag}_view.rng")
        if rng is None:
            return None
        if rng.validate(arch_elem):
            return []
        # The parser names the innermost problem first, the rest follows from it.
        return list(dict.fromkeys(error.message for error in rng.error_log))[:4]

    def _get_rng(self, filename: str) -> etree.RelaxNG | None:
        if filename not in self._rng_cache:
            compiled = None
            try:
                doc = self._rng_document(filename)
                compiled = etree.RelaxNG(doc) if doc is not None else None
            except (etree.LxmlError, KeyError) as exc:
                logger.warning("Could not load the view schema %s of Odoo %s: %s", filename, self.version, exc)
            self._rng_cache[filename] = compiled
        return self._rng_cache[filename]

    def _rng_document(self, filename: str) -> etree._Element | None:
        """Parse a stored schema with its includes written out.

        libxml2 looks for an included file on disk, and the snapshot has none, so the definitions
        of the included grammar take the place of the <include> node.
        """
        row = self._conn.execute("SELECT content FROM rng_schemas WHERE filename = ?", (filename,)).fetchone()
        if row is None:
            return None
        root = etree.fromstring(row["content"].encode("utf-8"))
        for include in list(root.iter("{*}include")):
            grammar = self._rng_document(Path(include.get("href") or "").name)
            if grammar is None:
                raise KeyError(f"{include.get('href')} is not in the snapshot")
            for definition in grammar:
                include.addprevious(definition)
            include.getparent().remove(include)
        return root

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

    def _rows_where(
        self, table: str, where: str, params: tuple[str, ...], installed: frozenset[str] | None
    ) -> list[dict[str, Any]]:
        rows = self._conn.execute(f"SELECT * FROM {table} WHERE {where}", params)
        return [for_modules(dict(r), installed) for r in rows if installed is None or r["source_module"] in installed]

    def model_security(self, model: str, *, installed: frozenset[str] | None = None) -> dict[str, list[dict[str, Any]]]:
        """The access rights and record rules of this model alone, not of models with a similar name."""
        # Older snapshot data has a dot for every underscore in these two tables (`l10n.latam.document.type`).
        names = (model, model.replace("_", "."))
        where = "model_name IN (?, ?) ORDER BY source_module, xml_id"
        return {
            "acls": self._rows_where("security_access", where, names, installed),
            "rules": self._rows_where("security_rules", where, names, installed),
        }

    def query_security(self, target: str, *, installed: frozenset[str] | None = None) -> dict[str, Any]:
        """What is known about a model, a group (with or without its module) or a module.

        `acls` and `rules` belong to the target itself. Models that only have it in their name are in
        `similar_models`, with the number of access rights and rules they have.
        """
        target = target.strip()
        of_model = self.model_security(target, installed=installed)
        order = "ORDER BY model_name, source_module, xml_id"
        acls = self._rows_where(
            "security_access",
            f"source_module = ? OR group_xml_id = ? OR substr(group_xml_id, instr(group_xml_id, '.') + 1) = ? {order}",
            (target, target, target),
            installed,
        )
        rules = self._rows_where(
            "security_rules",
            f"source_module = ? OR xml_id = ? OR instr(groups_json, ?) > 0 OR instr(groups_json, ?) > 0 {order}",
            (target, target, f'"{target}"', f'.{target}"'),
            installed,
        )
        own = {target, target.replace("_", ".")}
        similar: dict[str, dict[str, int]] = {}
        for kind, table in (("acls", "security_access"), ("rules", "security_rules")):
            for row in self._rows_where(table, "instr(model_name, ?) > 0 ORDER BY model_name", (target,), installed):
                if row["model_name"] not in own:
                    similar.setdefault(row["model_name"], {"acls": 0, "rules": 0})[kind] += 1

        contains = "instr(lower(xml_id), lower(?)) > 0 OR instr(lower(name), lower(?)) > 0 OR source_module = ?"
        exact_first = "ORDER BY xml_id = ? DESC, xml_id"
        return {
            "acls": of_model["acls"] + [a for a in acls if a not in of_model["acls"]],
            "rules": of_model["rules"] + [r for r in rules if r not in of_model["rules"]],
            "similar_models": similar,
            "groups": self._rows_where("security_groups", f"{contains} {exact_first}", (target,) * 4, installed),
            "privileges": self._rows_where(
                "security_privileges", f"{contains} {exact_first}", (target,) * 4, installed
            ),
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
        # The address itself comes first, then the ones that start with it.
        order = "ORDER BY route_pattern = ? DESC, route_pattern LIKE ? DESC, length(route_pattern), id"
        params.extend([query.strip(), f"{query.strip()}%", limit])
        rows = self._conn.execute(f"SELECT * FROM routes WHERE {' AND '.join(where)} {order} LIMIT ?", params)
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
        return [for_modules(dict(r), None) for r in rows]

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


def selection_values(definitions: list[dict[str, Any]]) -> list[str] | str:
    """All values of a selection field, from its definitions in load order.

    When they cannot be told it is the code that sets them, or "" when the data does not even have that.
    """
    values: list[str] | str = ""
    for row in definitions:
        attrs = json.loads(row["attrs_json"] or "{}")
        given = json.loads(row["selection_json"] or "[]") or attrs.get("selection")
        if given is not None:
            values = given
        elif "selection_add" not in attrs:
            values = ""  # older data does not say whether this definition adds values
        added = attrs.get("selection_add", [])
        if isinstance(added, str):
            values = added
        elif isinstance(values, list):
            values = values + [value for value in added if value not in values]
    return values


def _view_reference(view: dict[str, Any]) -> dict[str, Any]:
    return {key: view[key] for key in ("xml_id", "source_module", "priority", "file_path")}


def _place(element: etree._Element) -> str:
    """Where an element stands: `form > sheet > group[@name='sale_header']`."""
    steps = [element, *element.iterancestors()]
    return " > ".join(f"{e.tag}[@name='{e.get('name')}']" if e.get("name") else str(e.tag) for e in reversed(steps))
