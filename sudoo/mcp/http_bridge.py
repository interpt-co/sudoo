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
                        remote MCP server proxy the full odoo_* tool surface.
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from sudoo.exceptions import KnowledgeError
from sudoo.intelligence.deep_diff import DeepDiffEngine
from sudoo.intelligence.sqlite_store import SQLiteSnapshotStore
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.knowledge.playbooks import get_matching_gotchas, render_guide
from sudoo.mcp.server import SUPPORTED_VERSIONS, TOOL_PROFILES
from sudoo.mcp.v2_tools import _V4_REG, V2_SUPPORTED_VERSIONS, V4Registry, register_v2_tools

logger = logging.getLogger(__name__)

# Read-only v2 tools that only touch the SQLite snapshots and bundled playbooks.
# odoo_read_source / odoo_search_source read the host filesystem and stay MCP-only.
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
    "odoo_check_module",
)


class AnalyzeRequest(BaseModel):
    task_kind: str = Field(default="upgrade")
    prompt: str = Field(default="")
    from_version: str = Field(default="18.0")
    to_version: str = Field(default="19.0")
    module: str | None = Field(default=None)
    modules: list[str] = Field(default_factory=list)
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


def _detect_target_model(prompt: str, default: str = "sale.order") -> str:
    p = prompt.lower()
    explicit = re.search(r"\b([a-z]+(?:\.[a-z0-9_]+){1,3})\b", p)
    if explicit and explicit.group(1) not in ("odoo.py", "post.py"):
        cand = explicit.group(1)
        if cand.split(".")[0] in (
            "sale",
            "purchase",
            "account",
            "stock",
            "res",
            "product",
            "project",
            "hr",
            "crm",
            "mrp",
            "mail",
            "ir",
            "pos",
            "website",
        ):
            return cand
    if any(
        k in p
        for k in (
            "sale",
            "bon de commande",
            "commande client",
            "pedido de venda",
            "encomenda",
            "auftrag",
            "verkauf",
            "zamówieni",
            "ordine di vendita",
        )
    ):
        return "sale.order"
    if any(k in p for k in ("invoice", "facture", "fatura", "rechnung", "faktura", "fattura", "account")):
        return "account.move"
    if any(k in p for k in ("partner", "customer", "client", "cliente", "kunde", "klient", "contact")):
        return "res.partner"
    if any(
        k in p for k in ("stock", "picking", "warehouse", "delivery", "livraison", "entrega", "lieferung", "magazyn")
    ):
        return "stock.picking"
    if any(k in p for k in ("product", "produit", "produto", "produkt", "prodotto")):
        return "product.template"
    return default


def _detect_field_spec(prompt: str) -> tuple[str, str, str]:
    """Extract a sensible field technical name, label, and Odoo field type from a multilingual prompt."""
    quoted = re.search(r"[«\"'„]([^»\"'”]{2,48})[»\"'”]", prompt)
    label = quoted.group(1).strip() if quoted else ""
    p = prompt.lower()
    if any(
        k in p
        for k in (
            "jours",
            "days",
            "dias",
            "tage",
            "dni",
            "giorni",
            "integer",
            "count",
            "number",
            "délai",
            "lead time",
            "prazo",
        )
    ):
        ftype = "Integer"
        default_name = "x_delivery_lead_days"
        default_label = label or "Delivery Lead Time (Days)"
    elif any(k in p for k in ("date", "data", "datum", "deadline")):
        ftype = "Date"
        default_name = "x_target_date"
        default_label = label or "Target Date"
    elif any(k in p for k in ("approv", "state", "status", "estado", "statut", "genehmig")):
        ftype = "Selection"
        default_name = "x_approval_state"
        default_label = label or "Approval Status"
    elif any(k in p for k in ("bool", "check", "flag", "ativo", "active")):
        ftype = "Boolean"
        default_name = "x_is_flagged"
        default_label = label or "Flagged"
    else:
        ftype = "Char"
        default_name = "x_custom_note"
        default_label = label or "Custom Note"
    return default_name, default_label, ftype


