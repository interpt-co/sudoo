"""Lightweight HTTP bridge for sudoo-mcp <-> interpt Cloud Console.

Exposes:
- GET  /healthz      -> Kubernetes liveness/readiness probe
- GET  /health       -> snapshot availability & active profiles
- GET  /v1/profiles  -> task-scoped tool profile definitions
- POST /v1/analyze   -> live SQLite v4 / YAML / playbook-backed upgrade & dev analysis
                        matching the exact JSON contract consumed by
                        cloud-api's ``SUDOO_MCP_URL`` integration.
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
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, TypeVar

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.knowledge.playbooks import render_guide
from sudoo.mcp.check_process import TooMuch, check_apart
from sudoo.mcp.request_facts import detect_field, detect_model, place_for_field, screen_to_extend
from sudoo.mcp.sent_modules import Checked, RefusedFiles
from sudoo.mcp.server import SUPPORTED_VERSIONS, TOOL_PROFILES
from sudoo.mcp.upgrade_plan import build_plan
from sudoo.mcp.v2_tools import _V4_REG, V2_SUPPORTED_VERSIONS, V4Registry, register_v2_tools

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
SMALL_BODY = 100_000
FILES_AT_ONCE = 2
WAIT_FOR_A_TURN_S = 8.0

_Body = TypeVar("_Body", bound=BaseModel)


class _Refused(Exception):
    """An answer other than the one that was asked for: the status, a word for programs and a sentence."""

    def __init__(self, status: int, code: str, error: str) -> None:
        super().__init__(error)
        self.status, self.content = status, {"ok": False, "error": error, "code": code}


class AnalyzeRequest(BaseModel):
    task_kind: str = Field(default="upgrade")
    prompt: str = Field(default="")
    from_version: str = Field(default="18.0")
    to_version: str = Field(default="19.0")
    module: str | None = Field(default=None)
    modules: list[str] = Field(default_factory=list)
    # The files of the repository by path. An upgrade plan is only about what stands in them.
    files: dict[str, str] = Field(default_factory=dict)
    code_left_out: bool = False  # there are modules, but the caller could not send them
    provider: str = Field(default="anthropic")
    model: str = Field(default="claude-haiku-4-5")
    lang: str = Field(default="en")

    @property
    def primary_module(self) -> str:
        if self.module and self.module.strip():
            return self.module.strip()
        if self.modules:
            return self.modules[0]
        return "custom_addons"

    @property
    def has_named_modules(self) -> bool:
        named = [m.strip() for m in self.modules if m and m.strip() and m.strip() != "custom_addons"]
        if self.module and self.module.strip() and self.module.strip() != "custom_addons":
            return True
        return len(named) > 0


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


def _norm_lang(raw: str) -> str:
    code = (raw or "en").strip().lower().split("-")[0].split("_")[0]
    return code if code in ("en", "pt", "es", "fr", "de", "pl", "it") else "en"


def _localize_dev_summary(
    lang: str,
    task_kind: str,
    to_ver: str,
    model_name: str,
    field_name: str,
    field_label: str,
    field_count: int,
    total_ms: int,
) -> str:
    if task_kind == "feature":
        templates = {
            "en": f"Drafted Odoo {to_ver} extension for `{model_name}` ({field_count} verified core fields inspected via sudoo-mcp v2 in {total_ms}ms): adds `{field_name}` ({field_label}), form view xpath, and a TransactionCase unit test.",
            "pt": f"Rascunho preparado para Odoo {to_ver} no modelo `{model_name}` ({field_count} campos core verificados via sudoo-mcp v2 em {total_ms}ms): adiciona `{field_name}` ({field_label}), vista de formulário e teste unitário TransactionCase.",
            "es": f"Propuesta preparada para Odoo {to_ver} en `{model_name}` ({field_count} campos core verificados con sudoo-mcp v2 en {total_ms}ms): añade `{field_name}` ({field_label}), vista formulario y prueba unitaria TransactionCase.",
            "fr": f"Proposition générée pour Odoo {to_ver} sur `{model_name}` ({field_count} champs vérifiés via sudoo-mcp v2 en {total_ms}ms) : ajoute le champ `{field_name}` (« {field_label} »), l'héritage de vue formulaire et un test unitaire TransactionCase.",
            "de": f"Entwurf für Odoo {to_ver} auf `{model_name}` erstellt ({field_count} Core-Felder über sudoo-mcp v2 in {total_ms}ms geprüft): ergänzt `{field_name}` ({field_label}), Formularansicht und einen TransactionCase-Test.",
            "pl": f"Przygotowano propozycję dla Odoo {to_ver} w modelu `{model_name}` (sprawdzono {field_count} pól w sudoo-mcp v2 w {total_ms}ms): dodaje pole `{field_name}` ({field_label}), widok formularza i test jednostkowy TransactionCase.",
            "it": f"Bozza generata per Odoo {to_ver} su `{model_name}` ({field_count} campi core verificati con sudoo-mcp v2 in {total_ms}ms): aggiunge `{field_name}` ({field_label}), vista form e test unitario TransactionCase.",
        }
        return templates.get(lang, templates["en"])
    if task_kind == "audit":
        templates = {
            "en": f"Completed Odoo {to_ver} security and ORM audit checklist for `{model_name}` via live sudoo-mcp v2 in {total_ms}ms ({field_count} core fields verified against Odoo {to_ver} playbooks).",
            "pt": f"Auditoria de segurança e ORM para Odoo {to_ver} em `{model_name}` concluída via sudoo-mcp v2 em {total_ms}ms ({field_count} campos core verificados).",
            "es": f"Auditoría de seguridad y ORM para Odoo {to_ver} en `{model_name}` completada con sudoo-mcp v2 en {total_ms}ms ({field_count} campos core verificados).",
            "fr": f"Audit sécurité et ORM Odoo {to_ver} pour `{model_name}` terminé via sudoo-mcp v2 en {total_ms}ms ({field_count} champs vérifiés selon les bonnes pratiques Odoo {to_ver}).",
            "de": f"Sicherheits- und ORM-Prüfung für Odoo {to_ver} auf `{model_name}` über sudoo-mcp v2 in {total_ms}ms abgeschlossen ({field_count} Core-Felder geprüft).",
            "pl": f"Audyt bezpieczeństwa i ORM dla Odoo {to_ver} w `{model_name}` zakończony w sudoo-mcp v2 w {total_ms}ms (zweryfikowano {field_count} pól).",
            "it": f"Audit di sicurezza e ORM per Odoo {to_ver} su `{model_name}` completato tramite sudoo-mcp v2 in {total_ms}ms ({field_count} campi core verificati).",
        }
        return templates.get(lang, templates["en"])
    templates = {
        "en": f"Analyzed Odoo {to_ver} fix target `{model_name}` via live sudoo-mcp v2 in {total_ms}ms ({field_count} core fields and version gotchas checked).",
        "pt": f"Análise de correção para Odoo {to_ver} em `{model_name}` via sudoo-mcp v2 em {total_ms}ms ({field_count} campos core e regras da versão verificados).",
        "es": f"Análisis de corrección para Odoo {to_ver} en `{model_name}` con sudoo-mcp v2 en {total_ms}ms ({field_count} campos core y reglas verificados).",
        "fr": f"Analyse du correctif Odoo {to_ver} sur `{model_name}` via sudoo-mcp v2 en {total_ms}ms ({field_count} champs et règles de version vérifiés).",
        "de": f"Fehleranalyse für Odoo {to_ver} auf `{model_name}` über sudoo-mcp v2 in {total_ms}ms ({field_count} Core-Felder und Versionsregeln geprüft).",
        "pl": f"Analiza poprawki Odoo {to_ver} dla `{model_name}` w sudoo-mcp v2 w {total_ms}ms (sprawdzono {field_count} pól i reguł wersji).",
        "it": f"Analisi della correzione Odoo {to_ver} su `{model_name}` tramite sudoo-mcp v2 in {total_ms}ms ({field_count} campi core e regole verificati).",
    }
    return templates.get(lang, templates["en"])


_UNCLEAR = {
    "en": "It is not clear which part of Odoo {to_ver} is meant, so nothing was drafted or looked up. Name the model, for example `sale.order`.",
    "pt": "Não é claro a que parte do Odoo {to_ver} o pedido se refere, por isso nada foi preparado nem consultado. Indique o modelo, por exemplo `sale.order`.",
    "es": "No está claro a qué parte de Odoo {to_ver} se refiere, así que no se ha preparado ni consultado nada. Indique el modelo, por ejemplo `sale.order`.",
    "fr": "On ne sait pas quelle partie d'Odoo {to_ver} est visée, donc rien n'a été préparé ni consulté. Indiquez le modèle, par exemple `sale.order`.",
    "de": "Es ist nicht klar, welcher Teil von Odoo {to_ver} gemeint ist. Deshalb wurde nichts entworfen oder nachgesehen. Nennen Sie das Modell, zum Beispiel `sale.order`.",
    "pl": "Nie wiadomo, o którą część Odoo {to_ver} chodzi, więc niczego nie przygotowano ani nie sprawdzono. Podaj model, na przykład `sale.order`.",
    "it": "Non è chiaro a quale parte di Odoo {to_ver} ti riferisci, quindi non è stato preparato né consultato nulla. Indica il modello, per esempio `sale.order`.",
}


def create_http_bridge_app(cache_dir: Path | None = None) -> FastAPI:
    """Build the FastAPI app bridging interpt Cloud Odoo Studio to sudoo-mcp v2."""
    app = FastAPI(title="sudoo-mcp HTTP bridge", version="2.0.0")
    resolved_cache = _resolve_v4_cache_dir(cache_dir)
    kb = KnowledgeLoader()
    dbs: dict[str, V4SnapshotDB] = {}

    # Private tool server: same v2 tool code as the MCP server, bound to the bridge's snapshot cache.
    tool_registry = _V4_REG if cache_dir is None else V4Registry(cache_dir=resolved_cache)
    tool_server = FastMCP("sudoo-http-bridge")
    register_v2_tools(tool_server, registry=tool_registry, reads_source=False)
    bridge_tools = {name: tool_server._tool_manager.get_tool(name) for name in BRIDGE_TOOL_NAMES}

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

    def length_of(request: Request) -> int:
        length = int(request.headers.get("content-length") or MAX_BODY + 1)
        if length > MAX_BODY:
            raise _Refused(413, "refused_files", "The files are too large to be checked at once.")
        return length

    async def read(request: Request, kind: type[_Body]) -> _Body:
        try:
            return kind.model_validate_json(await request.body())
        except ValidationError as exc:
            raise RequestValidationError(exc.errors(include_context=False)) from None

    def snapshot(version: str | None) -> Path | None:
        """The data of a version for the process that checks modules."""
        db = _get_v4(version) if version else None
        return db.path if db else None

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
        length_of(request)
        async with turn():
            return await run_in_threadpool(_check, await read(request, CheckRequest))

    def _check(body: CheckRequest) -> dict[str, Any]:
        db = snapshot(body.version)
        if db is None:
            versions = ", ".join(_available_v4_versions(resolved_cache)) or "none"
            error = f"There is no data for Odoo {body.version} here. Versions: {versions}."
            raise _Refused(404, "unknown_version", error)
        step = (body.from_version, body.version) if body.from_version not in (None, body.version) else None
        try:
            checked = check_apart(
                body.files, db, versions=step, db_from=snapshot(step[0]) if step else None, only=body.modules
            )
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
                    "findings": [
                        {"severity": f.severity, "where": f.where, "message": f.message, "fix": f.fix}
                        for f in module.findings
                    ],
                }
                for module in sorted(checked.modules, key=lambda module: module.name)
            ],
            "not_checked": sorted(checked.not_checked),
        }

    def _read_modules(body: AnalyzeRequest, lang: str) -> Checked | None:
        """What the step breaks in the files of the request, or None when they could not be read."""
        try:
            return check_apart(
                body.files,
                snapshot(body.to_version),
                versions=(body.from_version, body.to_version),
                db_from=snapshot(body.from_version),
                first=body.prompt,
                lang=lang,
            )
        except (RefusedFiles, TooMuch) as exc:
            logger.warning("Upgrade plan without the files of the request: %r", exc)
            return None

    def _upgrade(body: AnalyzeRequest, t0: float) -> dict[str, Any]:
        lang = _norm_lang(body.lang)
        changes = kb.load(body.from_version, body.to_version)
        checked = _read_modules(body, lang) if body.files else None
        left_out = body.code_left_out or (bool(body.files) and checked is None)
        built = build_plan(changes, lang, checked, left_out=left_out)
        counts = built["plan"]["counts"]
        return {
            "ok": True,
            "summary": built["summary"],
            "tools": [
                {
                    "name": "odoo_diff",
                    "args": f'from_version="{body.from_version}", to_version="{body.to_version}"',
                    "duration": f"{max(1, int((time.perf_counter() - t0) * 1000))}ms",
                    "output": f"{counts['critical']} critical, {counts['warning']} warning, {counts['info']} info.",
                }
            ],
            "migration_plan": built["plan"],
            "diffs": [],
        }

    @app.post("/v1/analyze", response_model=None)
    async def analyze(request: Request) -> dict[str, Any]:
        if length_of(request) > SMALL_BODY:
            async with turn():
                return await run_in_threadpool(_analyze, await read(request, AnalyzeRequest))
        body = await read(request, AnalyzeRequest)
        if not body.files:
            return await run_in_threadpool(_analyze, body)
        async with turn():
            return await run_in_threadpool(_analyze, body)

    def _analyze(body: AnalyzeRequest) -> dict[str, Any]:
        t0 = time.perf_counter()
        if body.task_kind == "upgrade":
            return _upgrade(body, t0)
        module_name = body.primary_module
        has_modules = body.has_named_modules
        to_ver = body.to_version
        lang = _norm_lang(body.lang)
        tools_trace: list[dict[str, str]] = []

        # Any other task: say what the snapshot knows about the model that the request is about.
        db_to = _get_v4(to_ver)
        target_model = detect_model(body.prompt, db_to)
        field_name, field_label, field_type = detect_field(body.prompt)
        t_guide = time.perf_counter()
        guide_topic = "security" if body.task_kind == "audit" or "security" in body.prompt.lower() else "orm"
        guide_text = render_guide(guide_topic, to_ver)
        guide_ms = max(1, int((time.perf_counter() - t_guide) * 1000))
        tools_trace.append(
            {
                "name": "odoo_guide",
                "args": f'topic="{guide_topic}", version="{to_ver}"',
                "duration": f"{guide_ms}ms",
                "output": f"Loaded Odoo {to_ver} {guide_topic} playbook ({len(guide_text)} chars).",
            }
        )

        fields: dict[str, dict[str, Any]] = {}
        parent_view_ref = base_dep = anchor_field = ""
        t_mod = time.perf_counter()
        model_data = db_to.get_model(target_model) if db_to is not None and target_model else None
        if db_to is not None and model_data:
            fields = model_data["fields"]
            home = next(iter(model_data["source_modules"]), "")
            parent_view_ref, view_module, on_screen = screen_to_extend(db_to, target_model, home)
            base_dep = view_module or home
            anchor_field = place_for_field(body.prompt, on_screen & fields.keys(), field_name)
            tools_trace.append(
                {
                    "name": "odoo_model",
                    "args": f'model="{target_model}", version="{to_ver}"',
                    "duration": f"{max(1, int((time.perf_counter() - t_mod) * 1000))}ms",
                    "output": (
                        f"`{target_model}` in Odoo {to_ver}: {len(fields)} fields, "
                        f"form view `{parent_view_ref or 'none'}` of module `{base_dep}`."
                    ),
                }
            )
        field_count = len(fields)
        # The fields that the request names, and enough others to ground the model that answers it.
        prompt_l = body.prompt.lower()
        fields_sample: dict[str, str] = {}
        for fname, finfo in fields.items():
            if len(fields_sample) < 60 or (len(fname) >= 3 and re.search(rf"\b{re.escape(fname)}\b", prompt_l)):
                fields_sample[fname] = f"{finfo['field_type']} {finfo.get('comodel_name') or ''}".strip()

        def _make_new_file_diff(path: str, content: str, note: str) -> dict[str, Any]:
            lines = content.rstrip("\n").splitlines()
            n = len(lines)
            hunk_header = f"@@ -0,0 +1,{n} @@" if n > 0 else "@@ -0,0 +0,0 @@"
            patch = "\n".join([hunk_header, *[f"+{ln}" for ln in lines]])
            return {
                "path": path,
                "added": n,
                "removed": 0,
                "is_new": True,
                "note": note,
                "patch": patch,
            }

        diffs: list[dict[str, Any]] = []
        # A draft needs a screen that exists and a place on it. Without them it could not be installed.
        if body.task_kind == "feature" and anchor_field:
            clean_field = field_name[2:] if field_name.startswith("x_") else field_name
            mod_pkg = module_name if has_modules else f"custom_{target_model.replace('.', '_')}"
            model_stem = target_model.replace(".", "_")
            manifest_content = (
                "{\n"
                f"    'name': '{mod_pkg}',\n"
                f"    'version': '{to_ver}.1.0.0',\n"
                f"    'depends': ['{base_dep}'],\n"
                "    'data': [\n"
                f"        'views/{model_stem}_views.xml',\n"
                "    ],\n"
                "    'installable': True,\n"
                "    'license': 'LGPL-3',\n"
                "}\n"
            )
            init_content = "from . import models\n"
            models_init_content = f"from . import {model_stem}\n"
            tests_init_content = f"from . import test_{model_stem}\n"
            if field_type == "Selection":
                field_decl = (
                    f"    {clean_field} = fields.Selection([\n"
                    f"        ('option_a', 'Option A'),\n"
                    f"        ('option_b', 'Option B'),\n"
                    f"    ], string={field_label!r}, default='option_a', tracking=True)"
                )
            else:
                field_decl = f"    {clean_field} = fields.{field_type}(string={field_label!r}, tracking=True)"
            model_content = (
                "from odoo import fields, models\n\n\n"
                f"class {''.join(p.title() for p in target_model.split('.'))}(models.Model):\n"
                f"    _inherit = {target_model!r}\n\n"
                f"{field_decl}\n"
            )
            view_content = (
                "<odoo>\n"
                f'    <record id="view_{model_stem}_form_{clean_field}" model="ir.ui.view">\n'
                f'        <field name="name">{target_model}.form.{clean_field}</field>\n'
                f'        <field name="model">{target_model}</field>\n'
                f'        <field name="inherit_id" ref="{parent_view_ref}"/>\n'
                '        <field name="arch" type="xml">\n'
                f'            <xpath expr="//field[@name=\'{anchor_field}\']" position="after">\n'
                f'                <field name="{clean_field}"/>\n'
                "            </xpath>\n"
                "        </field>\n"
                "    </record>\n"
                "</odoo>\n"
            )
            test_val = (
                "5"
                if field_type == "Integer"
                else "'option_b'"
                if field_type == "Selection"
                else "True"
                if field_type == "Boolean"
                else "'ref-001'"
            )
            test_content = (
                "from odoo.tests.common import TransactionCase\n\n\n"
                f"class Test{''.join(p.title() for p in target_model.split('.'))}Extension(TransactionCase):\n"
                f"    def test_{clean_field}_field_definition(self):\n"
                f"        Model = self.env[{target_model!r}]\n"
                f"        self.assertIn({clean_field!r}, Model._fields)\n"
                f"        field = Model._fields[{clean_field!r}]\n"
                f"        self.assertEqual(field.type, {field_type.lower()!r})\n"
                f"        record = Model.new({{{clean_field!r}: {test_val}}})\n"
                f"        self.assertEqual(record.{clean_field}, {test_val})\n"
            )
            diffs = [
                _make_new_file_diff(f"{mod_pkg}/__manifest__.py", manifest_content, f"Odoo {to_ver} addon manifest"),
                _make_new_file_diff(f"{mod_pkg}/__init__.py", init_content, "Module package init"),
                _make_new_file_diff(f"{mod_pkg}/models/__init__.py", models_init_content, "Models package init"),
                _make_new_file_diff(
                    f"{mod_pkg}/models/{model_stem}.py",
                    model_content,
                    f"Odoo {to_ver} model extension for {target_model}",
                ),
                _make_new_file_diff(
                    f"{mod_pkg}/views/{model_stem}_views.xml",
                    view_content,
                    f"Verified xpath anchor `{anchor_field}` in Odoo {to_ver}",
                ),
                _make_new_file_diff(f"{mod_pkg}/tests/__init__.py", tests_init_content, "Tests package init"),
                _make_new_file_diff(
                    f"{mod_pkg}/tests/test_{model_stem}.py", test_content, f"TransactionCase test for {clean_field}"
                ),
            ]

        total_ms = max(1, int((time.perf_counter() - t0) * 1000))
        return {
            "ok": True,
            "model_executed": False,
            "summary": _localize_dev_summary(
                lang, body.task_kind, to_ver, target_model, field_name, field_label, field_count, total_ms
            )
            if fields and (diffs or body.task_kind != "feature")
            else _UNCLEAR.get(lang, _UNCLEAR["en"]).format(to_ver=to_ver),
            "tools": tools_trace,
            "migration_plan": None,
            "diffs": diffs,
            "model_context": {
                "model": target_model,
                "version": to_ver,
                "field_count": field_count,
                "anchor_field": anchor_field,
                "parent_view_ref": parent_view_ref,
                "base_depends": base_dep,
                "fields": fields_sample,
                "existing_fields": sorted(fields),
                "guide": guide_text[:2800],
            },
        }

    return app
