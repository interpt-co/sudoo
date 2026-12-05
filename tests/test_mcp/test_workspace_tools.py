"""Tests for workspace MCP tools helpers and environment detection."""

import asyncio
import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sudoo.mcp.workspace_tools import (
    _format_subprocess,
    _get_db_name,
    _get_version,
    _get_workspace_env,
)


class TestGetWorkspaceEnv:
    def test_reads_env_vars(self):
        with patch.dict("os.environ", {"DB_NAME": "testdb", "MODULE_NAME": "sale", "ODOO_VERSION": "17.0"}):
            env = _get_workspace_env()
            assert env["db_name"] == "testdb"
            assert env["module_name"] == "sale"
            assert env["odoo_version"] == "17.0"

    def test_missing_env_vars(self):
        with patch.dict("os.environ", {}, clear=True):
            env = _get_workspace_env()
            assert env["db_name"] == ""
            assert env["module_name"] == ""
            assert env["odoo_version"] == ""


class TestGetDbName:
    def test_returns_db_name(self):
        with patch.dict("os.environ", {"DB_NAME": "mydb"}):
            assert _get_db_name() == "mydb"

    def test_raises_when_missing(self):
        with patch.dict("os.environ", {}, clear=True), pytest.raises(RuntimeError, match="DB_NAME"):
            _get_db_name()


class TestGetVersion:
    def test_returns_env_version(self):
        with patch.dict("os.environ", {"ODOO_VERSION": "18.0", "DB_NAME": "test"}):
            assert _get_version() == "18.0"

    def test_falls_back_to_db_version(self):
        with (
            patch.dict("os.environ", {"ODOO_VERSION": "", "DB_NAME": "testdb"}),
            patch("sudoo.services.database.get_database_version", return_value="17.0"),
        ):
            assert _get_version() == "17.0"

    def test_returns_empty_when_no_info(self):
        with patch.dict("os.environ", {"ODOO_VERSION": "", "DB_NAME": ""}):
            assert _get_version() == ""


class TestFormatSubprocess:
    def test_success(self):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=b"OK", stderr=b"")
        output = _format_subprocess(result, "Test Op")
        assert "## Test Op" in output
        assert "Success" in output
        assert "OK" in output

    def test_failure(self):
        result = subprocess.CompletedProcess(args=[], returncode=1, stdout=b"", stderr=b"Error occurred")
        output = _format_subprocess(result, "Install")
        assert "Failed" in output
        assert "Error occurred" in output

    def test_truncates_long_output(self):
        long_output = b"x" * 10000
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=long_output, stderr=b"")
        output = _format_subprocess(result, "Long")
        assert "truncated" in output

    def test_handles_string_output(self):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout="string output", stderr="")
        output = _format_subprocess(result, "String")
        assert "string output" in output


class TestBuildSystemCommand:
    def test_basic_command(self):
        from sudoo.config import SudooConfig
        from sudoo.services.odoo_bin import build_system_command

        config = SudooConfig(
            system_odoo=True,
            system_addons_path="/opt/addons,/workspace",
            pg_host="localhost",
            pg_port=5432,
            pg_user="odoo",
            pg_password="odoo",
        )
        with (
            patch("sudoo.services.odoo_bin.get_config", return_value=config),
            patch("sudoo.services.odoo_bin.get_cwd_addon_paths", return_value=[]),
        ):
            cmd = build_system_command(database="testdb")
            assert cmd[0] == "odoo"
            assert "-d" in cmd
            assert "testdb" in cmd
            assert "--addons-path" in cmd
            assert "/opt/addons" in cmd[cmd.index("--addons-path") + 1]
            # Database connection parameters
            assert "--db_host" in cmd
            assert cmd[cmd.index("--db_host") + 1] == "localhost"
            assert "--db_port" in cmd
            assert cmd[cmd.index("--db_port") + 1] == "5432"
            assert "--db_user" in cmd
            assert cmd[cmd.index("--db_user") + 1] == "odoo"
            assert "--db_password" in cmd
            assert cmd[cmd.index("--db_password") + 1] == "odoo"

    def test_with_subcommand(self):
        from sudoo.config import SudooConfig
        from sudoo.services.odoo_bin import build_system_command

        config = SudooConfig(system_odoo=True)
        with (
            patch("sudoo.services.odoo_bin.get_config", return_value=config),
            patch("sudoo.services.odoo_bin.get_cwd_addon_paths", return_value=[]),
        ):
            cmd = build_system_command(database="testdb", subcommand="shell")
            assert cmd[1] == "shell"

    def test_with_extra_args(self):
        from sudoo.config import SudooConfig
        from sudoo.services.odoo_bin import build_system_command

        config = SudooConfig(system_odoo=True)
        with (
            patch("sudoo.services.odoo_bin.get_config", return_value=config),
            patch("sudoo.services.odoo_bin.get_cwd_addon_paths", return_value=[]),
        ):
            cmd = build_system_command(database="testdb", extra_args=["--stop-after-init"])
            assert "--stop-after-init" in cmd

    def test_merges_addons_paths(self):
        from sudoo.config import SudooConfig
        from sudoo.services.odoo_bin import build_system_command

        config = SudooConfig(system_odoo=True, system_addons_path="/system/addons")
        with (
            patch("sudoo.services.odoo_bin.get_config", return_value=config),
            patch("sudoo.services.odoo_bin.get_cwd_addon_paths", return_value=[Path("/cwd/addons")]),
        ):
            cmd = build_system_command(database="testdb", addons=[Path("/extra/addons")])
            addons_str = cmd[cmd.index("--addons-path") + 1]
            assert "/system/addons" in addons_str
            assert "/extra/addons" in addons_str
            assert "/cwd/addons" in addons_str


