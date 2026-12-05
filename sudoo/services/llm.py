"""Claude API integration for intelligent code generation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sudoo.config import get_config
from sudoo.exceptions import LLMError

if TYPE_CHECKING:
    from sudoo.intelligence.fingerprint import RenameCandidate
    from sudoo.intelligence.reference_tracer import ModelRenameCandidate

ODOO_SYSTEM_PROMPT = """You are an expert Odoo developer with deep knowledge of:
- Odoo module structure and conventions (models, views, security, data)
- Python coding standards for Odoo (ORM API, field types, decorators)
- XML view definitions (form, list, search, kanban)
- Odoo migration patterns (pre/post/end migration scripts)
- JavaScript/OWL component architecture
- QWeb report templates

When generating code:
- Follow Odoo coding guidelines strictly
- Use proper field types and attributes
- Include proper docstrings and comments
- Generate well-structured XML with proper indentation
- Use xmlid naming conventions: module_name.view_model_name_view_type

When analyzing migrations:
- Identify breaking changes between versions
- Suggest the correct migration script type (pre/post/end)
- Use openupgrade utilities when available
- Handle data migration carefully to avoid data loss
"""


class LLMService:
    """Claude API integration for intelligent code generation."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        config = get_config()
        self._api_key = api_key or config.anthropic_api_key
        self._model = model or config.llm_model

        if not self._api_key:
            raise LLMError(
                "Anthropic API key not configured. "
                "Set ANTHROPIC_API_KEY environment variable or configure in ~/.config/sudoo/sudoo.cfg"
            )

    def _get_client(self):
        """Get an Anthropic client instance."""
        try:
            import anthropic

            return anthropic.Anthropic(api_key=self._api_key)
        except ImportError:
            raise LLMError("anthropic package not installed. Run: pip install anthropic") from None

    def _call(self, system: str, user_message: str, max_tokens: int = 4096) -> str:
        """Make a call to the Claude API."""
        client = self._get_client()
        try:
            response = client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user_message}],
            )
            return response.content[0].text
        except Exception as e:
            raise LLMError(f"Claude API error: {e}") from e

    def analyze_migration(self, module_data: dict, version_changes: dict, context: str = "") -> str:
        """Analyze complex migration cases using Claude."""
        system = ODOO_SYSTEM_PROMPT + "\n\nYou are analyzing an Odoo module migration."

        prompt = f"""Analyze this Odoo module for migration:

Module data:
{_format_dict(module_data)}

Known version changes:
{_format_dict(version_changes)}

{f"Additional context: {context}" if context else ""}

Provide:
1. List of all breaking changes affecting this module
2. Required migration steps (pre/post/end)
3. Code modifications needed
4. Risk assessment (high/medium/low) for each change
"""
        return self._call(system, prompt, max_tokens=8192)

    def generate_module_spec(self, description: str, version: str) -> str:
        """Generate a module specification from natural language."""
        system = ODOO_SYSTEM_PROMPT + f"\n\nYou are generating an Odoo {version} module specification."

        prompt = f"""Generate a detailed Odoo module specification from this description:

"{description}"

Target Odoo version: {version}

Return a JSON specification with:
- module_name (technical name, snake_case)
- display_name
- summary
- depends (list of Odoo module dependencies)
- models (list of model definitions with name, description, fields)
- views (list of view types needed per model)
- security_groups (if any custom groups needed)
- access_rules (list of ir.model.access entries)

Return ONLY valid JSON, no markdown code blocks."""
        return self._call(system, prompt, max_tokens=8192)

    def generate_model_code(self, spec: dict, version: str) -> str:
        """Generate Python model code from a specification."""
        system = ODOO_SYSTEM_PROMPT + f"\n\nGenerate Odoo {version} Python model code."

        prompt = f"""Generate Python model code for this specification:

{_format_dict(spec)}

Target Odoo version: {version}

Generate complete, production-ready Python code with:
- Proper imports
- Model class with _name, _description
- All fields with correct types and attributes
- Compute methods where specified
- Constraint methods where needed
- Proper method signatures and decorators

Return ONLY Python code, no markdown code blocks."""
        return self._call(system, prompt, max_tokens=8192)

    def generate_view_xml(self, model_info: dict, view_type: str, version: str) -> str:
        """Generate XML view definition from model information."""
        system = ODOO_SYSTEM_PROMPT + f"\n\nGenerate Odoo {version} XML view definition."

        prompt = f"""Generate a {view_type} view for this model:

{_format_dict(model_info)}

Target Odoo version: {version}

Generate complete XML with:
- Proper record element with xml_id
- Correct view type element ({"list" if view_type == "list" and int(version.split(".")[0]) >= 17 else view_type})
- All relevant fields
- Proper grouping and layout
- Search filters and group_by (for search views)

Return ONLY XML, no markdown code blocks."""
        return self._call(system, prompt)

    def explain_migration(self, changes: dict) -> str:
        """Generate a human-readable migration summary."""
        system = ODOO_SYSTEM_PROMPT

        prompt = f"""Generate a human-readable migration summary for these changes:

{_format_dict(changes)}

Write a clear, concise summary that a developer can use to understand:
1. What changed and why
2. What needs to be done manually
3. What was auto-generated
4. Any risks or caveats"""
        return self._call(system, prompt)

    def analyze_rename_candidates(self, candidates: list[RenameCandidate]) -> list[dict]:
        """Analyze rename candidates using the LLM.

        Returns a list of dicts: {"old": str, "new": str, "verdict": "rename"|"not_rename", "reasoning": str}
        """
        import json

        if not candidates:
            return []

        # Format each candidate
        sections = []
        for i, candidate in enumerate(candidates, 1):
            sections.append(f"--- Candidate {i} ---")
            sections.append(_format_field_context_for_llm(candidate))

        prompt = (
            f"Analyze these {len(candidates)} rename candidates. "
            "For each one, decide if it is a true field rename or not.\n\n"
            + "\n\n".join(sections)
            + "\n\nRespond with ONLY a JSON array."
        )

        response = self._call(RENAME_ANALYSIS_SYSTEM, prompt, max_tokens=4096)

        # Parse JSON response
        try:
            # Try to extract JSON from the response (handle markdown code blocks)
            text = response.strip()
            if text.startswith("```"):
                text = text.split("\n", 1)[1] if "\n" in text else text
                text = text.rsplit("```", 1)[0]
                text = text.strip()
            results = json.loads(text)
            if isinstance(results, list):
                return results
        except (json.JSONDecodeError, IndexError):
            pass

        # Fallback: return all as not_rename (conservative)
        return [
            {"old": c.old_field, "new": c.new_field, "verdict": "not_rename", "reasoning": "LLM parse failure"}
            for c in candidates
        ]

    def analyze_model_rename_candidates(self, candidates: list[ModelRenameCandidate]) -> list[dict]:
        """Analyze model rename candidates using the LLM.

        Returns a list of dicts: {"old": str, "new": str, "verdict": "rename"|"not_rename", "reasoning": str}
        """
        import json

        if not candidates:
            return []

        sections = []
        for i, candidate in enumerate(candidates, 1):
            sections.append(f"--- Candidate {i} ---")
            sections.append(_format_model_rename_for_llm(candidate))

        prompt = (
            f"Analyze these {len(candidates)} model rename candidates. "
            "For each one, decide if it is a true model rename or not.\n\n"
            + "\n\n".join(sections)
            + "\n\nRespond with ONLY a JSON array."
        )

        response = self._call(MODEL_RENAME_ANALYSIS_SYSTEM, prompt, max_tokens=4096)

        try:
            text = response.strip()
            if text.startswith("```"):
                text = text.split("\n", 1)[1] if "\n" in text else text
                text = text.rsplit("```", 1)[0]
                text = text.strip()
            results = json.loads(text)
            if isinstance(results, list):
                return results
        except (json.JSONDecodeError, IndexError):
            pass

        return [
            {"old": c.old_model, "new": c.new_model, "verdict": "not_rename", "reasoning": "LLM parse failure"}
            for c in candidates
        ]


