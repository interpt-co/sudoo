"""Tests for database commands."""

from unittest.mock import patch

from typer.testing import CliRunner

from sudoo.cli import app

runner = CliRunner()


class TestListDatabases:
    """Tests for the list command."""

    def test_list_empty(self):
        """Test listing when no databases exist."""
        with patch("sudoo.commands.database.db_service.list_databases", return_value=[]):
            result = runner.invoke(app, ["list"])
            assert result.exit_code == 0
            assert "No databases found" in result.stdout

    def test_list_with_databases(self):
        """Test listing databases."""
        from sudoo.services.database import DatabaseInfo

        mock_dbs = [
            DatabaseInfo(name="test_db", size="10 MB", owner="postgres", encoding="UTF8"),
            DatabaseInfo(name="prod_db", size="500 MB", owner="postgres", encoding="UTF8"),
        ]

        with patch("sudoo.commands.database.db_service.list_databases", return_value=mock_dbs):
            result = runner.invoke(app, ["list"])
            assert result.exit_code == 0
            assert "test_db" in result.stdout
            assert "prod_db" in result.stdout
            assert "Total: 2" in result.stdout


class TestRemoveDatabase:
    """Tests for the remove command."""

    def test_remove_nonexistent(self):
        """Test removing a database that doesn't exist."""
        with patch("sudoo.commands.database.db_service.database_exists", return_value=False):
            result = runner.invoke(app, ["db", "remove", "nonexistent"])
            assert result.exit_code == 1
            assert "does not exist" in result.stdout

    def test_remove_with_force(self):
        """Test removing a database with --force."""
        with (
            patch("sudoo.commands.database.db_service.database_exists", return_value=True),
            patch("sudoo.commands.database.db_service.drop_database") as mock_drop,
        ):
            result = runner.invoke(app, ["db", "remove", "test_db", "--force"])
            assert result.exit_code == 0
            mock_drop.assert_called_once_with("test_db", remove_filestore=True)

    def test_remove_cancelled(self):
        """Test removing a database cancelled by user."""
        with (
            patch("sudoo.commands.database.db_service.database_exists", return_value=True),
            patch("sudoo.commands.database.confirm", return_value=False),
        ):
            result = runner.invoke(app, ["db", "remove", "test_db"])
            assert result.exit_code == 0
            assert "Cancelled" in result.stdout


class TestCleanDatabase:
    """Tests for the clean command."""

    def test_clean_nonexistent(self):
        """Test cleaning a database that doesn't exist."""
        with patch("sudoo.commands.database.db_service.database_exists", return_value=False):
            result = runner.invoke(app, ["db", "clean", "nonexistent"])
            assert result.exit_code == 1
            assert "does not exist" in result.stdout

    def test_clean_with_force(self):
        """Test cleaning a database with --force."""
        with (
            patch("sudoo.commands.database.db_service.database_exists", return_value=True),
            patch("sudoo.commands.database.odoo_database.clean_database", return_value=[]) as mock_clean,
        ):
            result = runner.invoke(app, ["db", "clean", "test_db", "--force"])
            assert result.exit_code == 0
            mock_clean.assert_called_once_with("test_db")
            assert "cleaned" in result.stdout
