"""`sudoo snapshot`: what it builds is what the server reads."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from sudoo.cli import app
from sudoo.mcp.v2_tools import V4Registry
from tests.view_tree import Source


def run(*arguments: str):
    result = CliRunner().invoke(app, ["snapshot", *arguments])
    return result.exit_code, " ".join(result.output.split())


@pytest.fixture
def computer(monkeypatch, tmp_path):
    """A computer with an Odoo source folder for 19.0, and no data yet."""
    Source.with_sales(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "tree").rename(tmp_path / "src" / "19.0")
    for name in ("SUDOO_CACHE_DIR", "ODOO_SOURCE_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_the_server_reads_what_the_command_builds(computer, monkeypatch):
    """This is the command that the server names when it has no data for a version."""
    with pytest.raises(FileNotFoundError, match="`sudoo snapshot build-v4 19.0 --output .*/snapshots_v4`"):
        V4Registry().get_db("19.0")
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(computer / "src"))
    code, _text = run("build-v4", "19.0")
    assert code == 0
    assert V4Registry().get_db("19.0").get_model is not None
    assert (computer / "cache" / "sudoo" / "snapshots_v4" / "19.0.sqlite").is_file()
    assert not (computer / ".cache").exists()

    monkeypatch.setenv("SUDOO_CACHE_DIR", str(computer / "elsewhere"))
    assert run("build-v4", "19.0")[0] == 0
    assert (computer / "elsewhere" / "19.0.sqlite").is_file()


def test_a_build_without_source_says_what_is_missing_and_fails(computer):
    code, text = run("build-v4", "19.0")
    assert code == 1
    assert "--source or ODOO_SOURCE_PATH" in text
    code, text = run("build-v4", "19.0", "18.0", "--source", str(computer / "src"))
    assert code == 1
    assert "no source of Odoo 18.0" in text and "Versions in" in text and "19.0" in text
    assert V4Registry().available_versions() == []


def test_info_shows_what_the_server_has(computer):
    code, text = run("info")
    assert code == 0
    assert "`sudoo snapshot pull 19.0` downloads some" in text
    assert run("build-v4", "19.0", "--source", str(computer / "src"))[0] == 0
    path = computer / "cache" / "sudoo" / "snapshots_v4" / "19.0.sqlite"
    for arguments in ((), (str(path),)):
        code, text = run("info", *arguments)
        assert code == 0
        assert "Odoo 19.0 (Community and Enterprise, current data)" in text
        assert "2 modules" in text
    (computer / "notes.txt").write_text("no data")
    code, text = run("info", str(computer / "notes.txt"))
    assert code == 1
    assert "is not a snapshot" in text


@pytest.mark.parametrize("removed", ["build", "build-all"])
def test_the_commands_of_the_old_format_are_gone(removed):
    assert run(removed, "--help")[0] == 2
