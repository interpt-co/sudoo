"""Tests for odoo_bin service."""

import pytest

from sudoo.exceptions import OdooBinNotFound


class TestGetOdooBin:
    """Tests for get_odoo_bin function."""

    def test_odoo_bin_found(self, mock_config, temp_dir):
        """Test when odoo-bin exists."""
        from sudoo.services.odoo_bin import get_odoo_bin

        # Create odoo-bin
        odoo_bin = temp_dir / "odoo" / "16.0" / "odoo" / "odoo-bin"
        odoo_bin.parent.mkdir(parents=True)
        odoo_bin.touch()

        result = get_odoo_bin("16.0")
        assert result == odoo_bin

    def test_odoo_bin_not_found(self, mock_config):
        """Test when odoo-bin doesn't exist."""
        from sudoo.services.odoo_bin import get_odoo_bin

        with pytest.raises(OdooBinNotFound):
            get_odoo_bin("16.0")


class TestBuildCommand:
    """Tests for build_command function."""

    def test_basic_command(self, mock_config, temp_dir):
        """Test building a basic odoo-bin command."""
        from sudoo.services.odoo_bin import build_command

        # Create required files
        odoo_bin = temp_dir / "odoo" / "16.0" / "odoo" / "odoo-bin"
        odoo_bin.parent.mkdir(parents=True)
        odoo_bin.touch()

        venv_python = temp_dir / "odoo" / "16.0" / "venv.odoo_16.0" / "bin" / "python"
        venv_python.parent.mkdir(parents=True)
        venv_python.touch()

        cmd = build_command(
            version="16.0",
            database="test_db",
            include_cwd=False,
        )

        assert str(venv_python) in cmd
        assert str(odoo_bin) in cmd
        assert "-d" in cmd
        assert "test_db" in cmd
        assert "--addons-path" in cmd

    def test_command_with_subcommand(self, mock_config, temp_dir):
        """Test building command with subcommand."""
        from sudoo.services.odoo_bin import build_command

        # Create required files
        odoo_bin = temp_dir / "odoo" / "16.0" / "odoo" / "odoo-bin"
        odoo_bin.parent.mkdir(parents=True)
        odoo_bin.touch()

        venv_python = temp_dir / "odoo" / "16.0" / "venv.odoo_16.0" / "bin" / "python"
        venv_python.parent.mkdir(parents=True)
        venv_python.touch()

        cmd = build_command(
            version="16.0",
            database="test_db",
            subcommand="shell",
            include_cwd=False,
        )

        assert "shell" in cmd