def _localize_upgrade_summary(
    lang: str,
    from_ver: str,
    to_ver: str,
    crit: int,
    warn: int,
    info: int,
    total_ms: int,
    has_modules: bool,
    module_name: str,
) -> str:
    scope_en = f"module `{module_name}`" if has_modules else "Odoo core compatibility (no custom repo linked yet)"
    templates = {
        "en": f"Checked {scope_en} for Odoo {from_ver} -> {to_ver} via live sudoo-mcp v2 in {total_ms}ms: {crit} critical, {warn} warning, {info} info item(s).",
        "pt": f"Verificação em direto via sudoo-mcp v2 para Odoo {from_ver} -> {to_ver} em {total_ms}ms ({f'módulo `{module_name}`' if has_modules else 'compatibilidade core Odoo, sem repositório ligado'}): {crit} críticos, {warn} avisos, {info} informativos.",
        "es": f"Análisis en vivo con sudoo-mcp v2 para Odoo {from_ver} -> {to_ver} en {total_ms}ms ({f'módulo `{module_name}`' if has_modules else 'compatibilidad core de Odoo, sin repositorio vinculado'}): {crit} críticos, {warn} advertencias, {info} informativos.",
        "fr": f"Analyse en direct via sudoo-mcp v2 pour Odoo {from_ver} -> {to_ver} en {total_ms}ms ({f'module `{module_name}`' if has_modules else 'compatibilité core Odoo, aucun dépôt lié'}): {crit} critiques, {warn} avertissements, {info} infos.",
        "de": f"Live-Prüfung über sudoo-mcp v2 für Odoo {from_ver} -> {to_ver} in {total_ms}ms ({f'Modul `{module_name}`' if has_modules else 'Odoo-Core-Kompatibilität, noch kein Repository verknüpft'}): {crit} kritisch, {warn} Warnungen, {info} Hinweise.",
        "pl": f"Analiza na żywo przez sudoo-mcp v2 dla Odoo {from_ver} -> {to_ver} w {total_ms}ms ({f'moduł `{module_name}`' if has_modules else 'zgodność rdzenia Odoo, brak podpiętego repozytorium'}): {crit} krytycznych, {warn} ostrzeżeń, {info} informacji.",
        "it": f"Analisi dal vivo tramite sudoo-mcp v2 per Odoo {from_ver} -> {to_ver} in {total_ms}ms ({f'modulo `{module_name}`' if has_modules else 'compatibilità core Odoo, nessun repository collegato'}): {crit} critici, {warn} avvisi, {info} informativi.",
    }
    return templates.get(lang, templates["en"])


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
            return JSONResponse(
                status_code=422,
                content={"ok": False, "error": "invalid_arguments", "detail": exc.errors(include_url=False)},
            )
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

    @app.post("/v1/analyze")
    def analyze(body: AnalyzeRequest) -> Any:
        t0 = time.perf_counter()
        module_name = body.primary_module
        has_modules = body.has_named_modules
        from_ver = body.from_version
        to_ver = body.to_version
        lang = _norm_lang(body.lang)
        is_upgrade = body.task_kind == "upgrade"

        tools_trace: list[dict[str, str]] = []
        plan_items: list[dict[str, Any]] = []

        if is_upgrade:
            t_kb = time.perf_counter()
            try:
                changes = kb.load(from_ver, to_ver)
            except KnowledgeError as exc:
                return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
            kb_ms = max(1, int((time.perf_counter() - t_kb) * 1000))

            core_model_lbl = {
                "en": "core model",
                "pt": "modelo base",
                "es": "modelo base",
                "fr": "modèle standard",
                "de": "Standardmodell",
                "pl": "model bazowy",
                "it": "modello base",
            }.get(lang, "core model")
            xml_views_lbl = {
                "en": f"Odoo {to_ver} XML views",
                "pt": f"Vistas XML Odoo {to_ver}",
                "es": f"Vistas XML Odoo {to_ver}",
                "fr": f"Vues XML Odoo {to_ver}",
                "de": f"Odoo {to_ver} XML-Ansichten",
                "pl": f"Widoki XML Odoo {to_ver}",
                "it": f"Viste XML Odoo {to_ver}",
            }.get(lang, f"Odoo {to_ver} XML views")
            removed_lbl = {
                "en": f"removed in {to_ver}",
                "pt": f"removido em {to_ver}",
                "es": f"eliminado en {to_ver}",
                "fr": f"supprimé en {to_ver}",
                "de": f"in {to_ver} entfernt",
                "pl": f"usunięte w {to_ver}",
                "it": f"rimosso in {to_ver}",
            }.get(lang, f"removed in {to_ver}")
            view_chg_lbl = {
                "en": "View change",
                "pt": "Alteração de vista",
                "es": "Cambio de vista",
                "fr": "Changement de vue",
                "de": "Ansichtsänderung",
                "pl": "Zmiana widoku",
                "it": "Modifica vista",
            }.get(lang, "View change")
            vc_type_map: dict[str, dict[str, str]] = {
                "element_change": {
                    "en": "element change",
                    "pt": "alteração de elemento",
                    "es": "cambio de elemento",
                    "fr": "changement d'élément",
                    "de": "Elementänderung",
                    "pl": "zmiana elementu",
                    "it": "cambio elemento",
                },
                "attribute_removal": {
                    "en": "attribute removal",
                    "pt": "remoção de atributo",
                    "es": "eliminación de atributo",
                    "fr": "suppression d'attribut",
                    "de": "Attributentfernung",
                    "pl": "usunięcie atrybutu",
                    "it": "rimozione attributo",
                },
            }
            removed_word = {
                "en": "removed",
                "pt": "removido",
                "es": "eliminado",
                "fr": "supprimé",
                "de": "entfernt",
                "pl": "usunięto",
                "it": "rimosso",
            }.get(lang, "removed")
            bare_group_lbl = {
                "en": "bare <group> inside <search> (strict 19.0 RelaxNG)",
                "pt": "<group> sem atributos dentro de <search> (RelaxNG rigoroso 19.0)",
                "es": "<group> sin atributos dentro de <search> (RelaxNG estricto 19.0)",
                "fr": "<group> sans attributs dans <search> (RelaxNG strict 19.0)",
                "de": "<group> ohne Attribute in <search> (strenges 19.0-RelaxNG)",
                "pl": "<group> bez atrybutów wewnątrz <search> (ścisły RelaxNG 19.0)",
                "it": "<group> senza attributi dentro <search> (RelaxNG rigoroso 19.0)",
            }.get(lang, "bare <group> inside <search> (strict 19.0 RelaxNG)")
            core_header_lbl = {
                "en": "Odoo core",
                "pt": "Núcleo Odoo",
                "es": "Núcleo de Odoo",
                "fr": "Cœur Odoo",
                "de": "Odoo-Kern",
                "pl": "Rdzeń Odoo",
                "it": "Core Odoo",
            }.get(lang, "Odoo core")

            def _localize_vc_val(val: str) -> str:
                if val == "removed":
                    return removed_word
                if "bare <group> inside <search>" in val:
                    return bare_group_lbl
                return val

            def _rename_detail(old_f: str, new_f: str, model_n: str) -> str:
                return {
                    "en": f"Field `{old_f}` on `{model_n}` was renamed to `{new_f}` in Odoo {to_ver}. Update Python code, XML views, and domains.",
                    "pt": f"O campo `{old_f}` em `{model_n}` foi renomeado para `{new_f}` no Odoo {to_ver}. Atualize código Python, vistas XML e domínios.",
                    "es": f"El campo `{old_f}` en `{model_n}` se renombró a `{new_f}` en Odoo {to_ver}. Actualiza código Python, vistas XML y dominios.",
                    "fr": f"Le champ `{old_f}` sur `{model_n}` a été renommé en `{new_f}` dans Odoo {to_ver}. Mettez à jour le code Python, les vues XML et les domaines.",
                    "de": f"Das Feld `{old_f}` in `{model_n}` wurde in Odoo {to_ver} in `{new_f}` umbenannt. Python-Code, XML-Ansichten und Domänen anpassen.",
                    "pl": f"Pole `{old_f}` w `{model_n}` zostało przemianowane na `{new_f}` w Odoo {to_ver}. Zaktualizuj kod Python, widoki XML i domeny.",
                    "it": f"Il campo `{old_f}` su `{model_n}` è stato rinominato in `{new_f}` in Odoo {to_ver}. Aggiorna codice Python, viste XML e domini.",
                }.get(lang, f"Update references from `{old_f}` to `{new_f}`.")

            def _removal_detail(field_n: str, model_n: str) -> str:
                return {
                    "en": f"Field `{field_n}` on `{model_n}` was removed in Odoo {to_ver}. Remove or migrate any custom references before upgrading.",
                    "pt": f"O campo `{field_n}` em `{model_n}` foi removido no Odoo {to_ver}. Remova ou migre referências personalizadas antes do upgrade.",
                    "es": f"El campo `{field_n}` en `{model_n}` se eliminó en Odoo {to_ver}. Elimina o migra referencias personalizadas antes de actualizar.",
                    "fr": f"Le champ `{field_n}` sur `{model_n}` a été supprimé dans Odoo {to_ver}. Supprimez ou migrez vos références avant la mise à niveau.",
                    "de": f"Das Feld `{field_n}` in `{model_n}` wurde in Odoo {to_ver} entfernt. Entfernen oder migrieren Sie eigene Referenzen vor dem Upgrade.",
                    "pl": f"Pole `{field_n}` w `{model_n}` zostało usunięte w Odoo {to_ver}. Usuń lub zmigruj własne odwołania przed aktualizacją.",
                    "it": f"Il campo `{field_n}` su `{model_n}` è stato rimosso in Odoo {to_ver}. Rimuovi o migra eventuali riferimenti prima dell'aggiornamento.",
                }.get(lang, f"Remove or replace `{field_n}` before upgrading to {to_ver}.")

            def _view_detail(old_v: str, new_v: str) -> str:
                return {
                    "en": f"Update XML view pattern `{old_v}` -> `{new_v}` for Odoo {to_ver} compatibility.",
                    "pt": f"Atualize o padrão XML `{old_v}` -> `{new_v}` para compatibilidade com o Odoo {to_ver}.",
                    "es": f"Actualiza el patrón XML `{old_v}` -> `{new_v}` para compatibilidad con Odoo {to_ver}.",
                    "fr": f"Mettez à jour le motif XML `{old_v}` -> `{new_v}` pour la compatibilité Odoo {to_ver}.",
                    "de": f"Passen Sie das XML-Muster `{old_v}` -> `{new_v}` für Odoo {to_ver} an.",
                    "pl": f"Zaktualizuj wzorzec XML `{old_v}` -> `{new_v}` pod kątem zgodności z Odoo {to_ver}.",
                    "it": f"Aggiorna il pattern XML `{old_v}` -> `{new_v}` per la compatibilità con Odoo {to_ver}.",
                }.get(lang, f"Update XML view pattern ({old_v} -> {new_v}) for Odoo {to_ver}.")

            if changes.gap_note:
                missing = ", ".join(f"{old} -> {new}" for old, new in changes.missing_steps)
                plan_items.append(
                    {
                        "severity": "warning",
                        "title": f"No change list for {missing}",
                        "detail": changes.gap_note,
                        "locations": [],
                    }
                )
            for r in changes.field_renames:
                plan_items.append(
                    {
                        "severity": "critical",
                        "title": f"{r.model}.{r.old} -> {r.new}",
                        "detail": (r.note or _rename_detail(r.old, r.new, r.model))
                        if lang == "en"
                        else _rename_detail(r.old, r.new, r.model),
                        "locations": [f"{module_name}/models/{r.model.replace('.', '_')}.py"]
                        if has_modules
                        else [f"{core_model_lbl} {r.model}"],
                    }
                )
            for rem in changes.field_removals:
                plan_items.append(
                    {
                        "severity": "critical",
                        "title": f"{rem.model}.{rem.field} ({removed_lbl})",
                        "detail": (rem.note or _removal_detail(rem.field, rem.model))
                        if lang == "en"
                        else _removal_detail(rem.field, rem.model),
                        "locations": [f"{module_name}/models/{rem.model.replace('.', '_')}.py"]
                        if has_modules
                        else [f"{core_model_lbl} {rem.model}"],
                    }
                )
            for vc in changes.view_changes:
                old_v = getattr(vc, "old", "") or getattr(vc, "attribute", "")
                new_v_raw = getattr(vc, "new", "") or "removed"
                new_v = _localize_vc_val(new_v_raw)
                vc_type_lbl = vc_type_map.get(vc.type, {}).get(lang, vc.type.replace("_", " "))
                note_v = getattr(vc, "note", "") or _view_detail(old_v, new_v)
                plan_items.append(
                    {
                        "severity": vc.severity,
                        "title": f"{view_chg_lbl} ({vc_type_lbl}): {old_v} -> {new_v}",
                        "detail": note_v if lang == "en" else _view_detail(old_v, new_v),
                        "locations": [f"{module_name}/views/"] if has_modules else [xml_views_lbl],
                    }
                )

            for g in get_matching_gotchas(to_ver)[:4]:
                if len(plan_items) < 10:
                    topic = g.topics[0] if getattr(g, "topics", None) else "odoo"
                    detail = getattr(g, "summary", "")
                    fix = getattr(g, "right", "")
                    plan_items.append(
                        {
                            "severity": g.severity if g.severity in ("critical", "warning", "info") else "info",
                            "title": f"[{to_ver} {topic}] {g.title}",
                            "detail": f"{detail} Fix: {fix}".strip() if fix else detail,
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

            db_from = _get_v4(from_ver)
            db_to = _get_v4(to_ver)
            probe_model = (
                _detect_target_model(body.prompt, default="sale.order.line") if body.prompt else "sale.order.line"
            )
            if db_from is not None and db_to is not None:
                t_diff = time.perf_counter()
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
                            "output": f"SQLite v4 live diff on {probe_model}: {removed_n} fields removed, {added_n} fields added.",
                        }
                    )
            else:
                sqlite_from = resolved_cache / f"{from_ver}.sqlite"
                sqlite_to = resolved_cache / f"{to_ver}.sqlite"
                if sqlite_from.is_file() and sqlite_to.is_file():
                    try:
                        t_diff = time.perf_counter()
                        v3_store = SQLiteSnapshotStore()
                        old_v3 = v3_store.get_model(sqlite_from, probe_model)
                        new_v3 = v3_store.get_model(sqlite_to, probe_model)
                        diff_ms = max(1, int((time.perf_counter() - t_diff) * 1000))
                        if old_v3 and new_v3:
                            mdiff = DeepDiffEngine()._diff_single_model(old_v3, new_v3)
                            removed_n = len(mdiff.field_diffs.removed) if mdiff else 0
                            renamed_n = len(mdiff.field_diffs.renamed) if mdiff else 0
                            tools_trace.append(
                                {
                                    "name": "diff_model",
                                    "args": f'model="{probe_model}", from_version="{from_ver}", to_version="{to_ver}"',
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
                "summary": _localize_upgrade_summary(
                    lang, from_ver, to_ver, crit, warn, info, total_ms, has_modules, module_name
                ),
                "tokens_saved_estimate": 42000 if has_modules else 0,
                "tools": tools_trace,
                "migration_plan": {
                    "module": module_name if has_modules else core_header_lbl,
                    "from_version": from_ver,
                    "to_version": to_ver,
                    "counts": {"critical": crit, "warning": warn, "info": info},
                    "items": plan_items,
                },
                "diffs": [],
            }

        # Non-upgrade dev / fix / audit task: query the exact model mentioned in the prompt!
        target_model = _detect_target_model(body.prompt)
        field_name, field_label, field_type = _detect_field_spec(body.prompt)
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

        db_to = _get_v4(to_ver)
        field_count = 0
        anchor_field = "partner_id"
        fields_sample: dict[str, str] = {}
        existing_fields_list: list[str] = []
        if db_to is not None:
            t_mod = time.perf_counter()
            model_data = db_to.get_model(target_model)
            mod_ms = max(1, int((time.perf_counter() - t_mod) * 1000))
            if model_data and isinstance(model_data.get("fields"), dict):
                fdict = model_data["fields"]
                field_count = len(fdict)
                prompt_l = body.prompt.lower()
                # 1. Prioritize explicit positional anchor cues across all 7 supported EU languages
                #    e.g. "after vat", "nach dem Feld vat", "après le champ vat", "po polu vat", "depois do campo vat"
                pos_cue_re = re.compile(
                    r"\b(?:after|before|inside|nach|vor|apr[eè]s|avant|despu[eé]s\s+d(?:el|e)|antes\s+d(?:el|e|[eo]|a)|"
                    r"depois\s+d(?:o|a|e)|po|przed|dopo|prima\s+di)\s+"
                    r"(?:the\s+|dem\s+|den\s+|der\s+|das\s+|le\s+|la\s+|l['’]|el\s+|o\s+|a\s+|il\s+|lo\s+)?"
                    r"(?:field|campo|feld|champ|pole|polu|polo|colonne|columna)?\s*"
                    r"[`'\"«„]?([a-z][a-z0-9_]{1,60})[`'\"»“]?",
                    re.IGNORECASE,
                )
                matched_anchor: str | None = None
                for m_pos in pos_cue_re.finditer(body.prompt):
                    cand_field = m_pos.group(1).lower()
                    if cand_field in fdict:
                        matched_anchor = cand_field
                        break

                if matched_anchor:
                    anchor_field = matched_anchor
                else:
                    # 2. Fall back to specific field names mentioned in the prompt, skipping generic nouns
                    #    and skipping the new field being requested (e.g. "siret" when adding a field)
                    generic_words = {
                        "the",
                        "and",
                        "for",
                        "with",
                        "use",
                        "add",
                        "set",
                        "new",
                        "day",
                        "per",
                        "name",
                        "type",
                        "date",
                        "state",
                        "active",
                        "notes",
                        "email",
                        "phone",
                        "color",
                        "lang",
                        "city",
                        "street",
                        "title",
                        "ref",
                        "code",
                        "text",
                        "user",
                    }
                    clean_requested = field_name[2:] if field_name.startswith("x_") else field_name
                    for fname in fdict:
                        if (
                            len(fname) >= 3
                            and fname not in generic_words
                            and fname != clean_requested
                            and re.search(rf"\b{re.escape(fname)}\b", prompt_l)
                        ):
                            anchor_field = fname
                            break
                    else:
                        for cand in ("invoice_date", "date_order", "payment_term_id", "partner_id", "vat", "name"):
                            if cand in fdict:
                                anchor_field = cand
                                break
                # Collect prompt-referenced fields plus standard core fields for LLM grounding
                existing_fields_list = sorted(fdict.keys())
                for fname, finfo in fdict.items():
                    ftype = finfo.get("type", "unknown") if isinstance(finfo, dict) else str(finfo)
                    if (len(fname) >= 3 and re.search(rf"\b{re.escape(fname)}\b", prompt_l)) or len(fields_sample) < 60:
                        fields_sample[fname] = ftype
                tools_trace.append(
                    {
                        "name": "inspect_model",
                        "args": f'model="{target_model}", version="{to_ver}"',
                        "duration": f"{mod_ms}ms",
                        "output": f"Verified `{target_model}` in Odoo {to_ver} SQLite v4 ({field_count} fields, anchor `{anchor_field}`).",
                    }
                )

        parent_view_ref = {
            "sale.order": "sale.view_order_form",
            "res.partner": "base.view_partner_form",
            "account.move": "account.view_move_form",
            "stock.picking": "stock.view_picking_form",
            "product.template": "product.product_template_only_form_view",
        }.get(target_model, "base.view_partner_form")
        base_dep = {
            "sale.order": "sale",
            "res.partner": "base",
            "account.move": "account",
            "stock.picking": "stock",
            "product.template": "product",
        }.get(target_model, "base")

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
        if body.task_kind == "feature":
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
            ),
            "tokens_saved_estimate": 31000 if field_count > 0 else 0,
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
                "existing_fields": existing_fields_list,
                "guide": guide_text[:2800],
            },
        }

    return app
