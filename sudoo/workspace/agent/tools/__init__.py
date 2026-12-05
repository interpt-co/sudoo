"""Tool registry: built-in tools + MCP bridge tools."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sudoo.workspace.agent.mcp_bridge import MCPBridge
    from sudoo.workspace.agent.repl import SharedREPL

logger = logging.getLogger(__name__)

# Terminal platform tools that belong ONLY to the root session (depth == 0).
# Sub-agents must never inherit them, otherwise a child sub-agent could
# prematurely mark the entire parent session as complete or failed.
ROOT_ONLY_MCP_TOOLS: frozenset[str] = frozenset({"signal_completion", "signal_failure", "submit_analysis"})

FINISH_SUBTASK_SCHEMA = {
    "name": "finish_subtask",
    "description": (
        "Complete your delegated sub-task and return a concise summary to the parent agent. "
        "Make sure you already stored detailed findings in the shared REPL variable."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {
                "type": "string",
                "description": "Concise summary of what you accomplished and where findings were stored.",
            }
        },
        "required": ["summary"],
    },
}


async def finish_subtask(summary: str = "", **_: object) -> str:
    """Safe local completion signal for child sub-agents (never terminates parent session)."""
    return summary or "Sub-task finished."


class ToolRegistry:
    """Combines built-in tool handlers with MCP bridge tools.

    Built-in tools are registered based on what context is available:
    - Core tools (bash, read, write, edit, glob, grep, ls, web_fetch) are always registered.
    - ``repl`` is registered only if ``shared_repl`` is provided.
    - ``delegate`` is registered only if ``recursion_depth < max_recursion_depth``.

    The ``dispatch()`` method injects the required context into special tools:
    - ``repl`` receives ``shared_repl`` as its first positional argument.
    - ``delegate`` receives all delegation context as keyword arguments.
    """

    def __init__(
        self,
        mcp_bridge: MCPBridge | None = None,
        # SharedREPL for repl tool injection:
        shared_repl: SharedREPL | None = None,
        # Delegation support:
        budget_tracker: Any | None = None,
        broadcaster: Any | None = None,
        recursion_depth: int = 0,
        max_recursion_depth: int = 3,
        agent_id: str = "main",
    ) -> None:
        self._mcp_bridge = mcp_bridge
        self._shared_repl = shared_repl
        self._budget_tracker = budget_tracker
        self._broadcaster = broadcaster
        self._recursion_depth = recursion_depth
        self._max_recursion_depth = max_recursion_depth
        self._agent_id = agent_id

        self._builtin_handlers: dict[str, Any] = {}
        self._builtin_schemas: list[dict] = []
        self._register_builtins()

    def _register_builtins(self) -> None:
        from sudoo.workspace.agent.tools.bash import BASH_SCHEMA, bash
        from sudoo.workspace.agent.tools.filesystem import (
            EDIT_SCHEMA,
            GLOB_SCHEMA,
            GREP_SCHEMA,
            LS_SCHEMA,
            READ_SCHEMA,
            WRITE_SCHEMA,
            edit_file,
            glob_files,
            grep_files,
            ls_dir,
            read_file,
            write_file,
        )
        from sudoo.workspace.agent.tools.web import WEB_FETCH_SCHEMA, web_fetch

        self._builtin_handlers = {
            "bash": bash,
            "read": read_file,
            "write": write_file,
            "edit": edit_file,
            "glob": glob_files,
            "grep": grep_files,
            "ls": ls_dir,
            "web_fetch": web_fetch,
        }
        self._builtin_schemas = [
            BASH_SCHEMA,
            READ_SCHEMA,
            WRITE_SCHEMA,
            EDIT_SCHEMA,
            GLOB_SCHEMA,
            GREP_SCHEMA,
            LS_SCHEMA,
            WEB_FETCH_SCHEMA,
        ]

        # Register repl tool if a SharedREPL instance is provided
        if self._shared_repl is not None:
            from sudoo.workspace.agent.tools.repl import REPL_SCHEMA, repl_execute

            self._builtin_handlers["repl"] = repl_execute
            self._builtin_schemas.append(REPL_SCHEMA)

        # Register delegate tool only when we have not reached the recursion limit
        if self._recursion_depth < self._max_recursion_depth:
            from sudoo.workspace.agent.tools.delegate import DELEGATE_SCHEMA, delegate_to_subagent

            self._builtin_handlers["delegate"] = delegate_to_subagent
            self._builtin_schemas.append(DELEGATE_SCHEMA)

        # Register safe local finish_subtask tool for child sub-agents (depth > 0)
        if self._recursion_depth > 0:
            self._builtin_handlers["finish_subtask"] = finish_subtask
            self._builtin_schemas.append(FINISH_SUBTASK_SCHEMA)

    def get_all_tool_params(self) -> list[dict]:
        """Return all tool schemas (built-ins + MCP) as Anthropic ToolParam dicts."""
        params = list(self._builtin_schemas)
        if self._mcp_bridge:
            mcp_params = self._mcp_bridge.get_tool_params()
            if self._recursion_depth > 0:
                mcp_params = [t for t in mcp_params if t.get("name") not in ROOT_ONLY_MCP_TOOLS]
            params.extend(mcp_params)
        return params

    def create_child_registry(self, child_depth: int) -> ToolRegistry:
        """Create a ToolRegistry for a child sub-agent.

        The child shares the same MCP bridge, SharedREPL, BudgetTracker, and
        EventBroadcaster as the parent. Its ``recursion_depth`` is set to
        ``child_depth``. If ``child_depth >= max_recursion_depth``, the
        ``delegate`` tool is not registered, preventing infinite recursion.

        Args:
            child_depth: The recursion depth to assign to the child registry.

        Returns:
            A new ToolRegistry configured for the child sub-agent.
        """
        return ToolRegistry(
            mcp_bridge=self._mcp_bridge,
            shared_repl=self._shared_repl,
            budget_tracker=self._budget_tracker,
            broadcaster=self._broadcaster,
            recursion_depth=child_depth,
            max_recursion_depth=self._max_recursion_depth,
            agent_id=self._agent_id,
        )

    async def dispatch(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Dispatch a tool call. Returns (output_str, is_error).

        Special tools receive injected context:
        - ``repl``: receives ``shared_repl`` as first positional argument.
        - ``delegate``: receives full delegation context as keyword arguments.
        - All others: called with ``**arguments`` only.
        """
        if name in self._builtin_handlers:
            handler = self._builtin_handlers[name]
            try:
                if name == "repl":
                    result = await handler(self._shared_repl, **arguments)
                elif name == "delegate":
                    result = await handler(
                        tool_registry_factory=self.create_child_registry,
                        budget_tracker=self._budget_tracker,
                        broadcaster=self._broadcaster,
                        current_depth=self._recursion_depth,
                        max_depth=self._max_recursion_depth,
                        parent_agent_id=self._agent_id,
                        **arguments,
                    )
                else:
                    result = await handler(**arguments)
                return str(result), False
            except Exception as exc:
                logger.exception("Built-in tool %s failed", name)
                return f"Tool error: {exc}", True
        elif self._mcp_bridge:
            if self._recursion_depth > 0 and name in ROOT_ONLY_MCP_TOOLS:
                return (
                    f"Tool '{name}' is restricted to the root session. "
                    f"Use 'finish_subtask' to complete your delegated sub-task instead.",
                    True,
                )
            return await self._mcp_bridge.call_tool(name, arguments)
        else:
            return f"Unknown tool: {name}", True