MODEL_RENAME_ANALYSIS_SYSTEM = """You are an expert Odoo developer analyzing whether models were renamed between versions.

CRITICAL: False positives are MUCH worse than false negatives. A false positive model rename causes
data loss in migration scripts. It is ALWAYS better to say "not_rename" when uncertain.

For each candidate pair, you receive:
- Old model name and new model name
- Reference evidence: which stable fields/models changed their target from old to new
- Vote count: how many independent reference sites agree

A TRUE rename means:
- The model serves the SAME business purpose
- Multiple independent reference sites agree on the mapping
- The old model is gone and replaced by the new one

NOT a rename if:
- Models have different business purposes
- Evidence is weak or coincidental
- The models coexist in either version

Respond with a JSON array, one entry per candidate:
[{"old": "model.name", "new": "model.name", "verdict": "rename" | "not_rename", "reasoning": "brief explanation"}]
"""


RENAME_ANALYSIS_SYSTEM = """You are an expert Odoo developer analyzing whether fields were renamed between versions.

CRITICAL: False positives are MUCH worse than false negatives. A false positive rename causes data loss
in migration scripts — the wrong column gets renamed and real data is destroyed. It is ALWAYS better to
say "not_rename" when uncertain.

For each candidate pair, you receive:
- Model name
- Old field name and new field name
- Field type and comodel (for relational fields)
- @api.depends chains
- self.xxx references in compute methods
- Compute method source code (when available)
- Selection keys (for Selection fields)
- View participation (form, list, search, etc.)
- Reference tracing evidence (whether stable reference sites changed from old to new field)

A TRUE rename means:
- The field serves the SAME business purpose
- It references the SAME data/relationships
- The rename is intentional (e.g., clarifying naming, plural fix)
- Reference tracing evidence strongly supports the rename

NOT a rename if:
- Fields have different business purposes despite similar names
- They reference different comodels or data
- One is a computed field and the other is stored (unless compute logic is equivalent)
- The semantic context (depends, compute refs) is substantially different
- Reference tracing found NO evidence (anti-signal)

Respond with a JSON array, one entry per candidate:
[{"old": "field_name", "new": "field_name", "verdict": "rename" | "not_rename", "reasoning": "brief explanation"}]
"""