class TestRunOdooSystemMode:
    def test_run_odoo_uses_system_command(self):
        """run_odoo() should use build_system_command when system_odoo=True."""
        from sudoo.config import SudooConfig

        config = SudooConfig(system_odoo=True, system_addons_path="/opt/addons")
        mock_result = subprocess.CompletedProcess(args=[], returncode=0)

        with (
            patch("sudoo.services.odoo_bin.get_config", return_value=config),
            patch("sudoo.services.odoo_bin.get_cwd_addon_paths", return_value=[]),
            patch("subprocess.run", return_value=mock_result) as mock_run,
        ):
            from sudoo.services.odoo_bin import run_odoo

            run_odoo(version="17.0", database="testdb", print_command=False)
            mock_run.assert_called_once()
            cmd = mock_run.call_args[0][0]
            assert cmd[0] == "odoo"


class TestPromptUser:
    """Tests for the prompt_user MCP tool logic."""

    def _make_urlopen_mock(self, poll_responses):
        """Create a mock urlopen that handles POST (submit) and GET (poll) requests.

        poll_responses: list of dicts to return on successive GET /api/user-prompt-response calls.
        """
        call_count = {"get": 0}

        def fake_urlopen(req_or_url, **kwargs):
            url = req_or_url.full_url if hasattr(req_or_url, "full_url") else req_or_url
            if "user-prompt-response" in url:
                idx = min(call_count["get"], len(poll_responses) - 1)
                call_count["get"] += 1
                resp_data = json.dumps(poll_responses[idx]).encode()
                resp = MagicMock()
                resp.read.return_value = resp_data
                return resp
            else:
                # POST to /api/user-prompt — just succeed
                resp = MagicMock()
                resp.read.return_value = b'{"status":"ok"}'
                return resp

        return fake_urlopen

    def test_successful_confirm(self):
        """prompt_user returns the user's answer when answered."""
        from sudoo.mcp.workspace_tools import register_workspace_tools

        mcp_mock = MagicMock()
        tools = {}

        def capture_tool():
            def decorator(fn):
                tools[fn.__name__] = fn
                return fn

            return decorator

        mcp_mock.tool = capture_tool
        register_workspace_tools(mcp_mock)

        prompt_user_fn = tools["prompt_user"]

        fake_urlopen = self._make_urlopen_mock(
            [
                {"status": "pending"},
                {"status": "answered", "response": "yes"},
            ]
        )

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = asyncio.get_event_loop().run_until_complete(
                prompt_user_fn(question="Proceed?", prompt_type="confirm")
            )

        assert result == "yes"

    def test_timeout(self):
        """prompt_user returns 'timeout' when no response in time."""
        from sudoo.mcp.workspace_tools import register_workspace_tools

        mcp_mock = MagicMock()
        tools = {}

        def capture_tool():
            def decorator(fn):
                tools[fn.__name__] = fn
                return fn

            return decorator

        mcp_mock.tool = capture_tool
        register_workspace_tools(mcp_mock)

        prompt_user_fn = tools["prompt_user"]

        fake_urlopen = self._make_urlopen_mock([{"status": "pending"}])

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = asyncio.get_event_loop().run_until_complete(
                prompt_user_fn(question="Proceed?", prompt_type="confirm", timeout_seconds=1)
            )

        assert result == "timeout"

    def test_invalid_prompt_type(self):
        """prompt_user returns error for invalid prompt_type."""
        from sudoo.mcp.workspace_tools import register_workspace_tools

        mcp_mock = MagicMock()
        tools = {}

        def capture_tool():
            def decorator(fn):
                tools[fn.__name__] = fn
                return fn

            return decorator

        mcp_mock.tool = capture_tool
        register_workspace_tools(mcp_mock)

        prompt_user_fn = tools["prompt_user"]

        result = asyncio.get_event_loop().run_until_complete(prompt_user_fn(question="Q?", prompt_type="invalid"))

        assert "Error" in result
        assert "invalid" in result

    def test_select_requires_options(self):
        """prompt_user returns error when select type has no options."""
        from sudoo.mcp.workspace_tools import register_workspace_tools

        mcp_mock = MagicMock()
        tools = {}

        def capture_tool():
            def decorator(fn):
                tools[fn.__name__] = fn
                return fn

            return decorator

        mcp_mock.tool = capture_tool
        register_workspace_tools(mcp_mock)

        prompt_user_fn = tools["prompt_user"]

        result = asyncio.get_event_loop().run_until_complete(prompt_user_fn(question="Pick one", prompt_type="select"))

        assert "Error" in result
        assert "options" in result

    def test_cancelled(self):
        """prompt_user returns 'cancelled' when user cancels."""
        from sudoo.mcp.workspace_tools import register_workspace_tools

        mcp_mock = MagicMock()
        tools = {}

        def capture_tool():
            def decorator(fn):
                tools[fn.__name__] = fn
                return fn

            return decorator

        mcp_mock.tool = capture_tool
        register_workspace_tools(mcp_mock)

        prompt_user_fn = tools["prompt_user"]

        fake_urlopen = self._make_urlopen_mock(
            [
                {"status": "cancelled", "response": ""},
            ]
        )

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = asyncio.get_event_loop().run_until_complete(
                prompt_user_fn(question="Proceed?", prompt_type="confirm")
            )

        assert result == "cancelled"
