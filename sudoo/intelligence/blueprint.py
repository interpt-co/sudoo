"""Blueprint engine: single-call context assembly for Odoo development tasks.

Given a task description and version, extracts relevant entities (models, modules)
and assembles all context needed to implement the task — model snapshots, related
models, resolved views, conventions, deprecations, and similar module examples.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sudoo.intelligence.module_parser import DataRecordDef
    from sudoo.intelligence.snapshot import ModelSnapshot, ModuleManifest, VersionSnapshot
    from sudoo.services.llm import LLMService

logger = logging.getLogger(__name__)

# Common Odoo term aliases: informal name -> technical model name
MODEL_ALIASES: dict[str, str] = {
    "invoice": "account.move",
    "invoices": "account.move",
    "bill": "account.move",
    "bills": "account.move",
    "invoice line": "account.move.line",
    "invoice lines": "account.move.line",
    "so": "sale.order",
    "sales order": "sale.order",
    "sales orders": "sale.order",
    "sale order": "sale.order",
    "sale orders": "sale.order",
    "sol": "sale.order.line",
    "sale order line": "sale.order.line",
    "po": "purchase.order",
    "purchase order": "purchase.order",
    "purchase orders": "purchase.order",
    "purchase order line": "purchase.order.line",
    "partner": "res.partner",
    "partners": "res.partner",
    "contact": "res.partner",
    "contacts": "res.partner",
    "customer": "res.partner",
    "customers": "res.partner",
    "vendor": "res.partner",
    "vendors": "res.partner",
    "supplier": "res.partner",
    "suppliers": "res.partner",
    "user": "res.users",
    "users": "res.users",
    "company": "res.company",
    "companies": "res.company",
    "product": "product.product",
    "products": "product.product",
    "product template": "product.template",
    "product templates": "product.template",
    "warehouse": "stock.warehouse",
    "warehouses": "stock.warehouse",
    "picking": "stock.picking",
    "pickings": "stock.picking",
    "delivery": "stock.picking",
    "deliveries": "stock.picking",
    "stock move": "stock.move",
    "stock moves": "stock.move",
    "move line": "stock.move.line",
    "move lines": "stock.move.line",
    "lot": "stock.lot",
    "lots": "stock.lot",
    "serial number": "stock.lot",
    "employee": "hr.employee",
    "employees": "hr.employee",
    "department": "hr.department",
    "departments": "hr.department",
    "leave": "hr.leave",
    "leaves": "hr.leave",
    "timeoff": "hr.leave",
    "time off": "hr.leave",
    "expense": "hr.expense",
    "expenses": "hr.expense",
    "project": "project.project",
    "projects": "project.project",
    "task": "project.task",
    "tasks": "project.task",
    "lead": "crm.lead",
    "leads": "crm.lead",
    "opportunity": "crm.lead",
    "opportunities": "crm.lead",
    "journal": "account.journal",
    "journals": "account.journal",
    "payment": "account.payment",
    "payments": "account.payment",
    "analytic account": "account.analytic.account",
    "analytic line": "account.analytic.line",
    "tax": "account.tax",
    "taxes": "account.tax",
    "currency": "res.currency",
    "currencies": "res.currency",
    "country": "res.country",
    "countries": "res.country",
    "pricelist": "product.pricelist",
    "pricelists": "product.pricelist",
    "mrp production": "mrp.production",
    "manufacturing order": "mrp.production",
    "manufacturing orders": "mrp.production",
    "bom": "mrp.bom",
    "bill of materials": "mrp.bom",
    "work order": "mrp.workorder",
    "work orders": "mrp.workorder",
    "pos order": "pos.order",
    "pos orders": "pos.order",
    "fleet vehicle": "fleet.vehicle",
    "vehicle": "fleet.vehicle",
    "maintenance request": "maintenance.request",
}

# Task type keywords
TASK_TYPE_KEYWORDS: dict[str, list[str]] = {
    "new_module": ["create module", "new module", "scaffold", "build a module", "generate module"],
    "extend_existing": ["add field", "add button", "extend", "customize", "add column", "add feature", "modify"],
    "migrate": ["migrate", "migration", "upgrade", "port to", "update to version"],
    "fix": ["fix", "bug", "error", "broken", "issue", "patch", "repair"],
    "report": ["report", "pdf", "qweb", "print", "export"],
}


@dataclass
class EntityExtraction:
    """Result of LLM or keyword-based entity extraction."""

    models: list[str]
    modules: list[str]
    task_type: str  # "new_module", "extend_existing", "migrate", "fix", "report"
    suggested_fields: list[str]
    similar_domain: str  # keyword for finding similar modules


@dataclass
class Blueprint:
    """Complete context assembled for a development task."""

    version: str
    description: str
    extraction: EntityExtraction
    model_snapshots: dict[str, ModelSnapshot]
    related_models: dict[str, list[str]]  # model -> list of related model names
    resolved_views: dict[str, str]  # xml_id -> resolved arch XML
    conventions: str
    deprecations: dict[str, list[str]]  # model -> deprecated items
    data_records: list[DataRecordDef]
    similar_module: str | None
    similar_module_manifest: ModuleManifest | None
    warnings: list[str]


def extract_entities_keyword(description: str, snapshot: VersionSnapshot) -> EntityExtraction:
    """Extract entities from a task description using keyword matching.

    This is the fallback when no LLM service is available.
    """
    desc_lower = description.lower()
    tokens = re.findall(r"[a-z][a-z0-9_.]+", desc_lower)

    found_models: list[str] = []
    found_modules: list[str] = []
    suggested_fields: list[str] = []

    # 1. Check aliases first (multi-word aliases)
    for alias, model_name in MODEL_ALIASES.items():
        if alias in desc_lower and model_name in snapshot.models and model_name not in found_models:
            found_models.append(model_name)

    # 2. Check for exact dotted model names in description
    dotted_pattern = re.findall(r"[a-z][a-z0-9]*(?:\.[a-z][a-z0-9_]*)+", desc_lower)
    for candidate in dotted_pattern:
        if candidate in snapshot.models and candidate not in found_models:
            found_models.append(candidate)

    # 3. Build candidate dotted names from consecutive tokens
    for i in range(len(tokens)):
        for j in range(i + 1, min(i + 5, len(tokens) + 1)):
            candidate = ".".join(tokens[i:j])
            if candidate in snapshot.models and candidate not in found_models:
                found_models.append(candidate)

    # 4. Substring matching against model names
    if not found_models:
        for token in tokens:
            if len(token) >= 3:
                for model_name in snapshot.models:
                    if token in model_name and model_name not in found_models:
                        found_models.append(model_name)
                        if len(found_models) >= 5:
                            break
            if len(found_models) >= 5:
                break

    # 5. Module matching
    for token in tokens:
        if token in snapshot.modules and token not in found_modules:
            found_modules.append(token)

    # 6. Extract field names if models found
    if found_models:
        for token in tokens:
            if token.startswith("_") or "." in token:
                continue
            for model_name in found_models:
                model = snapshot.models.get(model_name)
                if model and token in model.fields and token not in suggested_fields:
                    suggested_fields.append(token)

    # 7. Determine task type
    task_type = _detect_task_type(desc_lower)

    # 8. Extract similar_domain keyword
    similar_domain = _extract_domain_keyword(desc_lower)

    # Cap results
    found_models = found_models[:5]
    found_modules = found_modules[:5]
    suggested_fields = suggested_fields[:10]

    return EntityExtraction(
        models=found_models,
        modules=found_modules,
        task_type=task_type,
        suggested_fields=suggested_fields,
        similar_domain=similar_domain,
    )


def extract_entities_llm(description: str, snapshot: VersionSnapshot, llm_service: LLMService) -> EntityExtraction:
    """Extract entities using LLM for better intent understanding."""
    model_names = sorted(snapshot.models.keys())
    module_names = sorted(snapshot.modules.keys())

    prompt = f"""Analyze this Odoo development task and identify the relevant entities.

