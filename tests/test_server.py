"""The MCP server: it starts as clients start it, offers the right tools, stays reachable and lets nobody else in."""

from __future__ import annotations

import asyncio
import json
import re
import sys
import threading
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from starlette.testclient import TestClient

from sudoo.mcp import background
from sudoo.mcp import server as sudoo_server
from sudoo.mcp.background import answer_in_background
from sudoo.mcp.cloud_tools import CLOUD_TOOL_NAMES, register_cloud_tools
from sudoo.mcp.network import PasswordGate, web_app
from sudoo.mcp.server import SUDOO_MCP_INSTRUCTIONS, TOOL_PROFILES
from sudoo.mcp.v2_tools import V2_TOOL_NAMES, V4Registry, register_v2_tools

REPOSITORY = Path(__file__).resolve().parent.parent
HELLO = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


async def test_the_command_in_the_mcp_registry_starts_the_server(tmp_path):
    """A client runs `uvx sudoo==<version>` and then the package arguments. It gets the lookups and the cloud tools."""
    entry = json.loads((REPOSITORY / "server.json").read_text())
    [package] = entry["packages"]
    version = re.search(r'^version = "(.+)"$', (REPOSITORY / "pyproject.toml").read_text(), re.MULTILINE)
    assert version and entry["version"] == package["version"] == version[1]
    command = StdioServerParameters(
        command=sys.executable,
        args=["-m", "sudoo", *(argument["value"] for argument in package["packageArguments"])],
        env={"HOME": str(tmp_path), "PYTHONPATH": str(REPOSITORY)},
    )
    async with stdio_client(command) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = {tool.name for tool in (await session.list_tools()).tools}
    assert names == TOOL_PROFILES["v2"] >= V2_TOOL_NAMES | CLOUD_TOOL_NAMES


@pytest.fixture
def served(monkeypatch):
    """A server that does not start: where it would listen, and with which password."""
    server, calls = FastMCP("test"), []
    register_v2_tools(server)
    register_cloud_tools(server)
    monkeypatch.setattr(sudoo_server, "mcp", server)
    monkeypatch.setattr(server, "run", lambda: None)
    monkeypatch.setattr(sudoo_server, "rag_is_installed", lambda: False)
    monkeypatch.setattr(sudoo_server._V4_REG, "renew_old_data", lambda: None)
    monkeypatch.setattr(sudoo_server, "serve", lambda app, host, port, password: calls.append((host, port, password)))
    return calls


def test_a_profile_leaves_only_its_own_tools(served, monkeypatch, capsys):
    monkeypatch.setenv("SUDOO_MCP_PROFILE", "nonsense")
    with pytest.raises(SystemExit):
        sudoo_server.main([])
    assert "Use one of: all, cloud, v2." in capsys.readouterr().err
    # An old profile that is gone gives the default tools.
    for profile, tools in (("upgrade", TOOL_PROFILES["v2"]), ("cloud", CLOUD_TOOL_NAMES)):
        sudoo_server.main(["--profile", profile])
        assert {tool.name for tool in sudoo_server.mcp._tool_manager.list_tools()} == tools


def test_texts_for_the_assistant_name_only_tools_that_it_has():
    """An assistant that is told to use a tool it does not have stops, or skips the step."""
    knowledge = REPOSITORY / "sudoo" / "knowledge"
    texts = [path.read_text(encoding="utf-8") for path in (*knowledge.glob("data/*.*"), *knowledge.glob("*.py"))]
    named = set(
        re.findall(r"\b(?:odoo|sudoo_cloud)_[a-z_]+(?=`|:|,| to | with )", "\n".join([SUDOO_MCP_INSTRUCTIONS, *texts]))
    )
    assert len(named) > 5
    assert named <= TOOL_PROFILES["v2"] | {"sudoo_cloud_"}


