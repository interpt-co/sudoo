"""Tests for venv service."""

from pathlib import Path
from unittest.mock import patch


class TestGetVenvPath:
    """Tests for get_venv_path function."""

    def test_standard_venv_path(self, mock_config, temp_dir):
        """Test standard virtualenv path generation."""
        from sudoo.services.venv import get_venv_path

        path = get_venv_path("16.0", use_pyenv=False)
        expected = temp_dir / "odoo" / "16.0" / "venv.odoo_16.0"
        assert path == expected

    def test_standard_venv_path_saas(self, mock_config, temp_dir):
        """Test standard virtualenv path for saas version."""
        from sudoo.services.venv import get_venv_path

        path = get_venv_path("saas~17.1", use_pyenv=False)
        expected = temp_dir / "odoo" / "saas-17.1" / "venv.odoo_saas-17.1"
        assert path == expected

    def test_pyenv_venv_path(self, mock_config):
        """Test pyenv virtualenv path generation."""
        from sudoo.services.venv import get_venv_path

        with patch("sudoo.services.venv.get_pyenv_root", return_value=Path("/home/user/.pyenv")):
            path = get_venv_path("16.0", use_pyenv=True)
            assert path == Path("/home/user/.pyenv/versions/odoo_16.0")


class TestVenvExists:
    """Tests for venv_exists function."""

    def test_venv_exists_true(self, mock_config, temp_dir):
        """Test when virtualenv exists."""
        from sudoo.services.venv import venv_exists

        # Create the venv structure
        venv_path = temp_dir / "odoo" / "16.0" / "venv.odoo_16.0" / "bin"
        venv_path.mkdir(parents=True)
        (venv_path / "python").touch()

        assert venv_exists("16.0") is True

    def test_venv_exists_false(self, mock_config):
        """Test when virtualenv doesn't exist."""
        from sudoo.services.venv import venv_exists

        assert venv_exists("16.0") is False
