"""Tests for Odoo commands."""

from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from sudoo.cli import app
from sudoo.exceptions import ExitCode

runner = CliRunner()


class TestPullCommand:
    """Tests for the pull command."""

    def test_pull_invalid_version(self):
        """Test pulling an unsupported version."""
        result = runner.invoke(app, ["pull", "10.0"])
        assert result.exit_code == ExitCode.VERSION_ERROR
        assert "not supported" in result.stdout

    def test_pull_valid_version(self):
        """Test pulling a valid version."""
        with patch("sudoo.commands.odoo.git_service.pull_odoo_repos") as mock_pull:
            result = runner.invoke(app, ["pull", "17.0"])
            assert result.exit_code == 0
            mock_pull.assert_called_once()


class TestCloneCommand:
    """Tests for the clone command."""

    def test_clone_success(self, temp_dir):
        """Test successful clone."""
        with (
            patch("sudoo.commands.odoo.git_service.clone_customer_repo", return_value=temp_dir / "repo"),
            patch("sudoo.commands.odoo.get_config") as mock_config,
        ):
            mock_config.return_value.dev_path = temp_dir
            result = runner.invoke(app, ["clone", "git@github.com:user/repo.git"])
            assert result.exit_code == 0
            assert "cloned" in result.stdout


class TestRunCommand:
    """Tests for the run command."""

    def test_run_no_version_detected(self):
        """Test run when version cannot be detected."""
        with (
            patch("sudoo.commands.odoo.db_service.get_database_version", return_value=None),
        ):
            result = runner.invoke(app, ["run", "test_db"])
            assert result.exit_code == 1
            assert "Could not detect" in result.stdout

    def test_run_with_version(self):
        """Test run with explicit version."""
        with (
            patch("sudoo.commands.odoo.odoo_bin.run_server") as mock_run,
        ):
            mock_run.return_value = MagicMock(returncode=0)
            assert runner.invoke(app, ["run", "test_db", "--version", "17.0"]).exit_code == 0
            mock_run.assert_called_once()
