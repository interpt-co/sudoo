"""Claude API integration for intelligent code generation."""

from __future__ import annotations

from sudoo.config import get_config
from sudoo.exceptions import LLMError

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


def _format_dict(d: dict) -> str:
    """Format a dict for inclusion in a prompt."""
    import json

    try:
        return json.dumps(d, indent=2, default=str)
    except (TypeError, ValueError):
        return str(d)
