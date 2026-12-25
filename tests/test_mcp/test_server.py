"""Which tools an assistant gets, and that every tool it is told about is there."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

from sudoo.mcp import server as sudoo_server
from sudoo.mcp.cloud_tools import register_cloud_tools
from sudoo.mcp.server import SUDOO_MCP_INSTRUCTIONS, TOOL_PROFILES, apply_tool_profile
from sudoo.mcp.v2_tools import register_v2_tools
from sudoo.mcp.workspace_tools import register_workspace_tools

REPOSITORY = Path(__file__).resolve().parents[2]


@pytest.fixture
def server() -> FastMCP:
    server = FastMCP("test")
    register_workspace_tools(server)
    register_v2_tools(server)
    register_cloud_tools(server)
    return server


@pytest.fixture
def started(monkeypatch, server):
    """Runs main() with a server that does not start, and returns the tools that it would offer."""
    monkeypatch.setattr(sudoo_server, "mcp", server)
    monkeypatch.setattr(server, "run", lambda: None)
    monkeypatch.setattr(sudoo_server._V4_REG, "renew_old_data", lambda: None)
    monkeypatch.setattr(sudoo_server, "rag_is_installed", lambda: False)
    for name in ("PROFILE", "TRANSPORT", "HOST", "PORT"):
        monkeypatch.delenv(f"SUDOO_MCP_{name}", raising=False)

    def start(*arguments: str) -> set[str]:
        sudoo_server.main(list(arguments))
        return {tool.name for tool in server._tool_manager.list_tools()}

    return start


def test_every_profile_offers_only_tools_that_exist(server):
    offered = {tool.name for tool in server._tool_manager.list_tools()}
    for profile, tools in TOOL_PROFILES.items():
        assert (tools or offered) <= offered, profile


def test_a_profile_leaves_only_its_own_tools(server):
    assert apply_tool_profile(server, "cloud") == sorted(TOOL_PROFILES["cloud"])


@pytest.mark.parametrize(("old", "new"), [("upgrade", "v2"), ("intelligence", "v2"), ("dev", "v2_dev")])
def test_a_client_that_asks_for_a_removed_profile_still_gets_its_tools(started, old, new):
    assert started("--profile", old) == TOOL_PROFILES[new]


def test_the_profile_of_the_settings_is_checked_too(started, monkeypatch, capsys):
    monkeypatch.setenv("SUDOO_MCP_PROFILE", "dev")
    assert started() == TOOL_PROFILES["v2_dev"]
    monkeypatch.setenv("SUDOO_MCP_PROFILE", "nonsense")
    with pytest.raises(SystemExit):
        started()
    assert "unknown profile 'nonsense'. Use one of: all, cloud, v2, v2_dev, workspace." in capsys.readouterr().err


def test_the_readme_names_the_profiles_that_exist():
    row = next(line for line in (REPOSITORY / "README.md").read_text().splitlines() if "`SUDOO_MCP_PROFILE`" in line)
    named = set(re.findall(r"`(\w+)`", row.split("|")[3]))
    assert named == set(TOOL_PROFILES)


def test_texts_for_the_assistant_name_only_tools_of_the_default_profile():
    """An assistant that is told to use a tool it does not have stops, or skips the step."""
    texts = [SUDOO_MCP_INSTRUCTIONS]
    knowledge = REPOSITORY / "sudoo" / "knowledge"
    texts += [path.read_text(encoding="utf-8") for path in (*knowledge.glob("data/*.*"), *knowledge.glob("*.py"))]
    named = set()
    for text in texts:
        named |= set(re.findall(r"\b((?:odoo|sudoo_cloud)_[a-z_]+)(?=`|:|,| to | with )", text))
        named |= set(re.findall(r"\b[Uu]se `([a-z]+_[a-z_]+)` (?:tool|on|with|to see)\b", text))
        named |= set(re.findall(r"\b[Rr]un ([a-z]+_[a-z_]+)\b", text))
    assert named
    assert named <= TOOL_PROFILES["v2"] | {"sudoo_cloud_"}


async def test_the_upgrade_documents_can_be_read():
    for name in re.findall(r"\b[a-z]+_[a-z_]+\b", sudoo_server.get_knowledge_resource.__doc__ or ""):
        text = next(iter(await sudoo_server.mcp.read_resource(f"sudoo://knowledge/{name}"))).content
        assert text.startswith("#"), name
    text = next(iter(await sudoo_server.mcp.read_resource("sudoo://knowledge/no_such_document"))).content
    assert "Available: " in text


def test_the_rag_tools_come_only_with_their_packages_and_without_loading_them(started, monkeypatch):
    import sys

    monkeypatch.setattr(sudoo_server, "rag_is_installed", lambda: True)
    assert "rag_search" not in started("--profile", "v2")
    monkeypatch.setattr(sudoo_server, "mcp", (every := FastMCP("all")))
    monkeypatch.setattr(every, "run", lambda: None)
    started("--profile", "all")
    assert {tool.name for tool in every._tool_manager.list_tools()} == {"rag_search", "rag_status"}
    assert "sentence_transformers" not in sys.modules
