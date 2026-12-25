"""Redesigned Sudoo MCP v2 tool surface: 12 crisp, direct-query SQLite v4 tools covering all Odoo layers.

Designed for maximum code reliability, minimal schema token overhead (~80% smaller than v1),
progressive disclosure, live RelaxNG/XPath validation, inline versioned gotchas, and bounded
source-reading escape hatches.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from sudoo.intelligence.snapshot_downloader import download_v4_snapshot, is_auto_download_enabled
from sudoo.intelligence.symbol_search import SEARCH_KINDS
from sudoo.intelligence.v4_store import V4SnapshotDB, selection_values
from sudoo.intelligence.v4_validator import check_custom_module
from sudoo.knowledge.playbooks import format_inline_gotchas, get_matching_gotchas, render_guide
from sudoo.mcp.answer_parts import first_few, in_parts, listing
from sudoo.mcp.odoo_source import read_source, search_source
from sudoo.mcp.version_diff import compare_versions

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


def _not_found(db: V4SnapshotDB, text: str) -> str:
    """A "not found" answer, with what this snapshot does not cover: missing there is not missing in Odoo."""
    return f"{text}\n\n{db.coverage_note}" if db.coverage_note else text


def _view_not_found(db: V4SnapshotDB, target: str, view_type: str | None, installed: frozenset[str] | None) -> str:
    """Say which views the model does have, when the one that was asked for does not exist."""
    by_type: dict[str, list[str]] = {}
    for view in db.find_views_for_model(target, installed=installed):
        if view["mode"] == "primary":
            by_type.setdefault(view["view_type"], []).append(f"`{view['xml_id']}`")
    if not by_type and installed is not None and db.get_view_row(target):
        return f"View `{target}` needs a module that is not in installed_modules (nor needed by one of them)."
    if not by_type:
        hint = f"Try `odoo_search('{target}', '{db.version}', kind='view')`."
        return _not_found(db, f"View `{target}` not found in {db.label}. {hint}")
    lines = [f"`{target}` has no {view_type or 'form'} view in {db.label}. It has these:"]
    lines.extend(f"- **{kind}**: {first_few(ids)}" for kind, ids in by_type.items())
    return _not_found(db, "\n".join(lines))


def _view_notes(db: V4SnapshotDB, resolved: dict[str, Any]) -> list[str]:
    """What else to know about a screen before changing it."""

    def names(views: list[dict[str, Any]]) -> str:
        return first_few([f"`{v['xml_id']}` [{v['source_module']}]" for v in views])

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
            + first_few([f"`{r['xml_id']}` {r['change']}" for r in resolved["refused"]])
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


def _symbol_line(symbol: dict[str, Any]) -> str:
    owner = f" on `{symbol['owner']}`" if symbol["owner"] else ""
    summary = f" - {symbol['summary']}" if symbol["summary"] else ""
    path = f" (`{symbol['file_path']}`)" if symbol["file_path"] else ""
    modules = first_few(symbol["source_module"].split(","), 5)
    return f"- **[{symbol['kind']}]** `{symbol['symbol']}`{owner} [{modules}]{summary}{path}"


def _unknown_module(db: V4SnapshotDB, module: str | None) -> str:
    """A sentence for an answer without hits when the module that limits it is not in the data, else ""."""
    if not module or db.get_module(module):
        return ""
    only = " It holds Odoo Community only." if db.is_community else ""
    return f" The data of Odoo {db.version} has no module `{module}`.{only}"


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


def _route_line(route: dict[str, Any]) -> str:
    return (
        f"- `{route['route_pattern']}` -> `{route['controller_class']}.{route['method_name']}{route['signature']}` "
        f"(type=`{route['route_type']}`, auth=`{route['auth']}`, csrf={bool(route['csrf'])}) "
        f"(`{route['file_path']}:{route['line_no']}`)"
    )


def _upgrade_util_line(function: dict[str, Any]) -> str:
    summary = (function["docstring"] or "").partition("\n")[0]
    return f"- `util.{function['name']}{function['signature']}` [{function['submodule']}] - {summary}"


def _record_line(record: dict[str, Any], *, whole: bool = False) -> str:
    values = [f"{name}={value}" for name, value in json.loads(record["fields_json"] or "{}").items()]
    if not whole:
        values = [value if len(value) <= 80 else f"{value[:80]}..." for value in values]
    return (
        f"- **[{record['kind']}]** `{record['xml_id']}` (model=`{record['model_name']}`): "
        f"{first_few(values, len(values) if whole else 5)} (`{record['file_path']}`)"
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
            module: Optional: only what this module defines or adds to (e.g. 'sale', 'stock', 'web').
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
        limits = f"kind={kind}, module={module}" if module else f"kind={kind}"
        lines = [f"# Search `{query}` in {db.label} ({limits}, {count})", ""]
        elsewhere = [] if rows or (kind == "all" and not module) else db.search(query, limit=6)
        if rows:
            lines.extend(map(_symbol_line, rows[:shown]))
            if len(rows) > shown:
                lines.append("- ... there are more. Add `kind` or `module`, or a longer part of the name.")
        elif elsewhere:
            lines.append(f"Nothing matches within these limits.{_unknown_module(db, module)} Without limits it finds:")
            lines.extend(map(_symbol_line, elsewhere[:5]))
            if len(elsewhere) > 5:
                lines.append("- ... there are more.")
            if db.coverage_note:
                lines.extend(["", db.coverage_note])
        else:
            hint = (
                f"No matches found.{_unknown_module(db, module)} Every word of the query has to be part of the name, "
                f"so try one word of it. `odoo_view('<model>', '{db.version}')` and `odoo_model` show what a model has."
            )
            if can_use("odoo_search_source", version):
                hint += " `odoo_search_source` searches the source files."
            lines.append(_not_found(db, hint))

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
            similar = ", ".join(f"`{s}`" for s in sug) or "none"
            return _not_found(db, f"Model `{model}` not found in {db.label}. Similar: {similar}")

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
            f"# Model `{info['name']}` ({db.label}, {info['model_type']})",
            f"- **Description**: {info['description'] or 'n/a'}",
            f"- **Modules ({len(info['source_modules'])})**: {first_few(info['source_modules'], 999 if detail == 'full' else 15)}",
        ]
        if info["inherit_chain"]:
            lines.append(f"- **Inherits**: {', '.join(info['inherit_chain'])}")
        if info["inherits_map"]:
            lines.append(f"- **Delegation (`_inherits`)**: {info['inherits_map']}")
        if info["constraints"]:
            lines.append(f"- **Constraints ({len(info['constraints'])})**:")
            for c in info["constraints"][:8] if short else info["constraints"]:
                lines.append(f"  - `{c['name']}` ({c['kind']}): `{c['definition']}` [{c['source_module']}]")
            if short and len(info["constraints"]) > 8:
                lines.append(f"  - ... ({len(info['constraints']) - 8} more: pass `detail='full'`)")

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
                definitions = info["field_stacks"][fname]
                if f["field_type"] == "Selection" and not any(definition["related"] for definition in definitions):
                    values = selection_values(definitions)
                    set_by = f"set by `{values}`" if values else "not known"
                    extra.append(f"selection={values if isinstance(values, list) else set_by}")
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

        # With detail='methods' nobody asked for fields, and the other way round.
        looked_at = {"fields": [fields_map], "methods": [methods_map]}.get(detail, [fields_map, methods_map])
        if flt and not any(looked_at):
            lines.extend(["", _not_found(db, f"Nothing on `{model}` matches `{flt}` in {db.label}.")])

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
            return _not_found(db, f"Method `{model}.{method}` not found in {db.label}.")

        head = [f"# Method Stack: `{model}.{method}` ({db.label}, {len(stack)} definition(s))"]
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
            f"# Resolved View `{resolved['xml_id']}` ({db.label})",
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
            if not xp_res["valid"] and db.coverage_note:
                lines.append(db.coverage_note)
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
            limit: Max rows per section (default 15, max 30).
        """
        shown = min(max(limit, 1), 30)
        try:
            db = reg.get_db(version)
            res = db.query_frontend(query, kind=kind, module=module, limit=shown + 1)
        except Exception as exc:
            return f"Error: {exc}"

        def component(c: dict[str, Any]) -> str:
            props, services, hooks = (
                json.loads(c[key] or "[]") for key in ("props_json", "services_json", "hooks_json")
            )
            return (
                f"- **`{c['name']}`** extends `{c['extends']}` | template=`{c['template'] or '-'}` "
                f"| props={props} | services={services} | hooks={hooks} (`{c['file_path']}:{c['line_no']}`)"
            )

        def template(t: dict[str, Any]) -> str:
            inherits = f" inherits `{t['t_inherit']}` ({t['t_inherit_mode']})" if t["t_inherit"] else ""
            return f"- **`{t['t_name']}`**{inherits} (`{t['file_path']}:{t['line_no']}`)"

        sections: dict[str, tuple[str, Callable[[dict[str, Any]], str]]] = {
            "components": ("OWL / JS Components", component),
            "registries": (
                "JS Registries",
                lambda r: (
                    f"- `registry.category('{r['category']}').add('{r['reg_key']}', {r['target_expr']})` "
                    f"[{r['source_module']}] (`{r['file_path']}:{r['line_no']}`)"
                ),
            ),
            "patches": (
                "JS Patches",
                lambda p: f"- `patch({p['target']}, ...)` [{p['source_module']}] (`{p['file_path']}:{p['line_no']}`)",
            ),
            "qweb_templates": ("Static QWeb XML Templates", template),
            "asset_bundles": (
                "Asset Bundles",
                lambda b: f"- `{b['bundle_name']}` [{b['source_module']}] ({b['op']}): `{b['pattern']}`",
            ),
        }
        lines = [f"# Frontend Query `{query}` ({db.label}, kind={kind})", ""]
        for key, (title, line) in sections.items():
            lines += listing(title, res.get(key) or [], shown, line, most=30)

        if not any(res.values()):
            hint = "No frontend matches found. Try a shorter part of the name."
            if can_use("odoo_search_source", version):
                hint += " `odoo_search_source` searches the source files."
            lines.append(_not_found(db, hint))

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

        head = [f"# Security Index for `{target}` ({db.label})"]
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
            lines.append(_not_found(db, f"No security records matched `{target}`."))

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
        """Query non-view Odoo plumbing: HTTP routes/controllers, ir.actions.*, ir.ui.menu, ir.cron, mail.template, QWeb reports, module manifests, and upgrade-util APIs. Of a single record all values are shown.

        Args:
            version: Odoo version ('18.0', '19.0', '20.0').
            kind: 'route', 'action_window', 'action_report', 'action_server', 'menu', 'cron', 'mail_template', 'sequence', 'module', 'upgrade_util', or 'all'.
            model: Optional target model filter (e.g. 'sale.order').
            module: Optional addon filter (e.g. 'mail', 'sale').
            query: Optional search keyword.
            limit: Max results (default 20, max 40).
        """
        try:
            db = reg.get_db(version)
            shown = min(max(limit, 1), 40)
            lines = [f"# {db.label} Artifacts (kind={kind})", ""]

            if kind == "module" and (module or query):
                m = db.get_module(module or query)
                if not m:
                    return _not_found(db, f"Module `{module or query}` not found in {db.label}.")
                lines.extend(
                    [
                        f"## Module `{m['name']}` ({m['edition']})",
                        f"- **Display Name**: {m['display_name']} | **Version**: `{m['version']}` | **Path**: `{m['rel_path']}`",
                        f"- **Depends**: {json.loads(m['depends_json'])}",
                        f"- **Data files**: {json.loads(m['data_json'])}",
                        f"- **Assets bundles**: {list(json.loads(m['assets_json']).keys())}",
                    ]
                )
            else:
                line: Callable[[dict[str, Any]], str]
                if kind == "route":
                    title, line = "HTTP Routes", _route_line
                    rows = db.query_routes(query=query, module=module, limit=shown + 1)
                elif kind == "upgrade_util":
                    title, line = "`odoo.upgrade.util` Functions", _upgrade_util_line
                    rows = db.query_upgrade_util(query=query, limit=shown + 1)
                else:
                    rows = db.query_artifacts(kind=kind, model=model, module=module, query=query, limit=shown + 1)
                    title, line = "Records", functools.partial(_record_line, whole=len(rows) == 1)
                hint = "Nothing found. Try a shorter `query`, or leave out `model` or `module`."
                nothing = [hint if kind == "upgrade_util" else _not_found(db, hint)]
                lines += listing(title, rows, shown, line, most=40) or nothing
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
        filter_text: str | None = None,
        part: int = 1,
    ) -> str:
        """Compare a model or a view between two Odoo versions (e.g. 18.0 -> 19.0 or 19.0 -> 20.0): whether it still exists, which fields and methods came and went, what changed about a field (type, linked model, compute, stored, required, readonly, values) and which method signatures changed. For a view: which named elements came and went.

        Args:
            target: Model name (e.g. 'sale.order.line', 'res.groups') or view xml_id (e.g. 'stock.view_picking_form').
            from_version: Source Odoo version ('18.0', '19.0').
            to_version: Target Odoo version ('19.0', '20.0').
            kind: 'auto', 'model', or 'view'.
            filter_text: Optional part of a field, method or element name, to see only those.
            part: A long answer comes in parts and says so. Pass 2 for the next part, and so on.
        """
        try:
            db_to = reg.get_db(to_version)
            head, body = compare_versions(reg.get_db(from_version), db_to, target.strip(), kind, filter_text or "")
        except Exception as exc:
            return f"Error: {exc}"
        gotchas = get_matching_gotchas(db_to.version, models=[target], query=target, limit=4)
        return in_parts(head, body, part, first_part_only=format_inline_gotchas(gotchas, db_to.version))

    @server.tool()
    def odoo_check_module(
        module_path: str,
        version: str,
        from_version: str | None = None,
    ) -> str:
        """Validate a custom Odoo module against the target version's snapshot: official view format (RelaxNG), the places view changes point at, field and model names in views, records and decorators, removed syntax and imports, files missing from the manifest, access rights, OWL/JS patch arity, N+1 loops, and migration idempotency.

        Always run this before finishing your edits to catch install/runtime errors early! Only the Odoo modules reachable
        through `depends` count as installed. CRITICAL means that Odoo refuses the module or ignores that part of it: fix it.
        A WARNING can also be something the check cannot see (Odoo Enterprise, another custom module, encrypted code,
        Studio fields): verify it, and do not remove working code because of it. Other custom modules are read when they
        stand in the same folder as this one.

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

        verdict = "PASS" if rep.critical_count == 0 else "FAIL"
        lines = [
            f"# Module Check: `{rep.module_name}` (Odoo {rep.target_version}) -> "
            f"**{verdict} ({rep.critical_count} critical, {rep.warning_count} warnings)**",
            f"Compared with {db.label}: {rep.views_checked} view(s), {rep.anchors_verified} change(s) to other views, "
            f"{rep.fields_verified} field name(s) in views, {rep.rng_validated} view(s) against Odoo's official format.",
        ]
        if rep.unseen_modules:
            names = ", ".join(f"`{name}`" for name in rep.unseen_modules)
            lines.append(f"Not checked: everything that comes from {names}, because this snapshot does not have it.")
        for module, files in rep.unreadable_files.items():
            more = f" and {len(files) - 5} more" if len(files) > 5 else ""
            lines.append(
                f"Not checked: what `{module}` defines in {', '.join(f'`{file}`' for file in files[:5])}{more}. This check "
                "cannot read that, because it is broken, encrypted, compiled or not there. Odoo cannot load a broken or "
                "missing file either."
            )
        lines.append("")
        if not rep.findings:
            lines.append("No problems found by these checks. An install on a test database is still the final proof.")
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
