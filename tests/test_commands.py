"""The `sudoo` command in a terminal: nothing is deleted without a yes, and an error is one line that helps."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import psycopg2
import pytest
from typer.testing import CliRunner

from sudoo.cli import app
from sudoo.exceptions import ExitCode, InvalidDatabaseName, OdooBinNotFound
from sudoo.mcp.v2_tools import V4Registry
from sudoo.services.database import validate_database_name
from tests.view_tree import Source


def run(*arguments: str):
    result = CliRunner().invoke(app, list(arguments))
    return result.exit_code, " ".join(result.output.split())


@pytest.mark.parametrize(
    ("command", "work"),
    [
        (("remove", "shop"), "db_service.drop_database"),
        (("clean", "shop"), "odoo_database.clean_database"),
        (("restore", "shop", "backup.zip", "--replace"), "odoo_database.restore_database"),
    ],
)
def test_a_database_is_only_touched_after_a_yes(command, work):
    with (
        patch("sudoo.commands.database.db_service.database_exists") as exists,
        patch("sudoo.commands.database.confirm") as yes,
        patch(f"sudoo.commands.database.{work}", return_value=[]) as done,
    ):
        yes.return_value = False
        assert run("db", *command)[0] == 0
        assert not done.called
        yes.return_value = True
        assert run("db", *command)[0] == 0
        assert (done.call_count, done.call_args.args[0]) == (1, "shop")
        assert run("db", *command, "--force")[0] == 0
        assert (yes.call_count, done.call_count) == (2, 2)
        exists.return_value = False
        if command[0] != "restore":
            assert run("db", *command) == (1, "Error: Database 'shop' does not exist")
            assert done.call_count == 2


def test_the_name_of_a_database_cannot_be_a_path_or_an_option():
    for name in ("mydb", "my-db", "123my.db", "A1_b"):
        validate_database_name(name)
    for name in ("", "-mydb", ".mydb", "my db", "my/db"):
        with pytest.raises(InvalidDatabaseName):
            validate_database_name(name)


def test_a_known_error_is_one_line_and_the_result_of_odoo_is_the_result_of_the_command():
    refused = psycopg2.OperationalError("connection to server at localhost refused")
    with patch("psycopg2.connect", side_effect=refused):
        assert run("db", "remove", "x") == (
            ExitCode.DATABASE_ERROR,
            "Error: Failed to connect to database: connection to server at localhost refused",
        )
    for error in (FileNotFoundError(2, "No such file", "virtualenv"), OdooBinNotFound("odoo-bin is not there")):
        with patch("sudoo.commands.odoo.odoo_bin.run_server", side_effect=error):
            code, text = run("run", "x", "--version", "19.0")
        assert code != 0 and text.startswith("Error: ") and "Traceback" not in text
    for command, service in (("run", "run_server"), ("shell", "run_shell"), ("test", "run_tests")):
        with patch(f"sudoo.commands.odoo.odoo_bin.{service}", return_value=MagicMock(returncode=3)):
            assert run(command, "x", "--version", "19.0") == (3, "")


def test_an_upgrade_without_a_change_list_is_never_called_harmless(tmp_path, config):
    """An empty report would say that nothing has to change. A list of the person's own fills the gap."""
    look_up = ("migrate", "breaking-changes", "--from", "30.0", "--to", "31.0")
    code, text = run(*look_up)
    assert (code, "no change list for 30.0 to 31.0" in text) == (ExitCode.KNOWLEDGE_ERROR, True)

    changes = tmp_path / "my changes.yaml"
    for broken in ("version: {from: '30.0'", "field_renames: [{model: x}]", ""):
        changes.write_text(broken)
        assert run("kb", "update", "--file", str(changes))[0] == ExitCode.KNOWLEDGE_ERROR
    changes.write_text("version: {from: '30.0', to: '31.0'}\nfield_removals: [{model: res.partner, field: title}]\n")
    assert run("kb", "update", "--file", str(changes))[0] == 0
    code, text = run(*look_up)
    assert (code, "res.partner.title" in text) == (0, True)


def test_the_server_reads_what_the_command_builds(tmp_path, monkeypatch):
    """The answer without data names this command, so it has to put the data where the server looks."""
    Source.with_sales(tmp_path)
    (tmp_path / "tree").rename(tmp_path / "19.0")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    with pytest.raises(FileNotFoundError, match="`sudoo snapshot build-v4 19.0 --output .*/snapshots_v4`"):
        V4Registry().get_db("19.0")
    code, text = run("snapshot", "build-v4", "19.0", "18.0", "--source", str(tmp_path))
    assert (code, "no source of Odoo 18.0" in text, V4Registry().available_versions()) == (1, True, [])
    assert run("snapshot", "build-v4", "19.0", "--source", str(tmp_path))[0] == 0
    assert V4Registry().get_db("19.0").get_module("sale")
    code, text = run("snapshot", "info")
    assert (code, "Odoo 19.0 (Community and Enterprise, current data)" in text) == (0, True)
