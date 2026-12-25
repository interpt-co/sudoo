"""Tests for odoo_bin service."""

import sys
from unittest.mock import patch

import pytest

from sudoo.exceptions import OdooBinNotFound, OdooError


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
        )

        assert "shell" in cmd


def test_a_test_run_without_tests_is_not_a_success(mock_config):
    """Since 19.0, -i alone runs no test of an installed module, and Odoo still ends with 0."""
    from sudoo.services.odoo_bin import run_tests

    def odoo_ran(count):
        said = f"0 failed, 0 error(s) of {count} tests when loading database 'demo'"
        return [sys.executable, "-c", f"import sys; sys.stderr.write({said!r})"]

    with patch("sudoo.services.odoo_bin.prepare_odoo"), patch("sudoo.services.odoo_bin.build_command") as build:
        build.return_value = odoo_ran(3)
        assert run_tests("19.0", "demo", ["my_module"]).returncode == 0
        arguments = build.call_args.kwargs["extra_args"]
        assert arguments[arguments.index("-i") + 1] == arguments[arguments.index("-u") + 1] == "my_module"
        build.return_value = odoo_ran(0)
        with pytest.raises(OdooError, match="No test ran for my_module"):
            run_tests("19.0", "demo", ["my_module"])