def _format_field_context_for_llm(candidate: RenameCandidate) -> str:
    """Format a rename candidate's context for LLM adjudication."""
    old = candidate.old_fingerprint
    new = candidate.new_fingerprint
    lines = [
        f"Model: {candidate.model}",
        f"Old field: {old.field_name} ({old.field_def.field_type}"
        + (f", comodel={old.field_def.comodel_name}" if old.field_def.comodel_name else "")
        + (f', string="{old.field_def.string}"' if old.field_def.string else "")
        + ")",
        f"New field: {new.field_name} ({new.field_def.field_type}"
        + (f", comodel={new.field_def.comodel_name}" if new.field_def.comodel_name else "")
        + (f', string="{new.field_def.string}"' if new.field_def.string else "")
        + ")",
    ]

    if old.context.depends_on or new.context.depends_on:
        lines.append(f"Old @api.depends: {old.context.depends_on}")
        lines.append(f"New @api.depends: {new.context.depends_on}")

    if old.context.compute_body_refs or new.context.compute_body_refs:
        lines.append(f"Old compute refs: {old.context.compute_body_refs}")
        lines.append(f"New compute refs: {new.context.compute_body_refs}")

    if old.context.selection_keys or new.context.selection_keys:
        lines.append(f"Old selection keys: {old.context.selection_keys}")
        lines.append(f"New selection keys: {new.context.selection_keys}")

    if old.context.view_refs or new.context.view_refs:
        lines.append(f"Old view types: {old.context.view_refs}")
        lines.append(f"New view types: {new.context.view_refs}")

    if old.context.compute_source:
        lines.append(f"Old compute source:\n{old.context.compute_source}")
    if new.context.compute_source:
        lines.append(f"New compute source:\n{new.context.compute_source}")

    # Include reference tracing evidence if available
    ref_score = candidate.scores.get("reference", 0.5)
    if ref_score != 0.5:  # Not neutral — tracing was performed
        if ref_score >= 0.7:
            lines.append(f"Reference tracing: EVIDENCE FOUND (score={ref_score:.1f})")
        else:
            lines.append("Reference tracing: NO evidence found (anti-signal)")

    lines.append(f"Algorithmic confidence score: {candidate.composite_score:.2f}")

    return "\n".join(lines)


def _format_model_rename_for_llm(candidate: ModelRenameCandidate) -> str:
    """Format a model rename candidate's context for LLM adjudication."""
    lines = [
        f"Old model: {candidate.old_model}",
        f"New model: {candidate.new_model}",
        f"Vote count: {candidate.vote_count}",
        f"Confidence: {candidate.confidence}",
    ]

    if candidate.evidence:
        lines.append("Reference evidence:")
        for ev in candidate.evidence:
            lines.append(f"  - [{ev.site_type}] {ev.site_key}: {ev.old_target} -> {ev.new_target}")

    return "\n".join(lines)


def _format_dict(d: dict) -> str:
    """Format a dict for inclusion in a prompt."""
    import json

    try:
        return json.dumps(d, indent=2, default=str)
    except (TypeError, ValueError):
        return str(d)
