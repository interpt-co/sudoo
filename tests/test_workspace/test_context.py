"""Tests for WorkspaceContext."""

from pathlib import Path
from unittest.mock import patch

import pytest

from sudoo.workspace.context import WorkspaceContext


@pytest.fixture
def mock_config():
    """Mock get_config to avoid reading real config files."""
    from sudoo.config import SudooConfig

    cfg = SudooConfig(
        odoo_source_path=Path("/tmp/fake-odoo"),
        anthropic_api_key="test-key",
    )
    with patch("sudoo.workspace.context.get_config", return_value=cfg):
        yield cfg


def _make_ctx(tmp_path, mock_config, **overrides):
    """Create a WorkspaceContext with sensible test defaults."""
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


class TestWorkspaceContextDefaults:
    def test_db_name(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config)
        assert ctx.db_name == "sudoo_workspace"

    def test_project_name(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config)
        assert ctx.project_name == "sudoo-workspace"

    def test_has_dump_false_when_none(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config, dump_path=None)
        assert ctx.has_dump is False

    def test_has_dump_false_when_missing(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config, dump_path=tmp_path / "nonexistent.sql")
        assert ctx.has_dump is False

    def test_has_dump_true_when_exists(self, tmp_path, mock_config):
        dump = tmp_path / "test.sql"
        dump.write_text("SELECT 1;")
        ctx = _make_ctx(tmp_path, mock_config, dump_path=dump)
        assert ctx.has_dump is True


class TestWorkspaceContextValidation:
    def test_valid_scaffold(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config)
        assert ctx.validate() == []

    def test_missing_api_key_no_oauth(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config, anthropic_api_key="")
        with patch("sudoo.workspace.context.Path.home", return_value=tmp_path / "no_home"):
            errors = ctx.validate()
        assert any("No auth" in e for e in errors)

    def test_missing_api_key_with_oauth(self, tmp_path, mock_config):
        """No error when API key is empty but host has OAuth credentials."""
        fake_home = tmp_path / "fakehome"
        fake_home.mkdir()
        (fake_home / ".claude").mkdir()
        (fake_home / ".claude" / ".credentials.json").write_text('{"claudeAiOauth": {"accessToken": "sk-ant-xxx"}}')
        ctx = _make_ctx(tmp_path, mock_config, anthropic_api_key="")
        with patch("sudoo.workspace.context.Path.home", return_value=fake_home):
            errors = ctx.validate()
        assert not any("No auth" in e for e in errors)

    def test_invalid_task_type(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config, task_type="invalid")
        errors = ctx.validate()
        assert any("Invalid task type" in e for e in errors)

    def test_migrate_missing_versions(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config, task_type="migrate")
        errors = ctx.validate()
        assert any("requires --from and --to" in e for e in errors)

    def test_migrate_valid(self, tmp_path, mock_config):
        ctx = _make_ctx(
            tmp_path,
            mock_config,
            task_type="migrate",
            from_version="18.0",
            to_version="19.0",
        )
        assert ctx.validate() == []

    def test_dump_not_found(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config, dump_path=tmp_path / "missing.sql")
        errors = ctx.validate()
        assert any("Dump file not found" in e for e in errors)


class TestNamedVolumes:
    def test_defaults(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config)
        assert ctx.use_named_volumes is False
        assert ctx.odoo_source_volume_prefix == "odoo-source"
        assert ctx.odoo_source_versions == []

    def test_explicit_values(self, tmp_path, mock_config):
        ctx = _make_ctx(
            tmp_path,
            mock_config,
            use_named_volumes=True,
            odoo_source_volume_prefix="my-odoo",
            odoo_source_versions=["18.0", "19.0"],
        )
        assert ctx.use_named_volumes is True
        assert ctx.odoo_source_volume_prefix == "my-odoo"
        assert ctx.odoo_source_versions == ["18.0", "19.0"]


class TestPlatformFields:
    """Tests for platform integration fields added for session provisioning."""

    def test_new_platform_fields_accepted(self, tmp_path, mock_config):
        ctx = _make_ctx(
            tmp_path,
            mock_config,
            repo_path=Path("/workspace/src"),
            project_name="session-abc",
            session_id="abc-123",
            platform_callback_url="http://backend:8000",
            session_budget_usd=10.0,
            working_branch="sudoo-abc-analyze",
            user_cost_markup=2.5,
            snapshot_volume_name="sudoo-snapshots",
        )
        assert ctx.repo_path == Path("/workspace/src")
        assert ctx.project_name == "session-abc"
        assert ctx.session_id == "abc-123"
        assert ctx.platform_callback_url == "http://backend:8000"
        assert ctx.session_budget_usd == 10.0
        assert ctx.working_branch == "sudoo-abc-analyze"
        assert ctx.user_cost_markup == 2.5
        assert ctx.snapshot_volume_name == "sudoo-snapshots"

    def test_defaults_for_platform_fields(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config)
        assert ctx.repo_path is None
        assert ctx.project_name == "sudoo-workspace"
        assert ctx.session_id == ""
        assert ctx.platform_callback_url == ""
        assert ctx.session_budget_usd is None
        assert ctx.working_branch == ""
        assert ctx.user_cost_markup == 2.5
        assert ctx.snapshot_volume_name == ""

    def test_validate_accepts_all_task_types(self, tmp_path, mock_config):
        for task_type in ("scaffold", "migrate", "analyze", "fix", "feature", "test"):
            ctx = _make_ctx(tmp_path, mock_config, task_type=task_type)
            errors = ctx.validate()
            assert f"Invalid task type: {task_type}" not in errors

    def test_validate_rejects_unknown_task_type(self, tmp_path, mock_config):
        ctx = _make_ctx(tmp_path, mock_config, task_type="unknown")
        errors = ctx.validate()
        assert any("Invalid task type" in e for e in errors)

    def test_project_name_overridable(self, tmp_path, mock_config):
        """project_name was a @property returning a constant. Now it's a field."""
        ctx = _make_ctx(tmp_path, mock_config, project_name="session-12345")
        assert ctx.project_name == "session-12345"
