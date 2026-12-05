"""Tests for SH commands."""

from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from sudoo.cli import app

runner = CliRunner()


class TestDumpCommand:
    """Tests for the dump command."""

    def test_dump_connection_failure(self):
        """Test dump when connection fails."""
        with (
            patch("sudoo.commands.sh._get_credentials") as mock_creds,
            patch("sudoo.commands.sh.ShConnector") as mock_connector_class,
        ):
            mock_creds.return_value = MagicMock()
            mock_connector = MagicMock()
            mock_connector.connect.return_value = False
            mock_connector_class.return_value = mock_connector

            result = runner.invoke(app, ["sh", "dump", "my-repo", "main"])
            assert result.exit_code == 1
            assert "Failed to connect" in result.stdout


class TestRebuildCommand:
    """Tests for the rebuild command."""

    def test_rebuild_connection_failure(self):
        """Test rebuild when connection fails."""
        with (
            patch("sudoo.commands.sh._get_credentials") as mock_creds,
            patch("sudoo.commands.sh.ShConnector") as mock_connector_class,
        ):
            mock_creds.return_value = MagicMock()
            mock_connector = MagicMock()
            mock_connector.connect.return_value = False
            mock_connector_class.return_value = mock_connector

            result = runner.invoke(app, ["sh", "rebuild", "my-repo", "main"])
            assert result.exit_code == 1
            assert "Failed to connect" in result.stdout
