"""Redesigned Sudoo MCP v2 tool surface: 12 crisp, direct-query SQLite v4 tools covering all Odoo layers.

Designed for maximum code reliability, minimal schema token overhead (~80% smaller than v1),
progressive disclosure, live RelaxNG/XPath validation, inline versioned gotchas, and bounded
source-reading escape hatches.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from sudoo.intelligence.snapshot_downloader import download_v4_snapshot, is_auto_download_enabled
from sudoo.intelligence.symbol_search import SEARCH_KINDS
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.v4_validator import check_custom_module
from sudoo.knowledge.playbooks import format_inline_gotchas, get_matching_gotchas, render_guide
from sudoo.mcp.answer_parts import in_parts
from sudoo.mcp.odoo_source import read_source, search_source

logger = logging.getLogger(__name__)

V2_SUPPORTED_VERSIONS = ("16.0", "17.0", "18.0", "19.0", "20.0")


class V4Registry:
    """Thread-safe pool of open read-only V4SnapshotDB handles (near-zero RAM)."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._dbs: dict[str, V4SnapshotDB] = {}
        self._cache_dir = cache_dir

    def _resolve_cache_dir(self) -> Path:
        if self._cache_dir is not None:
            return self._cache_dir.expanduser()
        env_dir = os.environ.get("SUDOO_CACHE_DIR", "").strip()
        if env_dir:
            return Path(env_dir).expanduser()
        xdg = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        v4_dir = xdg / "sudoo" / "snapshots_v4"
        if v4_dir.is_dir() and any(v4_dir.glob("*.sqlite")):
            return v4_dir
        repo_v4 = Path(__file__).resolve().parent.parent.parent / ".cache" / "snapshots_v4"
        if repo_v4.is_dir() and any(repo_v4.glob("*.sqlite")):
            return repo_v4
        return v4_dir

    def _resolve_source_root(self) -> Path | None:
        env_src = os.environ.get("ODOO_SOURCE_PATH", "").strip()
        if env_src:
            p = Path(env_src).expanduser()
            if p.is_dir():
                return p
        default = Path.home() / "work" / "src" / "odoo"
        return default if default.is_dir() else None

    def normalize_version(self, version: str) -> str:
        v = (version or "").strip()
        if v.isdigit():
            v = f"{v}.0"
        if v not in V2_SUPPORTED_VERSIONS:
            raise ValueError(f"Unsupported Odoo version '{v}'. Supported: {', '.join(V2_SUPPORTED_VERSIONS)}")
        return v

    def available_versions(self) -> list[str]:
        cache_dir = self._resolve_cache_dir()
        if not cache_dir.is_dir():
            return []
        found = sorted(p.stem for p in cache_dir.glob("*.sqlite") if p.stem in V2_SUPPORTED_VERSIONS)
        return found

    def get_db(self, version: str) -> V4SnapshotDB:
        v = self.normalize_version(version)
        with self._lock:
            if v in self._dbs:
                return self._dbs[v]
            cache_dir = self._resolve_cache_dir()
            db_path = cache_dir / f"{v}.sqlite"
            if not db_path.is_file():
                alt = cache_dir.parent / "snapshots_v4" / f"{v}.sqlite"
                if alt.is_file():
                    db_path = alt
                elif is_auto_download_enabled():
                    db_path = download_v4_snapshot(v, cache_dir)
                else:
                    raise FileNotFoundError(
                        f"SQLite v4 snapshot for Odoo {v} not found at {db_path}. "
                        f"Pull it with `sudoo snapshot pull {v}` or build locally with `sudoo snapshot build-v4 {v}`."
                    )
            elif is_auto_download_enabled():
                db_path = download_v4_snapshot(v, cache_dir)  # only downloads when there is newer data
            db = V4SnapshotDB(db_path)
            self._dbs[v] = db
            return db

    def get_version_source_dir(self, version: str) -> Path:
        v = self.normalize_version(version)
        src = self._resolve_source_root()
        if src is None:
            named = os.environ.get("ODOO_SOURCE_PATH", "").strip()
            reason = f"ODOO_SOURCE_PATH is {named}, which is not a folder" if named else "ODOO_SOURCE_PATH is not set"
            raise FileNotFoundError(
                f"There is no local copy of the Odoo source ({reason}). This tool needs a folder with one folder per "
                f"version, such as {v}/odoo. The other odoo_* tools work without it: `odoo_method` shows the code of a "
                "method and `odoo_view` a complete screen."
            )
        vdir = src / v
        if not vdir.is_dir():
            raise FileNotFoundError(f"The local Odoo source has no version {v}: there is no folder {vdir}.")
        return vdir

    def has_source(self, version: str) -> bool:
        try:
            return self.get_version_source_dir(version).is_dir()
        except (FileNotFoundError, ValueError):
            return False


_V4_REG = V4Registry()


