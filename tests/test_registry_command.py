"""The command that MCP clients build from server.json starts the server."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from typer.testing import CliRunner

from sudoo.cli import app

REPOSITORY = Path(__file__).resolve().parent.parent


async def test_the_command_in_the_mcp_registry_starts_the_server(tmp_path):
    """A client runs `uvx sudoo==<version>` and then the package arguments."""
    package = json.loads((REPOSITORY / "server.json").read_text())["packages"][0]
    assert (package["identifier"], package["runtimeHint"], package.get("runtimeArguments")) == ("sudoo", "uvx", None)
    arguments = [argument["value"] for argument in package["packageArguments"]]
    command = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from sudoo.cli import app; app()", *arguments],
        env={"HOME": str(tmp_path), "PYTHONPATH": str(REPOSITORY)},
    )
    async with stdio_client(command) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = {tool.name for tool in (await session.list_tools()).tools}
    assert "odoo_search" in names


def test_the_registry_entry_names_the_version_of_the_package():
    entry = json.loads((REPOSITORY / "server.json").read_text())
    project = re.search(r'^version = "(.+)"$', (REPOSITORY / "pyproject.toml").read_text(), re.MULTILINE)
    assert project and [entry["version"], entry["packages"][0]["version"]] == [project[1]] * 2


def test_the_mcp_command_takes_the_options_of_the_server(monkeypatch):
    given = []
    monkeypatch.setattr("sudoo.mcp.server.main", given.append)
    for arguments in (["--profile", "cloud"], ["--help"], []):
        assert CliRunner().invoke(app, ["mcp", *arguments]).exit_code == 0
    assert given == [["--profile", "cloud"], ["--help"], []]
