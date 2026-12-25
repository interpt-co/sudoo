"""Lightweight HTTP bridge to the lookups and the module check of sudoo.

Exposes:
- GET  /healthz      -> Kubernetes liveness/readiness probe
- GET  /health       -> snapshot availability & active profiles
- GET  /v1/profiles  -> task-scoped tool profile definitions
- GET  /v1/tools     -> definitions (name, description, JSON input schema) of the
                        read-only v2 intelligence tools exposed over HTTP.
- POST /v1/tool/{n}  -> run one of those tools with a JSON object of arguments
                        (bare, or wrapped as ``{"arguments": {...}}``) and return
                        ``{"ok": true, "result": "<markdown>"}``. Lets cloud-api's
                        remote MCP server proxy the odoo_* lookups.
- POST /v1/check     -> run the module check on the files in the request. The bridge
                        serves callers on other machines, so it never takes a folder.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from sudoo.knowledge.rules import _ver_num
from sudoo.mcp.check_process import TooMuch, check_apart
from sudoo.mcp.sent_modules import RefusedFiles
from sudoo.mcp.server import TOOL_PROFILES
from sudoo.mcp.v2_tools import _V4_REG, V2_SUPPORTED_VERSIONS, V4Registry, register_v2_tools
from sudoo.utils.local_data import snapshot_folder

logger = logging.getLogger(__name__)

# Read-only v2 tools that only touch the SQLite snapshots and bundled playbooks.
# odoo_read_source, odoo_search_source and odoo_check_module read the host filesystem and stay MCP-only.
# The check has its own endpoint here, which takes the files themselves.
BRIDGE_TOOL_NAMES: tuple[str, ...] = (
    "odoo_search",
    "odoo_model",
    "odoo_method",
    "odoo_view",
    "odoo_frontend",
    "odoo_security",
    "odoo_artifacts",
    "odoo_guide",
    "odoo_diff",
)


# A request with the files of a repository takes memory and keeps a processor busy, so only a few are read at once.
# Everything else is small and never waits. Waiting and checking together end before a caller gives up: an
# assistant waits about a minute for a tool.
MAX_BODY = 12_000_000
FILES_AT_ONCE = 2
WAIT_FOR_A_TURN_S = 8.0


class _Refused(Exception):
    """An answer other than the one that was asked for: the status, a word for programs and a sentence."""

    def __init__(self, status: int, code: str, error: str) -> None:
        super().__init__(error)
        self.status, self.content = status, {"ok": False, "error": error, "code": code}


class CheckRequest(BaseModel):
    version: str
    # The version the modules run on now. Then the answer is what the step to `version` breaks.
    from_version: str | None = None
    modules: list[str] = Field(default_factory=list)  # the ones to report on, all when it is empty
    files: dict[str, str]


def _refusal(tool_name: str, schema: dict[str, Any], exc: ValidationError) -> dict[str, Any]:
    """Tell a caller which arguments are missing or wrong, and which ones the tool takes."""
    required = schema.get("required", [])
    missing = [str(e["loc"][0]) for e in exc.errors() if e["type"] == "missing"]
    wrong = [f"{e['loc'][0]}: {e['msg']}" for e in exc.errors() if e["type"] != "missing" and e["loc"]]
    problems = [f"{tool_name} needs {', '.join(missing)}."] if missing else []
    problems += [f"{text}." for text in wrong]
    takes = ", ".join(f"{name} (required)" if name in required else name for name in schema.get("properties", {}))
    return {
        "ok": False,
        "error": f"{' '.join(problems)} It takes: {takes}.",
        "code": "invalid_arguments",
        "missing": missing,
    }


def _available_v4_versions(cache_dir: Path) -> list[str]:
    if not cache_dir.is_dir():
        return []
    return sorted(p.stem for p in cache_dir.glob("*.sqlite") if p.stem in V2_SUPPORTED_VERSIONS)


def create_http_bridge_app(cache_dir: Path | None = None) -> FastAPI:
    """Build the FastAPI app bridging interpt Cloud Odoo Studio to sudoo-mcp v2."""
    app = FastAPI(title="sudoo-mcp HTTP bridge", version="2.0.0")
    resolved_cache = cache_dir.expanduser() if cache_dir else snapshot_folder()

    # Private tool server: same v2 tool code as the MCP server, bound to the bridge's snapshot cache.
    tool_registry = _V4_REG if cache_dir is None else V4Registry(cache_dir=resolved_cache)
    tool_server = FastMCP("sudoo-http-bridge")
    register_v2_tools(tool_server, registry=tool_registry, reads_source=False)
    bridge_tools = {name: tool_server._tool_manager.get_tool(name) for name in BRIDGE_TOOL_NAMES}

    app.state.turns = asyncio.Semaphore(FILES_AT_ONCE)

    @app.exception_handler(_Refused)
    async def refused(_request: Request, exc: _Refused) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.content)

    @asynccontextmanager
    async def turn() -> AsyncIterator[None]:
        try:
            await asyncio.wait_for(app.state.turns.acquire(), WAIT_FOR_A_TURN_S)
        except asyncio.TimeoutError:
            raise _Refused(503, "busy", "Other checks are running right now.") from None
        try:
            yield
        finally:
            app.state.turns.release()

    def snapshot(version: str) -> Path:
        """The data of a version for the process that checks modules."""
        there = _available_v4_versions(resolved_cache)
        if version not in there:
            error = f"There is no data for Odoo {version} here. Versions: {', '.join(there) or 'none'}."
            raise _Refused(404, "unknown_version", error)
        return resolved_cache / f"{version}.sqlite"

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

    @app.get("/v1/tools")
    def list_tools() -> dict[str, Any]:
        return {
            "ok": True,
            "tools": [
                {"name": name, "description": tool.description, "inputSchema": tool.parameters}
                for name, tool in bridge_tools.items()
                if tool is not None
            ],
        }

    @app.post("/v1/tool/{tool_name}", response_model=None)
    async def run_tool(tool_name: str, payload: dict[str, Any] = Body(default_factory=dict)) -> Any:
        tool = bridge_tools.get(tool_name)
        if tool is None:
            return JSONResponse(
                status_code=404,
                content={
                    "ok": False,
                    "error": f"Unknown or non-bridged tool: {tool_name}",
                    "tools": list(bridge_tools),
                },
            )
        args = payload.get("arguments") if set(payload) == {"arguments"} else payload
        if not isinstance(args, dict):
            return JSONResponse(status_code=422, content={"ok": False, "error": "arguments must be a JSON object"})
        try:
            validated = tool.fn_metadata.arg_model.model_validate(args)
        except ValidationError as exc:
            return JSONResponse(status_code=422, content=_refusal(tool_name, tool.parameters, exc))
        t0 = time.perf_counter()
        try:
            result = await run_in_threadpool(tool.fn, **validated.model_dump_one_level())
        except Exception as exc:  # noqa: BLE001
            logger.exception("Bridge tool %s failed", tool_name)
            return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})
        elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
        text = result if isinstance(result, str) else str(result)
        if text.startswith("Error"):
            return {"ok": False, "tool": tool_name, "error": text, "elapsed_ms": elapsed_ms}
        return {"ok": True, "tool": tool_name, "result": text, "elapsed_ms": elapsed_ms}

    @app.post("/v1/check", response_model=None)
    async def check(request: Request) -> dict[str, Any]:
        """Check the modules in the files of the request against one Odoo version."""
        if int(request.headers.get("content-length") or MAX_BODY + 1) > MAX_BODY:
            raise _Refused(413, "refused_files", "The files are too large to be checked at once.")
        async with turn():
            try:
                body = CheckRequest.model_validate_json(await request.body())
            except ValidationError as exc:
                raise RequestValidationError(exc.errors(include_context=False)) from None
            return await run_in_threadpool(_check, body)

    def _check(body: CheckRequest) -> dict[str, Any]:
        db = snapshot(body.version)
        older = body.from_version if body.from_version != body.version else None
        if older and _ver_num(older) > _ver_num(body.version):
            raise _Refused(422, "unknown_version", f"Odoo {body.version} is not newer than {older}.")
        try:
            checked = check_apart(body.files, db, db_from=snapshot(older) if older else None, only=body.modules)
        except RefusedFiles as exc:
            raise _Refused(422, "refused_files", str(exc)) from None
        except TooMuch:
            raise _Refused(413, "too_much", "One check has not enough time for this much code.") from None
        return {
            "ok": True,
            "version": body.version,
            "modules": [
                {
                    "name": module.name,
                    "folder": module.folder,
                    "critical": module.count("critical"),
                    "warnings": module.count("warning"),
                    "not_read": module.unread,
                    "not_here": module.unseen,
                    "findings": [
                        {"severity": f.severity, "where": f.where, "message": f.message, "fix": f.fix}
                        for f in module.findings
                    ],
                }
                for module in sorted(checked.modules, key=lambda module: module.name)
            ],
            "not_checked": sorted(checked.not_checked),
        }

    return app
