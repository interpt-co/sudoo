"""MCP bridge: launches MCP subprocess servers and proxies tool calls."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import AsyncExitStack
from typing import Any

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT = 15.0  # seconds per MCP server connection
CLEANUP_TIMEOUT = 5.0  # seconds for subprocess cleanup after timeout


async def _safe_close_stack(stack: AsyncExitStack, name: str) -> None:
    """Close an AsyncExitStack with a timeout to prevent hanging on subprocess cleanup."""
    try:
        await asyncio.wait_for(stack.aclose(), timeout=CLEANUP_TIMEOUT)
    except asyncio.TimeoutError:
        logger.warning("Cleanup timed out for MCP server '%s' — subprocess may be orphaned", name)
    except Exception:
        logger.debug("Error during cleanup of MCP server '%s'", name, exc_info=True)


class MCPBridge:
    """Manages connections to one or more MCP subprocess servers."""

    def __init__(self) -> None:
        self._sessions: dict[str, Any] = {}  # name → mcp.ClientSession
        self._tool_map: dict[str, str] = {}  # tool_name → server_name
        self._tool_schemas: list[dict] = []
        self._exit_stack = AsyncExitStack()

    async def connect(self, name: str, command: list[str], env: dict[str, str] | None = None) -> None:
        """Start an MCP subprocess server and list its tools."""
        local_stack = AsyncExitStack()
        try:
            from mcp import ClientSession
            from mcp.client.stdio import StdioServerParameters, stdio_client

            merged_env = {**os.environ, **(env or {})}
            server_params = StdioServerParameters(
                command=command[0],
                args=command[1:],
                env=merged_env,
            )

            async def _do_connect():
                read, write = await local_stack.enter_async_context(stdio_client(server_params))
                session = await local_stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                return session, await session.list_tools()

            try:
                session, tools_result = await asyncio.wait_for(_do_connect(), timeout=CONNECT_TIMEOUT)
            except asyncio.TimeoutError:
                await _safe_close_stack(local_stack, name)
                logger.warning("Timeout (%.0fs) connecting to MCP server '%s'", CONNECT_TIMEOUT, name)
                return
            except Exception as exc:
                await _safe_close_stack(local_stack, name)
                logger.warning("Failed to connect MCP server '%s': %s", name, exc)
                return

            for tool in tools_result.tools:
                self._tool_map[tool.name] = name
                schema = tool.inputSchema if hasattr(tool, "inputSchema") else {"type": "object", "properties": {}}
                if not isinstance(schema, dict):
                    schema = {"type": "object", "properties": {}}
                self._tool_schemas.append(
                    {
                        "name": tool.name,
                        "description": tool.description or "",
                        "input_schema": schema,
                    }
                )

            self._sessions[name] = session
            # Transfer ownership to the main exit stack so cleanup runs on close()
            self._exit_stack.push_async_callback(local_stack.aclose)
            logger.info("MCP server '%s' connected with %d tools", name, len(tools_result.tools))

        except Exception as exc:
            await _safe_close_stack(local_stack, name)
            logger.warning("Failed to connect MCP server '%s': %s", name, exc)

    def get_tool_params(self) -> list[dict]:
        return list(self._tool_schemas)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Call a tool on the appropriate MCP server. Returns (output, is_error)."""
        server_name = self._tool_map.get(name)
        if not server_name or server_name not in self._sessions:
            return f"MCP tool not found: {name}", True

        session = self._sessions[server_name]
        try:
            result = await session.call_tool(name, arguments)
            parts = []
            for item in result.content or []:
                if hasattr(item, "text"):
                    parts.append(item.text)
                else:
                    parts.append(str(item))
            output = "\n".join(parts)
            is_error = bool(getattr(result, "isError", False))
            return output, is_error
        except Exception as exc:
            logger.exception("MCP tool call failed: %s", name)
            return f"MCP tool error: {exc}", True

    async def close(self) -> None:
        await self._exit_stack.aclose()
        self._sessions.clear()
        self._tool_map.clear()
        self._tool_schemas.clear()


async def connect_default_mcp_servers(bridge: MCPBridge) -> None:
    """Connect the standard workspace MCP servers. Individual failures are non-fatal."""
    servers = [
        (
            "sudoo",
            ["/opt/sudoo-venv/bin/sudoo-mcp"],
            {
                "DB_NAME": os.environ.get("DB_NAME", ""),
                "MODULE_NAME": os.environ.get("MODULE_NAME", ""),
                "ODOO_VERSION": os.environ.get("ODOO_VERSION", "18.0"),
                "SUDOO_CONFIG_DIR": "/home/odoo/.config/sudoo",
                "ODOO_SOURCE_PATH": "/odoo-source",
            },
        ),
        (
            "mcp-git",
            ["/opt/sudoo-venv/bin/mcp-server-git", "--repository", "/workspace/src"],
            None,
        ),
        (
            "playwright",
            ["/opt/run-playwright-mcp.sh"],
            None,
        ),
    ]

    tasks = [bridge.connect(name, cmd, env) for name, cmd, env in servers]
    await asyncio.gather(*tasks, return_exceptions=True)