def _view_not_found(db: V4SnapshotDB, target: str, view_type: str | None, installed: frozenset[str] | None) -> str:
    """Say which views the model does have, when the one that was asked for does not exist."""
    by_type: dict[str, list[str]] = {}
    for view in db.find_views_for_model(target, installed=installed):
        if view["mode"] == "primary":
            by_type.setdefault(view["view_type"], []).append(f"`{view['xml_id']}`")
    if not by_type and installed is not None and db.get_view_row(target):
        return f"View `{target}` needs a module that is not in installed_modules (nor needed by one of them)."
    if not by_type:
        return f"View `{target}` not found in Odoo {db.version}. Try `odoo_search('{target}', '{db.version}', kind='view')`."
    lines = [f"`{target}` has no {view_type or 'form'} view in Odoo {db.version}. It has these:"]
    lines.extend(f"- **{kind}**: {', '.join(ids[:8])}" for kind, ids in by_type.items())
    return "\n".join(lines)


def _view_notes(db: V4SnapshotDB, resolved: dict[str, Any]) -> list[str]:
    """What else to know about a screen before changing it."""

    def names(views: list[dict[str, Any]]) -> str:
        shown = ", ".join(f"`{v['xml_id']}` [{v['source_module']}]" for v in views[:8])
        return f"{shown} and {len(views) - 8} more" if len(views) > 8 else shown

    notes = []
    if resolved["requested"] != resolved["xml_id"]:
        notes.append(f"- `{resolved['requested']}` is a change to this screen. The whole screen is shown.")
    if not resolved["active"]:
        notes.append("- This whole screen is switched off by default.")
    if resolved["copies"]:
        notes.append(
            f"- **Separate screens based on this one**: {names(resolved['copies'])}. A change to this screen also "
            "reaches them, but their own changes are not shown here."
        )
    if resolved["switched_off"]:
        notes.append(f"- **Switched off by default, so not applied here**: {names(resolved['switched_off'])}")
    if resolved["refused"]:
        notes.append(
            "- **Changes left out, because their place is missing when all these modules are installed together**: "
            + ", ".join(f"`{r['xml_id']}` {r['change']}" for r in resolved["refused"][:5])
        )
    if resolved["unreadable"]:
        notes.append(f"- **Not included, the local data has only a part of them**: {names(resolved['unreadable'])}")
    if db.outdated_note:
        notes.append(f"- **Note**: {db.outdated_note}")
    return notes


V2_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "odoo_search",
        "odoo_model",
        "odoo_method",
        "odoo_view",
        "odoo_frontend",
        "odoo_security",
        "odoo_artifacts",
        "odoo_guide",
        "odoo_diff",
        "odoo_check_module",
        "odoo_read_source",
        "odoo_search_source",
    }
)


def _count(found: int, limit: int, total: int) -> str:
    shown = min(found, limit)
    return str(total) if shown == total else f"{shown} of {total}"


def _access_line(acl: dict[str, Any]) -> str:
    perms = "".join(
        letter
        for letter, key in (("R", "perm_read"), ("W", "perm_write"), ("C", "perm_create"), ("U", "perm_unlink"))
        if acl[key]
    )
    return (
        f"- `{acl['xml_id']}`: model=`{acl['model_name']}` group=`{acl['group_xml_id'] or 'ALL'}` "
        f"perms=`{perms or '-'}`"
    )


