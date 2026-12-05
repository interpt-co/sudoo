"""Tests for workspace template rendering."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sudoo.workspace.context import WorkspaceContext
from sudoo.workspace.templates import render_workspace


@pytest.fixture
def mock_config():
    from sudoo.config import SudooConfig

    cfg = SudooConfig(
        odoo_source_path=Path("/tmp/fake-odoo"),
        anthropic_api_key="test-key",
    )
    with patch("sudoo.workspace.context.get_config", return_value=cfg):
        yield cfg


def _make_ctx(tmp_path, **overrides):
    defaults = {
        "task_type": "scaffold",
        "task_description": "delivery zones module",
        "odoo_version": "19.0",
        "odoo_source_path": tmp_path / "odoo",
        "workspace_dir": tmp_path / ".sudoo-workspace",
        "anthropic_api_key": "test-key-123",
    }
    defaults.update(overrides)
    return WorkspaceContext(**defaults)


class TestRenderWorkspace:
    def test_creates_workspace_dir(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        ws = render_workspace(ctx)
        assert ws.is_dir()

    def test_renders_docker_compose(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert "workspace:" in compose
        assert "sudoo_workspace" in compose

    def test_renders_odoo_conf(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        conf = (ctx.workspace_dir / "odoo.conf").read_text()
        assert "db_host = localhost" in conf
        assert "sudoo_workspace" in conf

    def test_renders_claude_json(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        content = (ctx.workspace_dir / "claude.json").read_text()
        assert "sudoo-mcp" in content
        assert "playwright" in content

    def test_renders_claude_md(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        content = (ctx.workspace_dir / "CLAUDE.md").read_text()
        assert "delivery zones module" in content
        assert "scaffold" in content
        assert "19.0" in content

    def test_renders_claude_md_migrate(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, task_type="migrate", from_version="18.0", to_version="19.0")
        render_workspace(ctx)
        content = (ctx.workspace_dir / "CLAUDE.md").read_text()
        assert "18.0" in content
        assert "19.0" in content
        assert "migrate" in content.lower() or "Migration" in content

    def test_copies_dockerfile(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        assert (ctx.workspace_dir / "Dockerfile.workspace").is_file()

    def test_copies_entrypoint(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        content = (ctx.workspace_dir / "entrypoint.sh").read_text()
        assert "#!/bin/bash" in content

    def test_copies_static_files(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        for f in [
            "prompt_server.py",
            "xstartup-browser.sh",
            "run-playwright-mcp.sh",
            "screencast-relay.js",
            "file-explorer.html",
        ]:
            assert (ctx.workspace_dir / f).is_file(), f"Missing: {f}"

    def test_copies_ui_directory(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        ui_dir = ctx.workspace_dir / "ui"
        assert ui_dir.is_dir()
        assert (ui_dir / "index.html").is_file()
        assert (ui_dir / "style.css").is_file()
        assert (ui_dir / "app.js").is_file()

    def test_docker_compose_ports(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, screencast_port=16080, ui_port=16090)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert "16080:6080" in compose
        assert "16090:6090" in compose

    def test_docker_compose_dump_mount(self, tmp_path, mock_config):
        dump = tmp_path / "test.sql"
        dump.write_text("SELECT 1;")
        ctx = _make_ctx(tmp_path, dump_path=dump)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert "dump_file" in compose

    def test_docker_compose_no_dump(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, dump_path=None)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        # No dump mount line when no dump
        assert "/opt/dump_file" not in compose

    def test_docker_compose_module_mount_readonly(self, tmp_path, mock_config):
        """Module is mounted read-only to staging path (entrypoint copies to /workspace)."""
        module = tmp_path / "my_module"
        module.mkdir()
        (module / "__manifest__.py").write_text("{}")
        ctx = _make_ctx(tmp_path, module_path=module)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert f"{module}:/opt/module-src:ro" in compose
        # Should NOT bind-mount directly to /workspace (entrypoint copies instead)
        assert f"{module}:/workspace/my_module" not in compose

    def test_docker_compose_no_module_mount(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, module_path=None)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert "/opt/module-src" not in compose

    def test_docker_compose_odoo_source_mount(self, tmp_path, mock_config):
        """Odoo source path is mounted read-only for MCP analysis tools."""
        odoo_src = tmp_path / "odoo-sources"
        odoo_src.mkdir()
        ctx = _make_ctx(tmp_path, odoo_source_path=odoo_src)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert f"{odoo_src}:/odoo-source" in compose

    def test_idempotent_render(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        render_workspace(ctx)  # Should not fail on second render
        assert (ctx.workspace_dir / "docker-compose.yml").is_file()

    def test_merges_host_claude_auth(self, tmp_path, mock_config):
        """Host ~/.claude.json OAuth tokens are merged into workspace claude.json."""
        fake_home = tmp_path / "fakehome"
        fake_home.mkdir()
        host_config = {
            "oauthAccount": {"accessToken": "at_xxx", "refreshToken": "rt_xxx"},
            "mcpServers": {"host-tool": {"command": "host-cmd"}},
            "someOtherSetting": True,
        }
        (fake_home / ".claude.json").write_text(json.dumps(host_config))

        ctx = _make_ctx(tmp_path)
        import sudoo.workspace.templates as tpl

        with patch.object(tpl, "HOST_CLAUDE_JSON", fake_home / ".claude.json"):
            render_workspace(ctx)

        result = json.loads((ctx.workspace_dir / "claude.json").read_text())
        # Auth data from host is preserved
        assert result["oauthAccount"]["accessToken"] == "at_xxx"
        assert result["someOtherSetting"] is True
        # Workspace MCP servers override host ones
        assert "sudoo" in result["mcpServers"]
        assert "playwright" in result["mcpServers"]
        # Host MCP servers are also kept
        assert "host-tool" in result["mcpServers"]

    def test_pre_trusts_workspace_directory(self, tmp_path, mock_config):
        """Container work directories are pre-trusted in claude.json."""
        ctx = _make_ctx(tmp_path)
        import sudoo.workspace.templates as tpl

        with patch.object(tpl, "HOST_CLAUDE_JSON", tmp_path / "nonexistent" / ".claude.json"):
            render_workspace(ctx)

        result = json.loads((ctx.workspace_dir / "claude.json").read_text())
        assert result["projects"]["/workspace"]["hasTrustDialogAccepted"] is True

    def test_pre_trusts_module_directory(self, tmp_path, mock_config):
        """Module work directory is pre-trusted when module_path is set."""
        module = tmp_path / "my_module"
        module.mkdir()
        (module / "__manifest__.py").write_text("{}")
        ctx = _make_ctx(tmp_path, module_path=module)
        import sudoo.workspace.templates as tpl

        with patch.object(tpl, "HOST_CLAUDE_JSON", tmp_path / "nonexistent" / ".claude.json"):
            render_workspace(ctx)

        result = json.loads((ctx.workspace_dir / "claude.json").read_text())
        assert result["projects"]["/workspace/my_module"]["hasTrustDialogAccepted"] is True
        assert result["projects"]["/workspace"]["hasTrustDialogAccepted"] is True

    def test_no_host_claude_json(self, tmp_path, mock_config):
        """Workspace claude.json still has trust entries when host file doesn't exist."""
        ctx = _make_ctx(tmp_path)
        import sudoo.workspace.templates as tpl

        with patch.object(tpl, "HOST_CLAUDE_JSON", tmp_path / "nonexistent" / ".claude.json"):
            render_workspace(ctx)

        result = json.loads((ctx.workspace_dir / "claude.json").read_text())
        # Only workspace MCP servers, no auth
        assert "sudoo" in result["mcpServers"]
        assert "oauthAccount" not in result
        # But trust is still set
        assert result["projects"]["/workspace"]["hasTrustDialogAccepted"] is True

    def test_copies_claude_credentials(self, tmp_path, mock_config):
        """OAuth credentials file is copied to workspace."""
        fake_home = tmp_path / "fakehome"
        fake_home.mkdir()
        (fake_home / ".claude").mkdir()
        (fake_home / ".claude" / ".credentials.json").write_text('{"claudeAiOauth": {"accessToken": "sk-ant-xxx"}}')

        ctx = _make_ctx(tmp_path)
        import sudoo.workspace.templates as tpl

        with patch.object(tpl, "HOST_CLAUDE_CREDENTIALS", fake_home / ".claude" / ".credentials.json"):
            render_workspace(ctx)

        creds = ctx.workspace_dir / "claude-credentials.json"
        assert creds.is_file()
        result = json.loads(creds.read_text())
        assert result["claudeAiOauth"]["accessToken"] == "sk-ant-xxx"

    def test_copies_sudoo_source(self, tmp_path, mock_config):
        """sudoo-src/ directory is created in workspace."""
        ctx = _make_ctx(tmp_path)
        render_workspace(ctx)
        sudoo_src = ctx.workspace_dir / "sudoo-src"
        assert sudoo_src.is_dir()

    def test_docker_compose_no_api_key_when_empty(self, tmp_path, mock_config):
        """ANTHROPIC_API_KEY line is omitted when key is empty."""
        ctx = _make_ctx(tmp_path, anthropic_api_key="")
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert "ANTHROPIC_API_KEY" not in compose

    def test_docker_compose_named_volumes(self, tmp_path, mock_config):
        """Named volumes mode mounts individual Docker volumes per version."""
        ctx = _make_ctx(
            tmp_path,
            use_named_volumes=True,
            odoo_source_versions=["18.0", "19.0"],
        )
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        # Named volumes are mounted
        assert "odoo-source-18.0:/odoo-source/18.0:ro" in compose
        assert "odoo-source-19.0:/odoo-source/19.0:ro" in compose
        # Top-level volumes section with external: true
        assert "external: true" in compose
        # No bind mount for odoo source
        assert ":/odoo-source\n" not in compose

    def test_docker_compose_named_volumes_no_bind_mount(self, tmp_path, mock_config):
        """Named volume mode suppresses bind mount even if odoo_source_path exists."""
        odoo_src = tmp_path / "odoo-sources"
        odoo_src.mkdir()
        ctx = _make_ctx(
            tmp_path,
            odoo_source_path=odoo_src,
            use_named_volumes=True,
            odoo_source_versions=["19.0"],
        )
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        # Bind mount should NOT appear
        assert str(odoo_src) not in compose
        # Named volume should appear
        assert "odoo-source-19.0:/odoo-source/19.0:ro" in compose

    def test_docker_compose_bind_mount_default(self, tmp_path, mock_config):
        """Default mode (use_named_volumes=False) uses bind mount."""
        odoo_src = tmp_path / "odoo-sources"
        odoo_src.mkdir()
        ctx = _make_ctx(tmp_path, odoo_source_path=odoo_src)
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert f"{odoo_src}:/odoo-source" in compose
        assert "external: true" not in compose

    def test_docker_compose_named_volumes_custom_prefix(self, tmp_path, mock_config):
        """Custom volume prefix is used in volume names."""
        ctx = _make_ctx(
            tmp_path,
            use_named_volumes=True,
            odoo_source_volume_prefix="my-odoo",
            odoo_source_versions=["17.0"],
        )
        render_workspace(ctx)
        compose = (ctx.workspace_dir / "docker-compose.yml").read_text()
        assert "my-odoo-17.0:/odoo-source/17.0:ro" in compose