def test_over_the_network_nobody_gets_in_without_the_password():
    app = PasswordGate(web_app(FastMCP("test"), "streamable-http"), "right horse")
    accept = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://localhost:8765") as client:
        for given in (None, "Bearer wrong", "right horse", "Bearer ", "Bearer right horse battery"):
            headers = {**accept, **({"Authorization": given} if given else {})}
            for method, path in (("POST", "/mcp"), ("GET", "/mcp"), ("DELETE", "/mcp"), ("GET", "/")):
                assert client.request(method, path, json=HELLO, headers=headers).status_code == 401, (given, path)
        for host in ("localhost:8765", "odoo-tools.example.com"):  # under every name of the server
            headers = {**accept, "Authorization": "Bearer right horse", "Host": host}
            assert '"serverInfo"' in client.post("/mcp", json=HELLO, headers=headers).text
        assert client.get("/healthz").json() == {"ok": True}


def test_it_listens_on_this_computer_only_and_not_without_a_password(served, monkeypatch, capsys):
    for transport in ("streamable-http", "sse"):
        with pytest.raises(SystemExit):
            sudoo_server.main(["--transport", transport])
    assert served == [] and "Set SUDOO_MCP_PASSWORD" in capsys.readouterr().err
    # The bridge has only the lookups in public Odoo data, so it may start without one. It keeps the one it is given.
    sudoo_server.main(["--transport", "http-bridge"])
    monkeypatch.setenv("SUDOO_MCP_PASSWORD", "right horse")
    sudoo_server.main(["--transport", "http-bridge"])
    sudoo_server.main(["--transport", "streamable-http"])
    sudoo_server.main(["--transport", "streamable-http", "--host", "10.0.0.5", "--port", "9000"])
    here = ("127.0.0.1", 8765, "right horse")
    assert served == [("127.0.0.1", 8765, ""), here, here, ("10.0.0.5", 9000, "right horse")]


async def test_during_a_long_answer_the_server_still_talks_to_its_client(monkeypatch):
    """A client that hears nothing during a download takes the server for dead."""
    monkeypatch.setattr(background, "TELL_EVERY_S", 0.01)
    monkeypatch.setattr(background, "running_downloads", lambda: {"18.0": 0.4})
    slow, go, told = FastMCP("test"), threading.Event(), asyncio.Event()
    messages: list[str | None] = []

    @slow.tool()
    def lookup(name: str) -> str:
        assert go.wait(20)
        if name == "nothing":
            raise ValueError("there is nothing")
        return f"found {name}"

    async def note(_progress: float, _total: float | None, message: str | None) -> None:
        messages.append(message)
        told.set()

    answer_in_background(slow, ["lookup"])
    async with create_connected_server_and_client_session(slow) as client:
        answer = asyncio.ensure_future(client.call_tool("lookup", {"name": "order"}, progress_callback=note))
        await asyncio.wait_for(client.send_ping(), timeout=20)
        await asyncio.wait_for(told.wait(), timeout=20)
        assert not answer.done()
        go.set()
        assert (await answer).content[0].text == "found order"
        failed = await client.call_tool("lookup", {"name": "nothing"})
        assert failed.isError and "there is nothing" in failed.content[0].text
    assert messages[0] == "Downloading the data of Odoo 18.0 (40%), needed only once."
    for name in V2_TOOL_NAMES | CLOUD_TOOL_NAMES:
        assert sudoo_server.mcp._tool_manager.get_tool(name).is_async, name


async def test_questions_at_the_same_moment_get_their_own_answers(odoo):
    """An assistant often asks several things at once, and every tool runs in a thread of its own."""
    server = FastMCP("test")
    register_v2_tools(server, V4Registry(odoo().path.parent))
    answer_in_background(server, V2_TOOL_NAMES)
    questions = [("odoo_search", {"query": name}) for name in ("sale", "order", "base", "nothing")]
    questions += [("odoo_view", {"target": name}) for name in ("sale.order", "base.no_form")]

    async with create_connected_server_and_client_session(server) as client:

        async def ask(question: tuple[str, dict[str, str]]) -> str:
            tool, arguments = question
            return (await client.call_tool(tool, {"version": "19.0", **arguments})).content[0].text

        alone = [await ask(question) for question in questions]
        assert len(set(alone)) == len(questions)
        assert await asyncio.gather(*(ask(question) for question in questions * 10)) == alone * 10
