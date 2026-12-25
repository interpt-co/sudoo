"""The server over HTTP: only for who knows the password, and on this computer only unless told otherwise."""

from __future__ import annotations

import sys

import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

from sudoo.mcp import server as sudoo_server
from sudoo.mcp.network import PasswordGate, web_app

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
ACCEPT = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def client():
    server = FastMCP("test")
    app = PasswordGate(web_app(server, "streamable-http"), "right horse")
    with TestClient(app, base_url="http://localhost:8765") as client:
        yield client


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": "right horse"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer right horse battery"},
    ],
)
def test_nobody_gets_in_without_the_password(client, headers):
    for method, path in (("POST", "/mcp"), ("GET", "/mcp"), ("DELETE", "/mcp"), ("GET", "/")):
        answer = client.request(method, path, json=HELLO, headers={**ACCEPT, **headers})
        assert answer.status_code == 401
        assert "Authorization: Bearer <SUDOO_MCP_PASSWORD>" in answer.json()["error"]


@pytest.mark.parametrize("host", ["localhost:8765", "odoo-tools.example.com", "192.168.1.20:8765"])
def test_with_the_password_it_answers_under_every_name_of_the_server(client, host):
    headers = {**ACCEPT, "Authorization": "Bearer right horse", "Host": host}
    answer = client.post("/mcp", json=HELLO, headers=headers)
    assert answer.status_code == 200
    assert '"serverInfo"' in answer.text


def test_docker_can_see_that_the_server_runs(client):
    assert client.get("/healthz").json() == {"ok": True}


@pytest.fixture
def served(monkeypatch):
    """What main() would serve, and where."""
    calls = []
    monkeypatch.setattr(sudoo_server, "serve", lambda app, host, port, password: calls.append((host, port, password)))
    monkeypatch.setattr(sudoo_server, "mcp", FastMCP("test"))
    for name in ("PROFILE", "TRANSPORT", "HOST", "PORT", "PASSWORD"):
        monkeypatch.delenv(f"SUDOO_MCP_{name}", raising=False)
    return calls


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
def test_it_does_not_start_without_a_password(served, monkeypatch, capsys, transport):
    monkeypatch.setenv("SUDOO_MCP_TRANSPORT", transport)
    with pytest.raises(SystemExit) as end:
        sudoo_server.main([])
    assert end.value.code == 2
    assert served == []
    text = " ".join(capsys.readouterr().err.split())
    assert "Set SUDOO_MCP_PASSWORD, for example to " in text

    monkeypatch.setenv("SUDOO_MCP_PASSWORD", "right horse")
    sudoo_server.main([])
    assert served == [("127.0.0.1", 8765, "right horse")]


def test_it_listens_elsewhere_only_when_asked(served, monkeypatch):
    monkeypatch.setenv("SUDOO_MCP_PASSWORD", "right horse")
    monkeypatch.setenv("SUDOO_MCP_HOST", "0.0.0.0")
    sudoo_server.main(["--transport", "streamable-http"])
    sudoo_server.main(["--transport", "streamable-http", "--host", "10.0.0.5", "--port", "9000"])
    assert [(host, port) for host, port, _ in served] == [("0.0.0.0", 8765), ("10.0.0.5", 9000)]


def test_the_bridge_of_sudoo_cloud_needs_no_password_but_takes_one(served, monkeypatch):
    """It has only the lookups in public Odoo data. In Sudoo Cloud nothing else can reach it."""
    sudoo_server.main(["--transport", "http-bridge"])
    monkeypatch.setenv("SUDOO_MCP_PASSWORD", "right horse")
    sudoo_server.main(["--transport", "http-bridge"])
    assert served == [("127.0.0.1", 8765, ""), ("127.0.0.1", 8765, "right horse")]


def test_the_bridge_says_which_packages_are_missing(served, monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, "sudoo.mcp.http_bridge", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)
    with pytest.raises(SystemExit):
        sudoo_server.main(["--transport", "http-bridge"])
    assert 'uvx --from "sudoo[http]" sudoo-mcp --transport http-bridge' in capsys.readouterr().err
