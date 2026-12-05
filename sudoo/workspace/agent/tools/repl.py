"""REPL tool: execute Python code in the shared persistent Odoo REPL."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sudoo.workspace.agent.repl import SharedREPL

logger = logging.getLogger(__name__)

REPL_SCHEMA = {
    "name": "repl",
    "description": (
        "Execute Python code in the persistent Odoo shell REPL. "
        "This is your primary tool for querying and inspecting the Odoo database. "
        "The REPL runs inside an Odoo shell session with full ORM access: "
        "env (Odoo environment), cr (database cursor), "
        "snapshots (preloaded version snapshots), kb (knowledge base), "
        "skills (skill registry with loaded YAML skills), "
        "and helper functions (model_info, count, sample, sql, "
        "installed_modules, field_info, method_source, list_methods). "
        "Variables persist between calls — store findings as variables and "
        "retrieve them in later calls. "
        "All agents (main agent and all sub-agents) share the same REPL namespace. "
        "Read-only: cr.commit() is disabled. "
        "Output is truncated at 3000 chars; variable metadata is always shown."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "Python code to execute in the REPL.",
            },
        },
        "required": ["code"],
    },
}


async def repl_execute(shared_repl: SharedREPL, code: str, **_: object) -> str:
    """Execute code in the shared REPL and return RLM-style constant-size output.

    Formats result as:
    - Error section (if execution raised an exception)
    - Output section (stdout, with truncation notice if applicable)
    - Variable metadata section (always shown, bounded size)

    Returns a single formatted string ready to send as a tool result.
    """
    if not shared_repl.connected:
        return "REPL is not connected. The kernel may not be running yet."

    try:
        result = await shared_repl.execute(code)
    except Exception as exc:
        logger.exception("repl_execute unexpected error")
        return f"REPL error: {exc}"

    output_parts: list[str] = []

    if result.error:
        output_parts.append(f"ERROR:\n{result.error}")

    if result.stdout:
        header = f"Output: (truncated to {len(result.stdout)} chars)" if result.truncated else "Output:"
        output_parts.append(f"{header}\n{result.stdout}")

    if result.stderr:
        output_parts.append(f"Stderr:\n{result.stderr}")

    if result.variables:
        lines = ["Variables in REPL namespace:"]
        for var in result.variables:
            lines.append(f"  {var.name}: {var.type_name} ({var.size}) — {var.preview}")
        output_parts.append("\n".join(lines))
    else:
        output_parts.append("Variables in REPL namespace: (none)")

    return "\n\n".join(output_parts) if output_parts else "(no output)"
