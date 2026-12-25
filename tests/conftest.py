"""What every test shares: nothing of the person who runs them, no internet, and each small Odoo built only once."""

import functools

import pytest

from sudoo.config import SudooConfig
from tests.odoo_tree import make_snapshot

SETTINGS = ("SUDOO_CACHE_DIR", "SUDOO_SNAPSHOT_BASE_URL", "ODOO_SOURCE_PATH", "SUDOO_CLOUD_URL", "SUDOO_CLOUD_TOKEN")
SERVER_SETTINGS = [f"SUDOO_MCP_{name}" for name in ("PROFILE", "TRANSPORT", "HOST", "PORT", "PASSWORD")]


@pytest.fixture(autouse=True)
def clean_computer(monkeypatch, tmp_path_factory):
    """The settings of the person who runs the tests must not change a result, nor be changed by a test."""
    folder = tmp_path_factory.mktemp("home")
    monkeypatch.setattr("sudoo.config.SUDOO_CONFIG_DIR", folder)
    monkeypatch.setattr("sudoo.config._LEGACY_CONFIG_DIR", folder)
    monkeypatch.setattr("sudoo.config._config", None)
    for name in (*SETTINGS, *SERVER_SETTINGS, "SUDOO_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(folder))
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")


@pytest.fixture
def config(tmp_path, monkeypatch):
    settings = SudooConfig(repos_path=tmp_path / "odoo", kb_path=tmp_path / "knowledge")
    monkeypatch.setattr("sudoo.config._config", settings)
    return settings


@pytest.fixture(scope="session")
def odoo(tmp_path_factory):
    """`odoo("18.0", community_only=True)` gives the data of the small Odoo in odoo_tree. No test may change it.

    All versions with the same options stand in one folder, as on a computer.
    """
    folder = functools.cache(lambda _options: tmp_path_factory.mktemp("odoo"))
    build = functools.cache(lambda version, options: make_snapshot(folder(options), version, **dict(options)))
    return lambda version="19.0", **options: build(version, tuple(options.items()))
