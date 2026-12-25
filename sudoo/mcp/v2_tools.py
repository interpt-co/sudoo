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
import subprocess
import threading
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from sudoo.intelligence.snapshot_downloader import download_v4_snapshot, is_auto_download_enabled
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.v4_validator import check_custom_module
from sudoo.knowledge.playbooks import format_inline_gotchas, get_matching_gotchas, render_guide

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
            raise FileNotFoundError("ODOO_SOURCE_PATH is not configured or does not exist.")
        vdir = src / v
        if not vdir.is_dir():
            raise FileNotFoundError(f"Odoo {v} source directory not found at {vdir}")
        return vdir


_V4_REG = V4Registry()


def _not_found(db: V4SnapshotDB, text: str) -> str:
    """A "not found" answer, with what this snapshot does not cover: missing there is not missing in Odoo."""
    return f"{text}\n\n{db.coverage_note}" if db.coverage_note else text


def _view_diff(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Which fields a screen lost and got between two versions."""
    before, after = (set(re.findall(r'<field[^>]+name=["\']([^"\']+)["\']', view["arch"])) for view in (old, new))
    return [
        f"- **Removed fields in view**: {sorted(before - after) or 'none'}",
        f"- **Added fields in view**: {sorted(after - before) or 'none'}",
        f"- **Inheritance count**: {len(old['chain'])} -> {len(new['chain'])}",
    ]


def _model_diff(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Which fields and methods a model lost, got and changed between two versions."""

    def compare(part: str, detail: str) -> tuple[list[str], list[str], list[tuple[str, str, str]]]:
        before, after = old[part], new[part]
        both = ((name, before[name][detail], after[name][detail]) for name in sorted(before.keys() & after.keys()))
        return (
            sorted(before.keys() - after.keys()),
            sorted(after.keys() - before.keys()),
            [x for x in both if x[1] != x[2]],
        )

    def listed(title: str, names: list[str], limit: int) -> list[str]:
        return [f"- **{title}**: {', '.join(f'`{name}`' for name in names[:limit])}"] if names else []

    removed, added, changed = compare("fields", "field_type")
    lines = [f"## Fields ({len(removed)} removed, {len(added)} added, {len(changed)} type-changed)"]
    lines += [*listed("Removed", removed, 40), *listed("Added", added, 40)]
    if changed:
        lines.append(f"- **Type changed**: {', '.join(f'{name}: {a} -> {b}' for name, a, b in changed[:20])}")

    removed, added, changed = compare("methods", "signature")
    lines += ["", f"## Methods ({len(removed)} removed, {len(added)} added, {len(changed)} signature-changed)"]
    lines += [*listed("Removed", removed, 30), *listed("Added", added, 30)]
    lines += [f"- Signature changed: `{name}`: `{a}` -> `{b}`" for name, a, b in changed[:15]]
    return lines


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
    lines.extend(f"- **{kind}**: {', '.join(ids[:8])}" for kind, ids in by_type.items())
    return _not_found(db, "\n".join(lines))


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


def register_v2_tools(server: FastMCP, registry: V4Registry | None = None) -> None:
    """Register the 12 streamlined Sudoo MCP v2 tools on `server`.

    ``registry`` defaults to the process-wide ``_V4_REG``; the HTTP bridge passes its own so
    tools read snapshots from the bridge's cache directory.
    """
    reg = registry or _V4_REG

    @server.tool()
    def odoo_search(
        query: str,
        version: str,
        kind: str = "all",
        module: str | None = None,
        limit: int = 15,
    ) -> str:
        """Fast full-text search across an Odoo version's models, fields, methods, views, OWL components, JS registries, security groups, routes, actions, crons, reports, and upgrade-util.

        Args:
            query: Symbol, field, method, xml_id, or keyword (e.g. 'tax_ids', 'view_picking_form', 'systray', 'res.groups').
            version: Odoo version ('18.0', '19.0', '20.0').
            kind: Filter kind: all, model, field, method, view, owl_component, js_registry, security_group, route, action_window, action_report, menu, cron, mail_template, upgrade_util.
            module: Optional addon module filter (e.g. 'sale', 'stock', 'web').
            limit: Max results (default 15, max 40).
        """
        try:
            db = reg.get_db(version)
            rows = db.search(query, kind=kind, module=module, limit=min(max(limit, 1), 40))
        except Exception as exc:
            return f"Error: {exc}"

        lines = [f"# Search `{query}` in {db.label} (kind={kind}, {len(rows)} hits)", ""]
        if not rows:
            lines.append(_not_found(db, "No matches found. Try broader tokens or `odoo_search_source`."))
        else:
            for r in rows:
                loc = f" (`{r['file_path']}`)" if r.get("file_path") else ""
                owner = f" on `{r['owner']}`" if r.get("owner") else ""
                summary = f" - {r['summary']}" if r.get("summary") else ""
                lines.append(f"- **[{r['kind']}]** `{r['symbol']}`{owner} [{r['source_module']}]{summary}{loc}")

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
    ) -> str:
        """Inspect an Odoo model with per-module provenance, fields, methods, constraints, and security rules.

        Args:
            model: Technical model name (e.g. 'sale.order.line', 'stock.picking', 'res.groups').
            version: Odoo version ('18.0', '19.0', '20.0').
            detail: 'summary' (compact overview, default), 'fields', 'methods', 'security', or 'full'.
            filter_text: Optional substring filter for field or method names (e.g. 'tax', 'uom', 'move').
            installed_modules: Optional list of installed modules to scope provenance.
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
            f"- **Modules ({len(info['source_modules'])})**: {', '.join(info['source_modules'][:15])}",
        ]
        if info["inherit_chain"]:
            lines.append(f"- **Inherits**: {', '.join(info['inherit_chain'])}")
        if info["inherits_map"]:
            lines.append(f"- **Delegation (`_inherits`)**: {info['inherits_map']}")
        if info["constraints"]:
            lines.append(f"- **Constraints ({len(info['constraints'])})**:")
            for c in info["constraints"][:8]:
                lines.append(f"  - `{c['name']}` ({c['kind']}): `{c['definition']}` [{c['source_module']}]")

        sec = db.query_security(model, installed=inst)
        lines.append(
            f"- **Totals**: {len(info['fields'])} fields, {len(info['methods'])} methods, "
            f"{len(sec['acls'])} ACLs, {len(sec['rules'])} record rules"
        )

        if detail in ("summary", "fields", "full"):
            limit_f = 35 if detail == "summary" and not flt else 150
            lines.extend(["", f"## Fields ({len(fields_map)} shown)"])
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
                    extra.append(f"selection={sel[:6]}")
                ex_str = f" ({', '.join(extra)})" if extra else ""
                lines.append(f"- `{fname}`: **{f['field_type']}**{ex_str} [{f['source_module']}]")
            if len(fields_map) > limit_f:
                lines.append(f"- ... ({len(fields_map) - limit_f} more; pass `detail='fields'` or `filter_text=...`)")

        if detail in ("summary", "methods", "full"):
            limit_m = 25 if detail == "summary" and not flt else 120
            pub_first = sorted(methods_map.keys(), key=lambda m: (m.startswith("_"), m))
            lines.extend(["", f"## Methods ({len(methods_map)} shown)"])
            for mname in pub_first[:limit_m]:
                m = methods_map[mname]
                stack = info["method_stacks"].get(mname, [m["source_module"]])
                chain_str = " -> ".join(stack[:5])
                lines.append(f"- `{mname}{m['signature']}` [{chain_str}] (`{m['file_path']}:{m['line_no']}`)")
            if len(methods_map) > limit_m:
                lines.append(f"- ... ({len(methods_map) - limit_m} more; pass `detail='methods'` or `filter_text=...`)")

        # With detail='methods' nobody asked for fields, and the other way round.
        looked_at = {"fields": [fields_map], "methods": [methods_map]}.get(detail, [fields_map, methods_map])
        if flt and not any(looked_at):
            lines.extend(["", _not_found(db, f"Nothing on `{model}` matches `{flt}` in {db.label}.")])

        if detail in ("security", "full"):
            lines.extend(["", f"## Security ({len(sec['acls'])} ACLs, {len(sec['rules'])} rules)"])
            for a in sec["acls"][:15]:
                perms = "".join(
                    c
                    for c, flag in (
                        ("R", a["perm_read"]),
                        ("W", a["perm_write"]),
                        ("C", a["perm_create"]),
                        ("U", a["perm_unlink"]),
                    )
                    if flag
                )
                lines.append(f"- ACL `{a['xml_id']}`: group=`{a['group_xml_id'] or 'ALL'}` perms=`{perms or '-'}`")
            for r in sec["rules"][:10]:
                scope = "GLOBAL" if r["is_global"] else f"groups={r['groups_json']}"
                lines.append(f"- Rule `{r['xml_id']}` ({scope}): `{r['domain_force']}`")

        gotchas = get_matching_gotchas(db.version, models=[model], topics=["orm"], query=filter_text or "", limit=3)
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

    @server.tool()
    def odoo_method(
        model: str,
        method: str,
        version: str,
        include_source: bool = True,
        installed_modules: list[str] | None = None,
    ) -> str:
        """Trace a method's exact per-module override chain (in topological load order) with signatures, decorators, file:line, and source code.

        Args:
            model: Technical model name (e.g. 'sale.order').
            method: Method name (e.g. 'action_confirm', '_compute_amount', 'create').
            version: Odoo version ('18.0', '19.0', '20.0').
            include_source: Include Python source code snippets for each override (default True).
            installed_modules: Optional installed modules filter.
        """
        try:
            db = reg.get_db(version)
            inst = db.expand_installed_modules(installed_modules)
            stack = db.get_method_stack(model, method, installed=inst)
        except Exception as exc:
            return f"Error: {exc}"

        if not stack:
            return _not_found(db, f"Method `{model}.{method}` not found in {db.label}.")

        lines = [f"# Method Stack: `{model}.{method}` ({db.label}, {len(stack)} definition(s))", ""]
        for idx, entry in enumerate(stack, 1):
            mixin_tag = f" (via mixin `{entry['from_mixin']}`)" if entry.get("from_mixin") else ""
            decs = json.loads(entry.get("decorators_json") or "[]")
            dec_str = " ".join(f"@{d}" for d in decs) if decs else "(no decorators)"
            super_tag = "calls super()" if entry["calls_super"] else "NO super()"
            lines.append(f"## {idx}. `{entry['source_module']}`{mixin_tag} - `{entry['file_path']}:{entry['line_no']}`")
            lines.append(f"- Signature: `def {method}{entry['signature']}` | {dec_str} | {super_tag}")
            if include_source and entry.get("source"):
                src = entry["source"]
                if len(src) > 2500:
                    src = src[:2500] + "\n# ... (use odoo_read_source for complete body)"
                lines.extend(["```python", src, "```"])
            lines.append("")

        gotchas = get_matching_gotchas(db.version, models=[model], query=method, limit=2)
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

    @server.tool()
    def odoo_view(
        target: str,
        version: str,
        view_type: str | None = None,
        xpath: str | None = None,
        installed_modules: list[str] | None = None,
    ) -> str:
        """Resolve an Odoo XML view (by xml_id or model name + view_type) with inheritance applied, and optionally live-test an XPath expression against it.

        Args:
            target: View xml_id (e.g. 'stock.view_picking_form', 'sale.view_order_form') OR model name (e.g. 'stock.picking').
            version: Odoo version ('18.0', '19.0', '20.0').
            view_type: Optional view type when target is a model name ('form', 'list', 'kanban', 'search'). 'list' and 'tree' mean the same in every version.
            xpath: Optional XPath expression to live-test against the resolved arch before writing XML!
            installed_modules: Optional installed modules filter.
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
            + ", ".join(f"`{c['xml_id']}` [{c['source_module']}]" for c in resolved["chain"][:12]),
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

        arch = resolved["arch"]
        if len(arch) > 7500:
            arch = (
                arch[:7500] + "\n<!-- ... truncated; pass xpath='...' to test exact anchors or use odoo_read_source -->"
            )
        lines.extend(["", "## Resolved Arch", "```xml", arch, "```"])

        gotchas = get_matching_gotchas(
            db.version, models=[resolved["model"]], topics=["views"], query=xpath or target, limit=3
        )
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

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

        lines = [f"# Frontend Query `{query}` ({db.label}, kind={kind})", ""]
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
            lines.append(_not_found(db, "No frontend matches found. Try broader keywords or `odoo_search_source`."))

        gotchas = get_matching_gotchas(db.version, topics=["owl", "assets"], query=query, limit=3)
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

    @server.tool()
    def odoo_security(
        target: str,
        version: str,
        installed_modules: list[str] | None = None,
    ) -> str:
        """Inspect ir.model.access.csv ACLs, ir.rule record rules (domains & multi-company rules), res.groups hierarchy, and res.groups.privilege (19.0+/20.0+).

        Args:
            target: Model name (e.g. 'sale.order'), group xml_id (e.g. 'stock.group_stock_user'), or module name (e.g. 'project').
            version: Odoo version ('18.0', '19.0', '20.0').
            installed_modules: Optional installed modules filter.
        """
        try:
            db = reg.get_db(version)
            inst = db.expand_installed_modules(installed_modules)
            sec = db.query_security(target, installed=inst)
        except Exception as exc:
            return f"Error: {exc}"

        lines = [f"# Security Index for `{target}` ({db.label})", ""]
        if sec["privileges"]:
            lines.append(f"## Group Privileges (`res.groups.privilege`, {len(sec['privileges'])})")
            for p in sec["privileges"][:15]:
                lines.append(
                    f"- `{p['xml_id']}`: **{p['name']}** | category=`{p['category_xml_id']}` [{p['source_module']}]"
                )
            lines.append("")

        if sec["groups"]:
            lines.append(f"## Groups (`res.groups`, {len(sec['groups'])})")
            for g in sec["groups"][:20]:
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
            for a in sec["acls"][:25]:
                perms = "".join(
                    c
                    for c, flag in (
                        ("R", a["perm_read"]),
                        ("W", a["perm_write"]),
                        ("C", a["perm_create"]),
                        ("U", a["perm_unlink"]),
                    )
                    if flag
                )
                lines.append(
                    f"- `{a['xml_id']}`: model=`{a['model_name']}` group=`{a['group_xml_id'] or 'ALL'}` perms=`{perms or '-'}`"
                )
            lines.append("")

        if sec["rules"]:
            lines.append(f"## Record Rules (`ir.rule`, {len(sec['rules'])})")
            for r in sec["rules"][:20]:
                scope = "GLOBAL" if r["is_global"] else f"groups={r['groups_json']}"
                lines.append(
                    f"- `{r['xml_id']}` on `{r['model_name']}` ({scope}): `{r['domain_force']}` (`{r['file_path']}`)"
                )
            lines.append("")

        if not any(sec.values()):
            lines.append(_not_found(db, f"No security records matched `{target}`."))

        gotchas = get_matching_gotchas(
            db.version, models=[target, "res.groups", "ir.rule"], topics=["security"], limit=3
        )
        if gotchas:
            lines.append(format_inline_gotchas(gotchas, db.version))
        return "\n".join(lines)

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
                        f"- **Data files**: {json.loads(m['data_json'])[:25]}",
                        f"- **Assets bundles**: {list(json.loads(m['assets_json']).keys())}",
                    ]
                )
            elif kind == "route":
                routes = db.query_routes(query=query, module=module, limit=cap)
                lines.append(f"## HTTP Routes ({len(routes)})")
                if not routes:
                    lines.append(_not_found(db, "No routes matched."))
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
                if not arts:
                    lines.append(_not_found(db, "No records matched."))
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

        lines = [f"# Diff `{target}`: {db_from.label} -> {db_to.label}", ""]

        is_view = kind == "view" or (
            kind == "auto" and db_from.get_model(target) is None and db_to.get_model(target) is None
        )
        old, new = (db.resolve_view(target) if is_view else db.get_model(target) for db in (db_from, db_to))
        if not old and not new:
            return _not_found(db_to, f"Neither model nor view `{target}` found in {db_from.label} or {db_to.label}.")
        if old and new:
            lines.extend(_view_diff(old, new) if is_view else _model_diff(old, new))
        else:
            there, missing = (db_from, db_to) if old else (db_to, db_from)
            text = f"`{target}` is in {there.label}, but not in {missing.label}, so there is nothing to compare."
            lines.append(_not_found(missing, text))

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
        """Validate a custom Odoo module against the target version's snapshot: official view format (RelaxNG), the places view changes point at, field and model names in views, records and decorators, removed syntax and imports, files missing from the manifest, access rights, OWL/JS patch arity, N+1 loops, and migration idempotency.

        Always run this before finishing your edits to catch install/runtime errors early! Only the Odoo modules reachable
        through `depends` count as installed. CRITICAL means that Odoo refuses the module or ignores that part of it: fix it.
        A WARNING can also be something the check cannot see (Odoo Enterprise, another custom module, Studio fields):
        verify it, and do not remove working code because of it. Other custom modules are read when they stand in the
        same folder as this one.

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
            vdir = reg.get_version_source_dir(version)
            target = (vdir / path.lstrip("/")).resolve()
            if not str(target).startswith(str(vdir.resolve())):
                return "Error: Path escapes Odoo source root."
            if not target.is_file():
                return f"Error: File not found: {path} (in Odoo {version})"
            s = max(1, int(start_line))
            e = min(s + 199, max(s, int(end_line)))
            all_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            snippet = all_lines[s - 1 : e]
            numbered = "\n".join(f"{i}: {ln}" for i, ln in enumerate(snippet, start=s))
            return f"# `{path}` (Odoo {version}, lines {s}-{min(e, len(all_lines))} of {len(all_lines)})\n```\n{numbered}\n```"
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
        """Escape hatch: fast regex search scoped inside Odoo source when structured tools do not cover an obscure detail.

        Args:
            version: Odoo version ('18.0', '19.0', '20.0').
            pattern: Regex or literal search pattern.
            scope: Optional relative subdirectory (e.g. 'odoo/addons/stock', 'odoo/odoo/orm').
            file_glob: Optional filename glob (e.g. '*.py', '*.js', '*.xml').
            limit: Max matching lines (default 25, max 60).
        """
        try:
            vdir = reg.get_version_source_dir(version)
            search_root = (vdir / scope.lstrip("/")).resolve() if scope else vdir
            if not str(search_root).startswith(str(vdir.resolve())) or not search_root.exists():
                return f"Error: Invalid scope '{scope}'"

            cap = min(max(limit, 1), 60)
            cmd = ["rg", "-n", "--no-heading", "-m", "3", pattern, str(search_root)]
            if file_glob:
                cmd.extend(["-g", file_glob])
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()][:cap]
            if not out_lines:
                return f"No source matches for `{pattern}` in Odoo {version} (scope=`{scope or '/'}`)."
            prefix = str(vdir.resolve()) + "/"
            cleaned = [ln.replace(prefix, "")[:220] for ln in out_lines]
            return (
                f"# Source Search `{pattern}` in Odoo {version} ({len(cleaned)} hit(s))\n```\n"
                + "\n".join(cleaned)
                + "\n```"
            )
        except FileNotFoundError:
            return "Error: `rg` (ripgrep) not installed on host."
        except Exception as exc:
            return f"Error: {exc}"
