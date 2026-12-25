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
from sudoo.mcp.v2_tools import V2_TOOL_NAMES, V4Registry, register_v2_tools
from tests.view_tree import Source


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


async def test_questions_at_the_same_moment_get_their_own_answers(monkeypatch, tmp_path):
    """An assistant often asks several things at once, and every tool runs in a thread of its own."""
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    Source.with_sales(tmp_path).build()
    sales = FastMCP("test")
    register_v2_tools(sales, V4Registry(tmp_path / "cache"))
    answer_in_background(sales, V2_TOOL_NAMES)
    questions = [("odoo_search", {"query": name}) for name in ("sale", "order", "base", "order_form", "nothing")]
    questions += [("odoo_view", {"target": name}) for name in ("order", "base.no_form")]

    async with create_connected_server_and_client_session(sales) as client:

        async def ask(question: tuple[str, dict[str, str]]) -> str:
            tool, arguments = question
            return (await client.call_tool(tool, {"version": "19.0", **arguments})).content[0].text

        alone = [await ask(question) for question in questions]
        assert len(set(alone)) == len(questions)
        together = await asyncio.gather(*(ask(question) for question in questions * 30))
    assert together == alone * 30
