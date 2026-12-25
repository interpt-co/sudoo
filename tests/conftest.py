"""Pytest fixtures for sudoo tests."""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def no_personal_settings(monkeypatch, tmp_path_factory):
    """The settings of the person who runs the tests must not change a result, nor be changed by a test."""
    folder = tmp_path_factory.mktemp("settings")
    monkeypatch.setattr("sudoo.config.SUDOO_CONFIG_DIR", folder)
    monkeypatch.setattr("sudoo.config._LEGACY_CONFIG_DIR", folder)
    monkeypatch.setattr("sudoo.config._config", None)


@pytest.fixture
def temp_dir():
    """Create a temporary directory for tests."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def mock_config(temp_dir):
    """Mock sudoo configuration."""
    from sudoo.config import SudooConfig

    config = SudooConfig(
        repos_path=temp_dir / "odoo",
        dump_path=temp_dir / "dumps",
        dev_path=temp_dir / "dev",
        use_pyenv=False,
        pg_host="localhost",
        pg_port=5432,
        kb_path=temp_dir / "knowledge",
        odoo_source_path=temp_dir / "odoo_src",
    )

    # Clear the global config cache
    import sudoo.config

    sudoo.config._config = config

    yield config

    # Reset after test
    sudoo.config._config = None


@pytest.fixture
def mock_db_connection():
    """Mock PostgreSQL connection."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=None)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=None)

    with patch("sudoo.services.database.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=None)
        yield mock_cursor


@pytest.fixture
def mock_subprocess():
    """Mock subprocess.run."""
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        yield mock_run