class TestDetectOdooVolumes:
    def test_detects_versions_from_docker(self):
        from sudoo.workspace.templates import _detect_odoo_volumes

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "odoo-source-17.0\nodoo-source-18.0\nodoo-source-19.0\n"
        with patch("sudoo.workspace.templates.subprocess.run", return_value=mock_result) as mock_run:
            versions = _detect_odoo_volumes("odoo-source")
        assert versions == ["17.0", "18.0", "19.0"]
        mock_run.assert_called_once()

    def test_returns_empty_on_failure(self):
        from sudoo.workspace.templates import _detect_odoo_volumes

        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""
        with patch("sudoo.workspace.templates.subprocess.run", return_value=mock_result):
            versions = _detect_odoo_volumes("odoo-source")
        assert versions == []

    def test_returns_empty_when_docker_not_found(self):
        from sudoo.workspace.templates import _detect_odoo_volumes

        with patch("sudoo.workspace.templates.subprocess.run", side_effect=FileNotFoundError):
            versions = _detect_odoo_volumes("odoo-source")
        assert versions == []

    def test_sorted_output(self):
        from sudoo.workspace.templates import _detect_odoo_volumes

        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "odoo-source-19.0\nodoo-source-17.0\n"
        with patch("sudoo.workspace.templates.subprocess.run", return_value=mock_result):
            versions = _detect_odoo_volumes("odoo-source")
        assert versions == ["17.0", "19.0"]
