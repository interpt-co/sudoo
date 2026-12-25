"""While one answer takes long, the server still talks to its client."""

from __future__ import annotations

import asyncio
import threading

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

from sudoo.mcp import background, server
from sudoo.mcp.background import answer_in_background
from sudoo.mcp.cloud_tools import CLOUD_TOOL_NAMES
from sudoo.mcp.v2_tools import V2_TOOL_NAMES


@pytest.fixture
def slow(monkeypatch):
    """A server with a tool that waits until it is let go, as a download does."""
    monkeypatch.setattr(background, "TELL_EVERY_S", 0.05)
    slow, go = FastMCP("test"), threading.Event()

    @slow.tool()
    def lookup(name: str, version: str = "19.0") -> str:
        """Look something up."""
        if not go.wait(20):
            raise TimeoutError
        if name == "nothing":
            raise ValueError("there is nothing")
        return f"{name} in {version}"

    answer_in_background(slow, ["lookup"])
    slow.go = go
    return slow


async def test_the_server_answers_a_ping_during_a_long_answer(slow, monkeypatch):
    monkeypatch.setattr(background, "running_downloads", lambda: {"18.0": 0.4, "19.0": 0.05})
    told: list[tuple[float, str | None]] = []

    async def note(progress: float, total: float | None, message: str | None) -> None:
        told.append((progress, message))

    async with create_connected_server_and_client_session(slow) as client:
        answer = asyncio.ensure_future(client.call_tool("lookup", {"name": "sale.order"}, progress_callback=note))
        await asyncio.wait_for(client.send_ping(), timeout=5)
        while len(told) < 2:
            await asyncio.sleep(0.02)
        assert not answer.done()
        slow.go.set()
        assert (await answer).content[0].text == "sale.order in 19.0"
    assert told[0] == (1, "Downloading the data of Odoo 18.0 (40%), Odoo 19.0 (5%), needed only once.")
    assert [count for count, _ in told] == sorted({count for count, _ in told})


async def test_arguments_and_errors_arrive_as_before(slow):
    slow.go.set()
    async with create_connected_server_and_client_session(slow) as client:
        schema = (await client.list_tools()).tools[0].inputSchema
        assert (schema["required"], sorted(schema["properties"])) == (["name"], ["name", "version"])
        result = await client.call_tool("lookup", {"name": "nothing"})
        assert result.isError
        assert "there is nothing" in result.content[0].text


def test_no_lookup_or_cloud_tool_runs_in_the_way_of_the_connection():
    for name in V2_TOOL_NAMES | CLOUD_TOOL_NAMES:
        tool = server.mcp._tool_manager.get_tool(name)
        assert tool.is_async, name
