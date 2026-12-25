"""Pytest fixtures for sudoo tests."""

import tempfile
from pathlib import Path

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
