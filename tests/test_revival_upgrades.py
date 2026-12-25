"""Unit tests for the revived sudoo-mcp & multi-model BYOK agent wrapper."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sudoo.workspace.agent.providers import (
    anthropic_history_to_openai,
    anthropic_tools_to_openai,
    detect_provider,
)
from sudoo.workspace.agent.tools import ROOT_ONLY_MCP_TOOLS, ToolRegistry
from sudoo.workspace.agent.tools.filesystem import read_file, write_file
from sudoo.workspace.agent.tools.web import validate_public_url


def test_multimodel_byok_provider_detection_and_translation():
    assert detect_provider("claude-sonnet-4-6") == "anthropic"
    assert detect_provider("gpt-4.1") == "openai"
    assert detect_provider("o4-mini") == "openai"
    assert detect_provider("gemini-2.5-pro") == "gemini"
    assert detect_provider("anthropic/claude-sonnet-4") == "openrouter"
    assert detect_provider("custom-model", explicit_provider="openrouter") == "openrouter"

    tools = anthropic_tools_to_openai(
        [{"name": "diff_model", "description": "Diff a model", "input_schema": {"type": "object", "properties": {}}}]
    )
    assert tools[0]["type"] == "function"
    assert tools[0]["function"]["name"] == "diff_model"

    history = [
        {"role": "user", "content": "Check sale.order"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Checking..."},
                {"type": "tool_use", "id": "tu_1", "name": "diff_model", "input": {"model": "sale.order"}},
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": [{"type": "text", "text": "ok"}]}],
        },
    ]
    oai = anthropic_history_to_openai("System prompt", history)
    assert oai[0] == {"role": "system", "content": "System prompt"}
    assert oai[2]["tool_calls"][0]["function"]["name"] == "diff_model"
    assert oai[3] == {"role": "tool", "tool_call_id": "tu_1", "content": "ok"}


async def test_subagent_tool_registry_strips_root_terminal_tools():
    fake_bridge = SimpleNamespace(
        get_tool_params=lambda: [
            {"name": "get_model", "description": "", "input_schema": {"type": "object"}},
            {"name": "signal_completion", "description": "", "input_schema": {"type": "object"}},
            {"name": "signal_failure", "description": "", "input_schema": {"type": "object"}},
            {"name": "submit_analysis", "description": "", "input_schema": {"type": "object"}},
        ],
        call_tool=AsyncMock(return_value=("ok", False)),
    )
    root_reg = ToolRegistry(mcp_bridge=fake_bridge, recursion_depth=0)
    root_names = {t["name"] for t in root_reg.get_all_tool_params()}
    assert ROOT_ONLY_MCP_TOOLS.issubset(root_names)
    assert "finish_subtask" not in root_names

    child_reg = root_reg.create_child_registry(1)
    child_names = {t["name"] for t in child_reg.get_all_tool_params()}
    assert not (child_names & ROOT_ONLY_MCP_TOOLS)
    assert "finish_subtask" in child_names
    assert "get_model" in child_names

    # Direct dispatch to signal_completion from child is blocked
    out, is_err = await child_reg.dispatch("signal_completion", {"summary": "bad"})
    assert is_err is True
    assert "finish_subtask" in out

    # finish_subtask succeeds safely
    out2, is_err2 = await child_reg.dispatch("finish_subtask", {"summary": "done"})
    assert is_err2 is False
    assert out2 == "done"


async def test_ssrf_and_workspace_path_confinement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for bad_url in (
        "file:///etc/passwd",
        "http://127.0.0.1:8069/web",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://localhost:8000/",
    ):
        with pytest.raises(ValueError):
            validate_public_url(bad_url)

    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret")

    monkeypatch.setenv("SUDOO_WORKSPACE_ROOT", str(ws))
    monkeypatch.setenv("SUDOO_ALLOWED_READ_ROOTS", "")

    # Allowed inside workspace
    res = await write_file(str(ws / "addon.py"), "x = 1\n")
    assert "Written 1 lines" in res
    txt = await read_file(str(ws / "addon.py"))
    assert "x = 1" in txt

    # Blocked outside workspace
    with pytest.raises(PermissionError):
        await read_file(str(outside))
    with pytest.raises(PermissionError):
        await write_file(str(outside), "overwrite")