Task: {description}

Available models (pick ONLY from this list):
{", ".join(model_names)}

Available modules (pick ONLY from this list):
{", ".join(module_names)}

Return ONLY valid JSON with these fields:
{{
    "models": ["model.name", ...],
    "modules": ["module_name", ...],
    "task_type": "new_module" | "extend_existing" | "migrate" | "fix" | "report",
    "suggested_fields": ["field_name", ...],
    "similar_domain": "keyword"
}}

Rules:
- models: list of relevant model technical names from the provided list (max 5)
- modules: list of relevant module names from the provided list (max 5)
- task_type: what kind of task this is
- suggested_fields: field names to focus on for the identified models
- similar_domain: a single keyword for finding similar existing modules (e.g., "discount", "approval", "shipping")
"""

    try:
        response = llm_service._call(
            "You are an Odoo expert that identifies relevant models and modules for development tasks. "
            "Return ONLY valid JSON, no explanation.",
            prompt,
            max_tokens=1024,
        )

        # Parse JSON response
        text = response.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text
            text = text.rsplit("```", 1)[0].strip()

        data = json.loads(text)

        # Validate model names against snapshot
        valid_models = [m for m in data.get("models", []) if m in snapshot.models][:5]
        valid_modules = [m for m in data.get("modules", []) if m in snapshot.modules][:5]

        task_type = data.get("task_type", "extend_existing")
        if task_type not in ("new_module", "extend_existing", "migrate", "fix", "report"):
            task_type = "extend_existing"

        return EntityExtraction(
            models=valid_models,
            modules=valid_modules,
            task_type=task_type,
            suggested_fields=data.get("suggested_fields", [])[:10],
            similar_domain=data.get("similar_domain", ""),
        )
    except Exception:
        logger.debug("LLM entity extraction failed, falling back to keyword", exc_info=True)
        return extract_entities_keyword(description, snapshot)


def build_blueprint(
    snapshot: VersionSnapshot,
    description: str,
    llm_service: LLMService | None = None,
) -> Blueprint:
    """Build a complete blueprint for a development task.

    Args:
        snapshot: The target version snapshot.
        description: Natural language task description.
        llm_service: Optional LLM service for better entity extraction.

    Returns:
        Blueprint with all context needed to implement the task.
    """
    # Entity extraction
    if llm_service:
        extraction = extract_entities_llm(description, snapshot, llm_service)
    else:
        extraction = extract_entities_keyword(description, snapshot)

    model_snapshots: dict[str, ModelSnapshot] = {}
    related_models: dict[str, list[str]] = {}
    resolved_views: dict[str, str] = {}
    deprecations: dict[str, list[str]] = {}
    data_records: list[DataRecordDef] = []
    warnings: list[str] = []

    relational_types = {"Many2one", "One2many", "Many2many"}

    # For each identified model (cap: 5)
    for model_name in extraction.models[:5]:
        model = snapshot.get_model(model_name)
        if not model:
            warnings.append(f"Model `{model_name}` not found in {snapshot.version}")
            continue

        model_snapshots[model_name] = model

        # 1-level relational neighbors (cap: 5 per model)
        neighbors: list[str] = []
        for fd in model.fields.values():
            if fd.field_type in relational_types and fd.comodel_name:
                if fd.comodel_name != model_name and fd.comodel_name not in neighbors:
                    neighbors.append(fd.comodel_name)
                    if len(neighbors) >= 5:
                        break
        related_models[model_name] = neighbors

        # Resolve form + list + search views
        if snapshot.view_resolver:
            for xml_id, view_def in snapshot.views.items():
                if view_def.model != model_name:
                    continue
                if view_def.view_type not in ("form", "tree", "list", "search"):
                    continue
                if view_def.inherit_id:
                    continue  # Only resolve base views
                try:
                    arch = snapshot.view_resolver.resolve(xml_id)
                    # Truncate to ~100 lines
                    lines = arch.split("\n")
                    if len(lines) > 100:
                        arch = "\n".join(lines[:100]) + "\n<!-- ... truncated -->"
                    resolved_views[xml_id] = arch
                except Exception:
                    pass

        # Deprecations (no longer tracked at the field/method level)

    # Relevant data records (ir.cron, mail.template matching identified models)
    for _xml_id, rec in snapshot.data_records.items():
        if rec.model in ("ir.cron", "mail.template", "ir.actions.server"):
            # Check if any field value references identified models
            for field_val in rec.fields.values():
                if any(m in str(field_val) for m in extraction.models):
                    data_records.append(rec)
                    break
            if len(data_records) >= 20:
                break

    # Conventions
    conventions = _get_conventions(snapshot.version)

    # Similar module
    similar_module, similar_manifest = find_similar_module(snapshot, extraction)

    return Blueprint(
        version=snapshot.version,
        description=description,
        extraction=extraction,
        model_snapshots=model_snapshots,
        related_models=related_models,
        resolved_views=resolved_views,
        conventions=conventions,
        deprecations=deprecations,
        data_records=data_records,
        similar_module=similar_module,
        similar_module_manifest=similar_manifest,
        warnings=warnings,
    )


def find_similar_module(
    snapshot: VersionSnapshot,
    extraction: EntityExtraction,
) -> tuple[str | None, ModuleManifest | None]:
    """Find a similar module that could serve as an example.

    Looks for extension modules that inherit the same models — these are good
    examples of how to extend core models.
    """
    # Find modules that extend identified models but aren't core defining modules
    candidate_modules: dict[str, int] = {}  # module_name -> score

    for model_name in extraction.models:
        model = snapshot.get_model(model_name)
        if not model:
            continue

        core_modules = set(model.source_modules[:2])  # First 1-2 are usually core

        for src_module in model.source_modules:
            if src_module not in core_modules:
                candidate_modules[src_module] = candidate_modules.get(src_module, 0) + 1

    # Also try domain keyword matching
    if extraction.similar_domain:
        domain_lower = extraction.similar_domain.lower()
        for mod_name in snapshot.modules:
            if domain_lower in mod_name:
                candidate_modules[mod_name] = candidate_modules.get(mod_name, 0) + 2

    if not candidate_modules:
        return None, None

    # Pick the highest-scoring module
    best_module = max(candidate_modules, key=candidate_modules.get)
    manifest = snapshot.modules.get(best_module)

    return best_module, manifest


def _detect_task_type(desc_lower: str) -> str:
    """Detect task type from description keywords."""
    for task_type, keywords in TASK_TYPE_KEYWORDS.items():
        for kw in keywords:
            if kw in desc_lower:
                return task_type
    return "extend_existing"


def _extract_domain_keyword(desc_lower: str) -> str:
    """Extract a domain keyword for finding similar modules."""
    # Common domain keywords
    domain_keywords = [
        "discount",
        "approval",
        "shipping",
        "delivery",
        "warehouse",
        "inventory",
        "accounting",
        "payment",
        "subscription",
        "rental",
        "fleet",
        "maintenance",
        "helpdesk",
        "website",
        "ecommerce",
        "pos",
        "manufacturing",
        "quality",
        "planning",
        "timesheet",
        "expense",
        "recruitment",
        "appraisal",
        "survey",
        "sign",
        "documents",
        "marketing",
        "social",
        "knowledge",
        "loyalty",
        "coupon",
        "gift",
        "barcode",
        "iot",
        "voip",
    ]
    for kw in domain_keywords:
        if kw in desc_lower:
            return kw
    # Fallback: use first significant word
    words = desc_lower.split()
    stopwords = {"a", "an", "the", "to", "for", "in", "on", "add", "create", "make", "build", "new", "module", "odoo"}
    for w in words:
        if w not in stopwords and len(w) >= 4:
            return w
    return ""


def _get_conventions(version: str) -> str:
    """Get version-specific conventions text."""
    major = int(version.split(".")[0])
    lines = [f"## Conventions for Odoo {version}", ""]

    if major >= 17:
        lines.append('- Use `invisible="expr"`, `readonly="expr"`, `required="expr"` directly (NOT `attrs={}`)')
        lines.append("- Use `<list>` tag instead of `<tree>`")
    else:
        lines.append("- Use `attrs=\"{'invisible': [domain]}\"` syntax for view modifiers")
        lines.append("- Use `<tree>` tag for list views")

    if major >= 14:
        lines.append("- Use `@api.model_create_multi` for create overrides")
        lines.append("- Use `fields.Command` for One2many/Many2many write operations")

    if major >= 16:
        lines.append("- Use `web.assets_backend` for JS/CSS assets (not `web.assets_common`)")

    lines.append("- Always call `super()` in create/write/unlink/copy overrides")
    lines.append("- Use `self.env.ref('module.xml_id')` instead of hard-coded IDs")
    lines.append("- Wrap user-facing strings in `_()`")
    lines.append("- Many2one fields end with `_id`, One2many/Many2many with `_ids`")
    lines.append("- Boolean fields start with `is_` or `has_`")

    return "\n".join(lines)