def register_v2_tools(server: FastMCP, registry: V4Registry | None = None, *, reads_source: bool = True) -> None:
    """Register the streamlined Sudoo MCP v2 tools on `server`.

    ``registry`` defaults to the process-wide ``_V4_REG``; the HTTP bridge passes its own so
    tools read snapshots from the bridge's cache directory. The bridge also has no ``reads_source``
    tools (odoo_read_source, odoo_search_source), because they read files of the computer they run on.
    """
    reg = registry or _V4_REG

    def can_use(source_tool: str, version: str) -> bool:
        """Whether an answer may name a tool that reads the source: it is offered here and there is a source."""
        return server._tool_manager.get_tool(source_tool) is not None and reg.has_source(version)

    @server.tool()
    def odoo_search(
        query: str,
        version: str,
        kind: str = "all",
        module: str | None = None,
        limit: int = 15,
    ) -> str:
        """Find models, fields, methods, views, OWL components, JS registries, security groups, routes, actions, menus, crons, reports, and upgrade-util functions of an Odoo version by any part of their name. The closest name comes first.

        Args:
            query: Name or part of it, with or without the module (e.g. 'tax_ids', 'view_picking_form', 'sale.order.action_confirm', 'systray', 'res.groups'). Several words must all match.
            version: Odoo version ('18.0', '19.0', '20.0').
            kind: Filter kind: all, model, field, method, view, owl_component, js_registry, security_group, route, action_window, action_server, action_report, action_client, menu, cron, mail_template, sequence, upgrade_util.
            module: Optional addon module filter (e.g. 'sale', 'stock', 'web').
            limit: Max results (default 15, max 40).
        """
        try:
            db = reg.get_db(version)
            kind = kind or "all"
            if kind not in ("all", *SEARCH_KINDS):
                return f"Error: Unknown kind '{kind}'. Use one of: all, {', '.join(SEARCH_KINDS)}."
            shown = min(max(limit, 1), 40)
            rows = db.search(query, kind=kind, module=module, limit=shown + 1)
        except Exception as exc:
            return f"Error: {exc}"

        count = f"the first {shown} hits" if len(rows) > shown else f"{len(rows)} hits"
        lines = [f"# Search `{query}` in Odoo {db.version} (kind={kind}, {count})", ""]
        if not rows:
            hint = (
                "No matches found. Every word of the query has to be part of the name, so try one word of it. "
                f"`odoo_view('<model>', '{db.version}')` and `odoo_model` show what a model has."
            )
            if can_use("odoo_search_source", version):
                hint += " `odoo_search_source` searches the source files."
            lines.append(hint)
        else:
            for r in rows[:shown]:
                loc = f" (`{r['file_path']}`)" if r.get("file_path") else ""
                owner = f" on `{r['owner']}`" if r.get("owner") else ""
                summary = f" - {r['summary']}" if r.get("summary") else ""
                lines.append(f"- **[{r['kind']}]** `{r['symbol']}`{owner} [{r['source_module']}]{summary}{loc}")
            if len(rows) > shown:
                lines.append("- ... there are more. Add `kind` or `module`, or a longer part of the name.")

        gotchas = get_matching_gotchas(db.version, query=query, limit=2)
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

    @server.tool()
    def odoo_model(
        model: str,
        version: str,
        detail: str = "summary",
        filter_text: str | None = None,
        installed_modules: list[str] | None = None,
        part: int = 1,
    ) -> str:
        """Inspect an Odoo model with per-module provenance, fields, methods, constraints, and security rules.

        Args:
            model: Technical model name (e.g. 'sale.order.line', 'stock.picking', 'res.groups').
            version: Odoo version ('18.0', '19.0', '20.0').
            detail: 'summary' (compact overview, default), 'fields', 'methods', 'security', or 'full'.
            filter_text: Optional substring filter for field or method names (e.g. 'tax', 'uom', 'move').
            installed_modules: Optional list of installed modules to scope provenance.
            part: A long answer comes in parts and says so. Pass 2 for the next part, and so on.
        """
        try:
            db = reg.get_db(version)
            inst = db.expand_installed_modules(installed_modules)
            info = db.get_model(model, installed=inst)
        except Exception as exc:
            return f"Error: {exc}"

        if info is None:
            sug = db.suggest_models(model)
            return (
                f"Model `{model}` not found in Odoo {db.version}. Similar: {', '.join(f'`{s}`' for s in sug) or 'none'}"
            )

        flt = (filter_text or "").strip().lower()
        # The summary gives a first impression. With a detail or a filter nothing is left out.
        short = detail == "summary" and not flt
        fields_map = info["fields"]
        methods_map = info["methods"]
        if flt:
            fields_map = {
                k: v for k, v in fields_map.items() if flt in k.lower() or flt in (v.get("comodel_name") or "").lower()
            }
            methods_map = {k: v for k, v in methods_map.items() if flt in k.lower()}

        lines = [
            f"# Model `{info['name']}` (Odoo {db.version}, {info['model_type']})",
            f"- **Description**: {info['description'] or 'n/a'}",
            f"- **Modules ({len(info['source_modules'])})**: {', '.join(info['source_modules'][:15])}",
        ]
        if info["inherit_chain"]:
            lines.append(f"- **Inherits**: {', '.join(info['inherit_chain'])}")
        if info["inherits_map"]:
            lines.append(f"- **Delegation (`_inherits`)**: {info['inherits_map']}")
        if info["constraints"]:
            lines.append(f"- **Constraints ({len(info['constraints'])})**:")
            for c in info["constraints"][:8] if short else info["constraints"]:
                lines.append(f"  - `{c['name']}` ({c['kind']}): `{c['definition']}` [{c['source_module']}]")

        sec = db.model_security(model, installed=inst)
        head = lines
        head.append(
            f"- **Totals**: {len(info['fields'])} fields, {len(info['methods'])} methods, "
            f"{len(sec['acls'])} ACLs, {len(sec['rules'])} record rules"
        )

        lines = []
        if detail in ("summary", "fields", "full"):
            limit_f = 35 if short else len(fields_map)
            lines.extend(["", f"## Fields ({_count(len(fields_map), limit_f, len(info['fields']))})"])
            for fname in sorted(fields_map)[:limit_f]:
                f = fields_map[fname]
                extra: list[str] = []
                if f["comodel_name"]:
                    extra.append(f"-> {f['comodel_name']}")
                if f["compute"]:
                    extra.append(f"compute={f['compute']}")
                if f["related"]:
                    extra.append(f"related={f['related']}")
                if f["required"]:
                    extra.append("required")
                if f["store"]:
                    extra.append("store")
                sel = json.loads(f["selection_json"] or "[]")
                if sel:
                    extra.append(f"selection={sel}")
                ex_str = f" ({', '.join(extra)})" if extra else ""
                lines.append(f"- `{fname}`: **{f['field_type']}**{ex_str} [{f['source_module']}]")
            if len(fields_map) > limit_f:
                lines.append(f"- ... ({len(fields_map) - limit_f} more: pass `detail='fields'` or `filter_text='...'`)")

        if detail in ("summary", "methods", "full"):
            limit_m = 25 if short else len(methods_map)
            pub_first = sorted(methods_map.keys(), key=lambda m: (m.startswith("_"), m))
            lines.extend(["", f"## Methods ({_count(len(methods_map), limit_m, len(info['methods']))})"])
            for mname in pub_first[:limit_m]:
                m = methods_map[mname]
                stack = info["method_stacks"].get(mname, [m["source_module"]])
                chain_str = " -> ".join([*stack[:5], "..."] if len(stack) > 5 else stack)
                lines.append(f"- `{mname}{m['signature']}` [{chain_str}] (`{m['file_path']}:{m['line_no']}`)")
            if len(methods_map) > limit_m:
                lines.append(
                    f"- ... ({len(methods_map) - limit_m} more: pass `detail='methods'` or `filter_text='...'`)"
                )

        if detail in ("security", "full"):
            lines.extend(["", f"## Security ({len(sec['acls'])} ACLs, {len(sec['rules'])} rules)"])
            lines.extend(_access_line(a) for a in sec["acls"])
            for r in sec["rules"]:
                scope = "GLOBAL" if r["is_global"] else f"groups={r['groups_json']}"
                lines.append(f"- Rule `{r['xml_id']}` ({scope}): `{r['domain_force']}`")

        gotchas = get_matching_gotchas(db.version, models=[model], topics=["orm"], query=filter_text or "", limit=3)
        return in_parts(head, lines, part, first_part_only=format_inline_gotchas(gotchas, db.version))

    @server.tool()
    def odoo_method(
        model: str,
        method: str,
        version: str,
        include_source: bool = True,
        installed_modules: list[str] | None = None,
        part: int = 1,
    ) -> str:
        """Trace a method's exact per-module override chain (in topological load order) with signatures, decorators, file:line, and source code.

        Args:
            model: Technical model name (e.g. 'sale.order').
            method: Method name (e.g. 'action_confirm', '_compute_amount', 'create').
            version: Odoo version ('18.0', '19.0', '20.0').
            include_source: Include the complete Python source code of each override (default True).
            installed_modules: Optional installed modules filter.
            part: A long answer comes in parts and says so. Pass 2 for the next part, and so on.
        """
        try:
            db = reg.get_db(version)
            inst = db.expand_installed_modules(installed_modules)
            stack = db.get_method_stack(model, method, installed=inst)
        except Exception as exc:
            return f"Error: {exc}"

        if not stack:
            return f"Method `{model}.{method}` not found in Odoo {db.version}."

        head = [f"# Method Stack: `{model}.{method}` (Odoo {db.version}, {len(stack)} definition(s))"]
        if len(stack) > 1:
            head.append(f"- **Load order**: {' -> '.join(entry['source_module'] for entry in stack)}")
        lines = [""]
        for idx, entry in enumerate(stack, 1):
            mixin_tag = f" (via mixin `{entry['from_mixin']}`)" if entry.get("from_mixin") else ""
            decs = json.loads(entry.get("decorators_json") or "[]")
            dec_str = " ".join(f"@{d}" for d in decs) if decs else "(no decorators)"
            super_tag = "calls super()" if entry["calls_super"] else "NO super()"
            lines.append(f"## {idx}. `{entry['source_module']}`{mixin_tag} - `{entry['file_path']}:{entry['line_no']}`")
            lines.append(f"- Signature: `def {method}{entry['signature']}` | {dec_str} | {super_tag}")
            if include_source and entry.get("source"):
                # Older snapshot data stops after 8,000 characters and marks that place.
                src, cut, _ = entry["source"].partition("\n# ... (truncated;")
                lines.extend(["```python", src, "```"])
                if cut:
                    note = "The local data has only this first part of the method."
                    if can_use("odoo_read_source", version):
                        next_line = entry["line_no"] + src.count("\n")
                        note += (
                            f" Read on with `odoo_read_source('{db.version}', '{entry['file_path']}', {next_line})`."
                        )
                    else:
                        note += f" Newer data has all of it: run `{db.update_command}` and start sudoo again."
                    lines.append(note)
            lines.append("")

        gotchas = get_matching_gotchas(db.version, models=[model], query=method, limit=2)
        return in_parts(head, lines, part, first_part_only=format_inline_gotchas(gotchas, db.version))

    @server.tool()
    def odoo_view(
        target: str,
        version: str,
        view_type: str | None = None,
        xpath: str | None = None,
        installed_modules: list[str] | None = None,
        part: int = 1,
    ) -> str:
        """Resolve an Odoo XML view (by xml_id or model name + view_type) with inheritance applied, and optionally live-test an XPath expression against it.

        Args:
            target: View xml_id (e.g. 'stock.view_picking_form', 'sale.view_order_form') OR model name (e.g. 'stock.picking').
            version: Odoo version ('18.0', '19.0', '20.0').
            view_type: Optional view type when target is a model name ('form', 'list', 'kanban', 'search'). 'list' and 'tree' mean the same in every version.
            xpath: Optional XPath expression to live-test against the resolved arch before writing XML! The answer then shows the elements it matches with everything in them, instead of the whole screen.
            installed_modules: Optional installed modules filter.
            part: A long answer comes in parts and says so. Pass 2 for the next part, and so on.
        """
        try:
            db = reg.get_db(version)
            inst = db.expand_installed_modules(installed_modules)
            resolved = db.resolve_view(target, view_type=view_type, installed=inst)
        except Exception as exc:
            return f"Error: {exc}"

        if resolved is None:
            return _view_not_found(db, target, view_type, inst)

        lines = [
            f"# Resolved View `{resolved['xml_id']}` (Odoo {db.version})",
            f"- **Model**: `{resolved['model']}` | **Type**: `{resolved['view_type']}` | **Source**: `{resolved['file_path']}:{resolved['line_no']}`",
            f"- **Inheritance chain ({len(resolved['chain'])})**: "
            + ", ".join(f"`{c['xml_id']}` [{c['source_module']}]" for c in resolved["chain"]),
            *_view_notes(db, resolved),
        ]

        if xpath:
            xp_res = db.test_xpath(resolved["arch"], xpath)
            if xp_res["valid"]:
                status = f"MATCHED ({xp_res['match_count']} node(s))"
            else:
                status = f"FAILED: {xp_res['error']}" if xp_res.get("tested", True) else xp_res["error"]
            lines.extend(["", f"## XPath Live Test: `{xpath}` -> **{status}**"])
            for m in xp_res.get("matches", []):
                lines.append(f"- `{m}`")
            if xp_res.get("match_count", 0) > len(xp_res["matches"]):
                lines.append(f"- ... only the first {len(xp_res['matches'])} are shown")

        head, lines = lines, []
        elements = xp_res.get("elements", []) if xpath else []
        for element in elements:
            lines.extend(["", f"Place: `{element['place']}`", "```xml", element["xml"], "```"])
        if not elements:
            lines.extend(["", "## Resolved Arch", "```xml", resolved["arch"], "```"])

        # A template (a report or a web page) belongs to no model.
        about = [resolved["model"] or "ir.ui.view"]
        gotchas = get_matching_gotchas(db.version, models=about, topics=["views"], query=xpath or target, limit=3)
        return in_parts(head, lines, part, first_part_only=format_inline_gotchas(gotchas, db.version))

    @server.tool()
    def odoo_frontend(
        query: str,
        version: str,
        kind: str = "all",
        module: str | None = None,
        limit: int = 15,
    ) -> str:
        """Query OWL 2 components, JS registries (fields, services, systray, views, actions), patch() usages, static QWeb XML templates, and manifest asset bundles.

        Args:
            query: Component, widget, service, registry key, template, or bundle name (e.g. 'badge', 'FormController', 'systray', 'orm', 'web.assets_backend').
            version: Odoo version ('18.0', '19.0', '20.0').
            kind: 'all', 'components', 'registries', 'fields', 'services', 'systray', 'patches', 'templates', 'assets'.
            module: Optional addon filter (e.g. 'web', 'sale', 'point_of_sale').
            limit: Max rows per section (default 15).
        """
        try:
            db = reg.get_db(version)
            res = db.query_frontend(query, kind=kind, module=module, limit=min(max(limit, 1), 30))
        except Exception as exc:
            return f"Error: {exc}"

        lines = [f"# Frontend Query `{query}` (Odoo {db.version}, kind={kind})", ""]
        total = 0

        if res.get("components"):
            total += len(res["components"])
            lines.append(f"## OWL / JS Components ({len(res['components'])})")
            for c in res["components"]:
                svcs = json.loads(c["services_json"] or "[]")
                hooks = json.loads(c["hooks_json"] or "[]")
                props = json.loads(c["props_json"] or "[]")
                lines.append(
                    f"- **`{c['name']}`** extends `{c['extends']}` | template=`{c['template'] or '-'}` "
                    f"| props={props[:8]} | services={svcs} | hooks={hooks} (`{c['file_path']}:{c['line_no']}`)"
                )
            lines.append("")

        if res.get("registries"):
            total += len(res["registries"])
            lines.append(f"## JS Registries ({len(res['registries'])})")
            for r in res["registries"]:
                lines.append(
                    f"- `registry.category('{r['category']}').add('{r['reg_key']}', {r['target_expr']})` "
                    f"[{r['source_module']}] (`{r['file_path']}:{r['line_no']}`)"
                )
            lines.append("")

        if res.get("patches"):
            total += len(res["patches"])
            lines.append(f"## JS Patches ({len(res['patches'])})")
            for p in res["patches"]:
                lines.append(
                    f"- `patch({p['target']}, ...)` [{p['source_module']}] (`{p['file_path']}:{p['line_no']}`)"
                )
            lines.append("")

        if res.get("qweb_templates"):
            total += len(res["qweb_templates"])
            lines.append(f"## Static QWeb XML Templates ({len(res['qweb_templates'])})")
            for t in res["qweb_templates"][:8]:
                inh = f" inherits `{t['t_inherit']}` ({t['t_inherit_mode']})" if t["t_inherit"] else ""
                lines.append(f"- **`{t['t_name']}`**{inh} (`{t['file_path']}:{t['line_no']}`)")
            lines.append("")

        if res.get("asset_bundles"):
            total += len(res["asset_bundles"])
            lines.append(f"## Asset Bundles ({len(res['asset_bundles'])})")
            for b in res["asset_bundles"]:
                lines.append(f"- `{b['bundle_name']}` [{b['source_module']}] ({b['op']}): `{b['pattern']}`")
            lines.append("")

        if total == 0:
            hint = "No frontend matches found. Try a shorter part of the name."
            if can_use("odoo_search_source", version):
                hint += " `odoo_search_source` searches the source files."
            lines.append(hint)

        gotchas = get_matching_gotchas(db.version, topics=["owl", "assets"], query=query, limit=3)
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

    @server.tool()
    def odoo_security(
        target: str,
        version: str,
        installed_modules: list[str] | None = None,
        part: int = 1,
    ) -> str:
        """Inspect ir.model.access.csv ACLs, ir.rule record rules (domains & multi-company rules), res.groups hierarchy, and res.groups.privilege (19.0+/20.0+).

        Args:
            target: Model name (e.g. 'sale.order'), group xml_id (e.g. 'stock.group_stock_user'), or module name (e.g. 'project').
            version: Odoo version ('18.0', '19.0', '20.0').
            installed_modules: Optional installed modules filter.
            part: A long answer comes in parts and says so. Pass 2 for the next part, and so on.
        """
        try:
            db = reg.get_db(version)
            inst = db.expand_installed_modules(installed_modules)
            if not target.strip():
                return "Error: Give a model, a group or a module as target."
            sec = db.query_security(target, installed=inst)
        except Exception as exc:
            return f"Error: {exc}"

        head = [f"# Security Index for `{target}` (Odoo {db.version})"]
        lines = [""]
        if sec["privileges"]:
            lines.append(f"## Group Privileges (`res.groups.privilege`, {len(sec['privileges'])})")
            for p in sec["privileges"]:
                lines.append(
                    f"- `{p['xml_id']}`: **{p['name']}** | category=`{p['category_xml_id']}` [{p['source_module']}]"
                )
            lines.append("")

        if sec["groups"]:
            lines.append(f"## Groups (`res.groups`, {len(sec['groups'])})")
            for g in sec["groups"]:
                implied = json.loads(g["implied_ids_json"] or "[]")
                parent_ref = (
                    f"privilege=`{g['privilege_xml_id']}`"
                    if g["privilege_xml_id"]
                    else f"category=`{g['category_xml_id']}`"
                )
                lines.append(
                    f"- `{g['xml_id']}`: **{g['name']}** ({parent_ref}, implies={implied}) (`{g['file_path']}`)"
                )
            lines.append("")

        if sec["acls"]:
            lines.append(f"## Access Rights (`ir.model.access.csv`, {len(sec['acls'])})")
            lines.extend(_access_line(a) for a in sec["acls"])
            lines.append("")

        if sec["rules"]:
            lines.append(f"## Record Rules (`ir.rule`, {len(sec['rules'])})")
            for r in sec["rules"]:
                scope = "GLOBAL" if r["is_global"] else f"groups={r['groups_json']}"
                lines.append(
                    f"- `{r['xml_id']}` on `{r['model_name']}` ({scope}): `{r['domain_force']}` (`{r['file_path']}`)"
                )
            lines.append("")

        if sec["similar_models"]:
            lines.append(f"## Other models with `{target}` in their name ({len(sec['similar_models'])})")
            lines.append("Their access rights are not part of the lists above. Ask for one of them by its own name.")
            for name, number in sec["similar_models"].items():
                lines.append(f"- `{name}` (access rights: {number['acls']}, record rules: {number['rules']})")
            lines.append("")

        if not any(sec.values()):
            lines.append(f"No security records matched `{target}`.")

        gotchas = get_matching_gotchas(
            db.version, models=[target, "res.groups", "ir.rule"], topics=["security"], limit=3
        )
        return in_parts(head, lines, part, first_part_only=format_inline_gotchas(gotchas, db.version))

    @server.tool()
    def odoo_artifacts(
        version: str,
        kind: str = "all",
        model: str | None = None,
        module: str | None = None,
        query: str = "",
        limit: int = 20,
    ) -> str:
        """Query non-view Odoo plumbing: HTTP routes/controllers, ir.actions.*, ir.ui.menu, ir.cron, mail.template, QWeb reports, module manifests, and upgrade-util APIs.

        Args:
            version: Odoo version ('18.0', '19.0', '20.0').
            kind: 'route', 'action_window', 'action_report', 'action_server', 'menu', 'cron', 'mail_template', 'sequence', 'module', 'upgrade_util', or 'all'.
            model: Optional target model filter (e.g. 'sale.order').
            module: Optional addon filter (e.g. 'mail', 'sale').
            query: Optional search keyword.
            limit: Max results (default 20).
        """
        try:
            db = reg.get_db(version)
            cap = min(max(limit, 1), 40)
            lines = [f"# Odoo {db.version} Artifacts (kind={kind})", ""]

            if kind == "module" and (module or query):
                m = db.get_module(module or query)
                if not m:
                    return f"Module `{module or query}` not found in Odoo {db.version}."
                lines.extend(
                    [
                        f"## Module `{m['name']}` ({m['edition']})",
                        f"- **Display Name**: {m['display_name']} | **Version**: `{m['version']}` | **Path**: `{m['rel_path']}`",
                        f"- **Depends**: {json.loads(m['depends_json'])}",
                        f"- **Data files**: {json.loads(m['data_json'])[:25]}",
                        f"- **Assets bundles**: {list(json.loads(m['assets_json']).keys())}",
                    ]
                )
            elif kind == "route":
                routes = db.query_routes(query=query, module=module, limit=cap)
                lines.append(f"## HTTP Routes ({len(routes)})")
                for r in routes:
                    lines.append(
                        f"- `{r['route_pattern']}` -> `{r['controller_class']}.{r['method_name']}{r['signature']}` "
                        f"(type=`{r['route_type']}`, auth=`{r['auth']}`, csrf={bool(r['csrf'])}) (`{r['file_path']}:{r['line_no']}`)"
                    )
            elif kind == "upgrade_util":
                funcs = db.query_upgrade_util(query=query, limit=cap)
                lines.append(f"## `odoo.upgrade.util` Functions ({len(funcs)})")
                for f in funcs:
                    doc_first = (f["docstring"] or "").splitlines()[0][:120] if f["docstring"] else ""
                    lines.append(f"- `util.{f['name']}{f['signature']}` [{f['submodule']}] - {doc_first}")
            else:
                arts = db.query_artifacts(kind=kind, model=model, module=module, query=query, limit=cap)
                lines.append(f"## Records ({len(arts)})")
                for a in arts:
                    flds = json.loads(a["fields_json"] or "{}")
                    preview = ", ".join(f"{k}={str(v)[:60]}" for k, v in list(flds.items())[:5])
                    lines.append(
                        f"- **[{a['kind']}]** `{a['xml_id']}` (model=`{a['model_name']}`): {preview} (`{a['file_path']}`)"
                    )
        except Exception as exc:
            return f"Error: {exc}"

        topic_map = {
            "cron": ["cron"],
            "route": ["controllers"],
            "action_report": ["reports"],
            "mail_template": ["reports"],
            "upgrade_util": ["upgrade_util", "migrations"],
        }
        gotchas = get_matching_gotchas(
            db.version, topics=topic_map.get(kind, ["reports", "cron"]), query=f"{kind} {query}", limit=3
        )
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

    @server.tool()
    def odoo_guide(topic: str, version: str, context: str = "") -> str:
        """Get curated, version-exact Odoo best practices, pitfalls, gotchas, and canonical code recipes.

        Args:
            topic: One of: orm, views, owl, assets, security, controllers, reports, cron, migrations, upgrade_util, tests, performance, deployment (or free-text query).
            version: Target Odoo version ('18.0', '19.0', '20.0').
            context: Optional task description or model names to pull extra relevant gotchas.
        """
        try:
            v = reg.normalize_version(version)
            return render_guide(topic, v, context=context)
        except Exception as exc:
            return f"Error: {exc}"

    @server.tool()
    def odoo_diff(
        target: str,
        from_version: str,
        to_version: str,
        kind: str = "auto",
    ) -> str:
        """Compare a model, view, or security schema directly between two Odoo versions (e.g. 18.0 -> 19.0 or 19.0 -> 20.0).

        Args:
            target: Model name (e.g. 'sale.order.line', 'res.groups') or view xml_id (e.g. 'stock.view_picking_form').
            from_version: Source Odoo version ('18.0', '19.0').
            to_version: Target Odoo version ('19.0', '20.0').
            kind: 'auto', 'model', or 'view'.
        """
        try:
            db_from = reg.get_db(from_version)
            db_to = reg.get_db(to_version)
        except Exception as exc:
            return f"Error: {exc}"

        lines = [f"# Diff `{target}`: Odoo {db_from.version} -> {db_to.version}", ""]

        is_view = kind == "view" or (
            kind == "auto" and db_from.get_model(target) is None and db_to.get_model(target) is None
        )
        if is_view:
            v1 = db_from.resolve_view(target)
            v2 = db_to.resolve_view(target)
            if not v1 and not v2:
                return f"Neither model nor view `{target}` found in {db_from.version} or {db_to.version}."
            f1 = set(re.findall(r'<field[^>]+name=["\']([^"\']+)["\']', v1["arch"])) if v1 else set()
            f2 = set(re.findall(r'<field[^>]+name=["\']([^"\']+)["\']', v2["arch"])) if v2 else set()
            lines.append(f"- **Removed fields in view**: {sorted(f1 - f2) or 'none'}")
            lines.append(f"- **Added fields in view**: {sorted(f2 - f1) or 'none'}")
            lines.append(f"- **Inheritance count**: {len(v1['chain']) if v1 else 0} -> {len(v2['chain']) if v2 else 0}")
        else:
            m1 = db_from.get_model(target)
            m2 = db_to.get_model(target)
            f1 = set(m1["fields"]) if m1 else set()
            f2 = set(m2["fields"]) if m2 else set()
            me1 = set(m1["methods"]) if m1 else set()
            me2 = set(m2["methods"]) if m2 else set()

            removed_f = sorted(f1 - f2)
            added_f = sorted(f2 - f1)
            changed_f = [
                f"{fn}: {m1['fields'][fn]['field_type']} -> {m2['fields'][fn]['field_type']}"
                for fn in sorted(f1 & f2)
                if m1 and m2 and m1["fields"][fn]["field_type"] != m2["fields"][fn]["field_type"]
            ]
            lines.append(f"## Fields ({len(removed_f)} removed, {len(added_f)} added, {len(changed_f)} type-changed)")
            if removed_f:
                lines.append(f"- **Removed**: {', '.join(f'`{x}`' for x in removed_f[:40])}")
            if added_f:
                lines.append(f"- **Added**: {', '.join(f'`{x}`' for x in added_f[:40])}")
            if changed_f:
                lines.append(f"- **Type changed**: {', '.join(changed_f[:20])}")

            removed_m = sorted(me1 - me2)
            added_m = sorted(me2 - me1)
            sig_changed = [
                f"`{mn}`: `{m1['methods'][mn]['signature']}` -> `{m2['methods'][mn]['signature']}`"
                for mn in sorted(me1 & me2)
                if m1 and m2 and m1["methods"][mn]["signature"] != m2["methods"][mn]["signature"]
            ]
            lines.extend(
                [
                    "",
                    f"## Methods ({len(removed_m)} removed, {len(added_m)} added, {len(sig_changed)} signature-changed)",
                ]
            )
            if removed_m:
                lines.append(f"- **Removed**: {', '.join(f'`{x}`' for x in removed_m[:30])}")
            if added_m:
                lines.append(f"- **Added**: {', '.join(f'`{x}`' for x in added_m[:30])}")
            for sc in sig_changed[:15]:
                lines.append(f"- Signature changed: {sc}")

        gotchas = get_matching_gotchas(db_to.version, models=[target], topics=["migrations"], query=target, limit=4)
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db_to.version))
        return "\n".join(lines)

    @server.tool()
    def odoo_check_module(
        module_path: str,
        version: str,
        from_version: str | None = None,
    ) -> str:
        """Validate a custom Odoo module in <50ms against the target version's snapshot: live RelaxNG view validation, live XPath checks, removed fields/imports, security load order, OWL/JS patch arity, N+1 loops, and migration idempotency.

        Always run this before finishing your edits to catch install/runtime errors early!

        Args:
            module_path: Absolute path to the custom module directory containing __manifest__.py.
            version: Target Odoo version ('18.0', '19.0', '20.0').
            from_version: Optional source version if upgrading an existing module.
        """
        p = Path(module_path).expanduser().resolve()
        if not p.is_dir():
            return f"Error: Directory not found: {p}"
        try:
            db = reg.get_db(version)
            rep = check_custom_module(p, db, from_version=from_version)
        except Exception as exc:
            return f"Error checking module: {exc}"

        status = (
            "PASS (0 critical issues)"
            if rep.critical_count == 0
            else f"FAIL ({rep.critical_count} critical, {rep.warning_count} warnings)"
        )
        lines = [
            f"# Module Check: `{rep.module_name}` (Odoo {rep.target_version}) -> **{status}**",
            f"Checked {rep.views_checked} view(s), {rep.rng_validated} RelaxNG schema(s), {rep.xpaths_verified} live XPath(s).",
            "",
        ]
        if not rep.findings:
            lines.append("All static, RelaxNG, XPath, security, OWL/JS, and version-compatibility checks passed!")
            return "\n".join(lines)

        order = {"critical": 0, "warning": 1, "info": 2}
        for f in sorted(rep.findings, key=lambda x: (order.get(x.severity, 9), x.file, x.line)):
            lines.append(f"- **[{f.severity.upper()} / {f.category}]** `{f.file}:{f.line}`: {f.message}")
            if f.fix:
                lines.append(f"  - Fix: {f.fix}")
        return "\n".join(lines)

    if not reads_source:
        return

    @server.tool()
    def odoo_read_source(
        version: str,
        path: str,
        start_line: int = 1,
        end_line: int = 120,
    ) -> str:
        """Escape hatch: read an exact line range from Odoo source files (using file_path:line_no returned by other tools).

        Args:
            version: Odoo version ('18.0', '19.0', '20.0').
            path: Relative path inside the Odoo version tree (e.g. 'odoo/addons/sale/models/sale_order_line.py').
            start_line: 1-based start line (default 1).
            end_line: 1-based end line inclusive (max 200 lines per call).
        """
        try:
            return read_source(reg.get_version_source_dir(version), version, path, start_line, end_line)
        except Exception as exc:
            return f"Error: {exc}"

    @server.tool()
    def odoo_search_source(
        version: str,
        pattern: str,
        scope: str = "",
        file_glob: str = "",
        limit: int = 25,
    ) -> str:
        """Escape hatch: fast search scoped inside Odoo source when structured tools do not cover an obscure detail.

        Args:
            version: Odoo version ('18.0', '19.0', '20.0').
            pattern: Regular expression. When it matches nothing or is not valid, it is searched as plain text (e.g. 'def action_confirm(').
            scope: Optional relative folder or file (e.g. 'odoo/addons/stock', 'odoo/odoo/orm').
            file_glob: Optional filename glob (e.g. '*.py', '*.js', '*.xml').
            limit: Max matching lines (default 25, max 60).
        """
        try:
            vdir = reg.get_version_source_dir(version)
            return search_source(vdir, version, pattern, scope, file_glob, limit)
        except Exception as exc:
            return f"Error: {exc}"
