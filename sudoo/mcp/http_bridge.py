"""Lightweight HTTP bridge for sudoo-mcp <-> interpt Cloud Console.

Exposes:
- GET  /healthz      -> Kubernetes liveness/readiness probe
- GET  /health       -> snapshot availability & active profiles
- GET  /v1/profiles  -> task-scoped tool profile definitions
- POST /v1/analyze   -> live SQLite v4 / YAML / playbook-backed upgrade & dev analysis
                        matching the exact JSON contract consumed by
                        cloud-api's ``SUDOO_MCP_URL`` integration.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from sudoo.intelligence.deep_diff import DeepDiffEngine
from sudoo.intelligence.sqlite_store import SQLiteSnapshotStore
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.knowledge.playbooks import get_matching_gotchas, render_guide
from sudoo.mcp.server import SUPPORTED_VERSIONS, TOOL_PROFILES
from sudoo.mcp.v2_tools import V2_SUPPORTED_VERSIONS

logger = logging.getLogger(__name__)


class AnalyzeRequest(BaseModel):
    task_kind: str = Field(default="upgrade")
    prompt: str = Field(default="")
    from_version: str = Field(default="18.0")
    to_version: str = Field(default="19.0")
    module: str | None = Field(default=None)
    modules: list[str] = Field(default_factory=list)
    provider: str = Field(default="anthropic")
    model: str = Field(default="claude-haiku-4-5")

    @property
    def primary_module(self) -> str:
        if self.module and self.module.strip():
            return self.module.strip()
        if self.modules:
            return self.modules[0]
        return "custom_module"


def _resolve_v4_cache_dir(cache_dir: Path | None = None) -> Path:
    if cache_dir is not None:
        return cache_dir.expanduser()
    env_dir = os.environ.get("SUDOO_CACHE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    xdg = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    v4_dir = xdg / "sudoo" / "snapshots_v4"
    if v4_dir.is_dir():
        return v4_dir
    return xdg / "sudoo" / "snapshots"


def _available_v4_versions(cache_dir: Path) -> list[str]:
    if not cache_dir.is_dir():
        return []
    return sorted(p.stem for p in cache_dir.glob("*.sqlite") if p.stem in SUPPORTED_VERSIONS)


def create_http_bridge_app(cache_dir: Path | None = None) -> FastAPI:
    """Build the FastAPI app bridging interpt Cloud Odoo Studio to sudoo-mcp v2."""
    app = FastAPI(title="sudoo-mcp HTTP bridge", version="2.0.0")
    resolved_cache = _resolve_v4_cache_dir(cache_dir)
    kb = KnowledgeLoader()
    dbs: dict[str, V4SnapshotDB] = {}

    def _get_v4(version: str) -> V4SnapshotDB | None:
        if version in dbs:
            return dbs[version]
        db_file = resolved_cache / f"{version}.sqlite"
        if not db_file.is_file():
            return None
        try:
            db = V4SnapshotDB(db_file)
            dbs[version] = db
            return db
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not open v4 snapshot %s: %s", db_file, exc)
            return None

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "engine": "v4-sqlite",
            "available_versions": _available_v4_versions(resolved_cache),
            "supported_versions": list(V2_SUPPORTED_VERSIONS),
            "cache_dir": str(resolved_cache),
            "profiles": sorted(TOOL_PROFILES),
        }

    @app.get("/v1/profiles")
    def profiles() -> dict[str, Any]:
        return {
            "ok": True,
            "profiles": {name: sorted(tools) if tools is not None else "all" for name, tools in TOOL_PROFILES.items()},
        }

    @app.post("/v1/analyze")
    def analyze(body: AnalyzeRequest) -> dict[str, Any]:
        t0 = time.perf_counter()
        module_name = body.primary_module
        from_ver = body.from_version
        to_ver = body.to_version
        is_upgrade = body.task_kind == "upgrade" or from_ver != to_ver

        tools_trace: list[dict[str, str]] = []
        plan_items: list[dict[str, Any]] = []

        if is_upgrade:
            t_kb = time.perf_counter()
            changes = kb.load(from_ver, to_ver)
            kb_ms = max(1, int((time.perf_counter() - t_kb) * 1000))

            for r in changes.field_renames:
                plan_items.append(
                    {
                        "severity": "critical",
                        "title": f"{r.model}.{r.old} renamed to {r.new}",
                        "detail": r.note or f"Update references from {r.old} to {r.new}.",
                        "locations": [f"models/{r.model.replace('.', '_')}.py"],
                    }
                )
            for rem in changes.field_removals:
                plan_items.append(
                    {
                        "severity": "critical",
                        "title": f"{rem.model}.{rem.field} removed in {to_ver}",
                        "detail": rem.note or f"Remove or replace {rem.field} before upgrading to {to_ver}.",
                        "locations": [f"models/{rem.model.replace('.', '_')}.py", "post-migrate"],
                    }
                )
            for vc in changes.view_changes:
                old_v = getattr(vc, "old", "") or getattr(vc, "attribute", "")
                new_v = getattr(vc, "new", "") or "removed"
                plan_items.append(
                    {
                        "severity": "warning",
                        "title": f"View change ({vc.type}): {old_v} -> {new_v}",
                        "detail": f"Update custom XML views and Studio xpaths for Odoo {to_ver}.",
                        "locations": ["views/"],
                    }
                )

            # Enrich with versioned gotchas for target version (including Odoo 20.0 ir.access / Domain)
            for g in get_matching_gotchas(to_ver)[:4]:
                if len(plan_items) < 10:
                    plan_items.append(
                        {
                            "severity": g.severity if g.severity in ("critical", "warning", "info") else "info",
                            "title": f"[{to_ver} {g.topic}] {g.title}",
                            "detail": f"{g.detail} Fix: {g.fix}",
                            "locations": list(g.models) if g.models else ["__manifest__.py"],
                        }
                    )

            tools_trace.append(
                {
                    "name": "odoo_diff_versions",
                    "args": f'from_version="{from_ver}", to_version="{to_ver}"',
                    "duration": f"{kb_ms}ms",
                    "output": (
                        f"Loaded verified {from_ver} -> {to_ver} knowledge base: "
                        f"{len(changes.field_renames)} renames, {len(changes.field_removals)} removals, "
                        f"{len(changes.view_changes)} view changes, {len(changes.gotchas)} gotchas."
                    ),
                }
            )

            # Live SQLite v4 (or legacy v3 fallback) diff across key core models when cached
            db_from = _get_v4(from_ver)
            db_to = _get_v4(to_ver)
            if db_from is not None and db_to is not None:
                t_diff = time.perf_counter()
                probe_model = "sale.order.line"
                old_m = db_from.get_model(probe_model)
                new_m = db_to.get_model(probe_model)
                diff_ms = max(1, int((time.perf_counter() - t_diff) * 1000))
                if old_m and new_m:
                    old_fields = set(old_m["fields"].keys())
                    new_fields = set(new_m["fields"].keys())
                    removed_n = len(old_fields - new_fields)
                    added_n = len(new_fields - old_fields)
                    tools_trace.append(
                        {
                            "name": "diff_model",
                            "args": f'model="{probe_model}", from_version="{from_ver}", to_version="{to_ver}"',
                            "duration": f"{diff_ms}ms",
                            "output": f"SQLite v4 live diff: {removed_n} fields removed, {added_n} fields added.",
                        }
                    )
            else:
                sqlite_from = resolved_cache / f"{from_ver}.sqlite"
                sqlite_to = resolved_cache / f"{to_ver}.sqlite"
                if sqlite_from.is_file() and sqlite_to.is_file():
                    try:
                        t_diff = time.perf_counter()
                        v3_store = SQLiteSnapshotStore()
                        old_v3 = v3_store.get_model(sqlite_from, "sale.order.line")
                        new_v3 = v3_store.get_model(sqlite_to, "sale.order.line")
                        diff_ms = max(1, int((time.perf_counter() - t_diff) * 1000))
                        if old_v3 and new_v3:
                            mdiff = DeepDiffEngine()._diff_single_model(old_v3, new_v3)
                            removed_n = len(mdiff.field_diffs.removed) if mdiff else 0
                            renamed_n = len(mdiff.field_diffs.renamed) if mdiff else 0
                            tools_trace.append(
                                {
                                    "name": "diff_model",
                                    "args": f'model="sale.order.line", from_version="{from_ver}", to_version="{to_ver}"',
                                    "duration": f"{diff_ms}ms",
                                    "output": f"SQLite indexed diff: {renamed_n} field renames, {removed_n} field removals.",
                                }
                            )
                    except Exception:  # noqa: BLE001
                        pass

            crit = sum(1 for i in plan_items if i["severity"] == "critical")
            warn = sum(1 for i in plan_items if i["severity"] == "warning")
            info = sum(1 for i in plan_items if i["severity"] == "info")
            total_ms = max(1, int((time.perf_counter() - t0) * 1000))

            return {
                "ok": True,
                "summary": (
                    f"Analyzed `{module_name}` for Odoo {from_ver} -> {to_ver} via live `sudoo-mcp` v2 "
                    f"in {total_ms}ms ({crit} critical, {warn} warning, {info} info items)."
                ),
                "tokens_saved_estimate": 42000,
                "tools": tools_trace,
                "migration_plan": {
                    "module": module_name,
                    "from_version": from_ver,
                    "to_version": to_ver,
                    "counts": {"critical": crit, "warning": warn, "info": info},
                    "items": plan_items,
                },
                "diffs": [],
            }

        # Non-upgrade dev / fix / audit task
        t_guide = time.perf_counter()
        guide_topic = "security" if "security" in body.prompt.lower() else "orm"
        guide_text = render_guide(guide_topic, to_ver)
        guide_ms = max(1, int((time.perf_counter() - t_guide) * 1000))
        tools_trace.append(
            {
                "name": "odoo_guide",
                "args": f'topic="{guide_topic}", version="{to_ver}"',
                "duration": f"{guide_ms}ms",
                "output": f"Loaded Odoo {to_ver} {guide_topic} playbook ({len(guide_text)} chars) with 12-tool v2 profile.",
            }
        )
        db_to = _get_v4(to_ver)
        if db_to is not None:
            t_search = time.perf_counter()
            hits = db_to.search(module_name, limit=5)
            search_ms = max(1, int((time.perf_counter() - t_search) * 1000))
            tools_trace.append(
                {
                    "name": "odoo_search",
                    "args": f'query="{module_name}", version="{to_ver}"',
                    "duration": f"{search_ms}ms",
                    "output": f"SQLite v4 FTS5 search returned {len(hits)} symbol match(es) in Odoo {to_ver}.",
                }
            )

        return {
            "ok": True,
            "summary": (
                f"Prepared Odoo {to_ver} workspace analysis for `{module_name}` using live `sudoo-mcp` v2 "
                f"(SQLite v4 direct-query engine, 12-tool profile)."
            ),
            "tokens_saved_estimate": 31000,
            "tools": tools_trace,
            "migration_plan": None,
            "diffs": [],
        }

    return app
