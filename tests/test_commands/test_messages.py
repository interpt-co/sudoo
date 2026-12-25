"""What a person reads in the terminal: known errors in one line, and no text that is lost."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import psycopg2
import pytest
from typer.testing import CliRunner

from sudoo.cli import app
from sudoo.exceptions import ExitCode


def run(*arguments: str):
    result = CliRunner().invoke(app, list(arguments))
    return result.exit_code, " ".join(result.output.split())


@pytest.mark.parametrize("command", [("db", "remove", "x"), ("run", "x"), ("list",), ("db", "clean", "x")])
def test_a_database_that_does_not_run_is_said_in_one_line(command):
    refused = psycopg2.OperationalError("connection to server at localhost refused")
    with patch("psycopg2.connect", side_effect=refused):
        code, text = run(*command)
    assert code == ExitCode.DATABASE_ERROR
    assert text == "Error: Failed to connect to database: connection to server at localhost refused"


def test_the_installed_command_ends_without_a_traceback(tmp_path):
    """`sudoo` and `python -m sudoo`, as a person starts them."""
    settings = {"HOME": str(tmp_path), "PYTHONPATH": str(Path(__file__).parents[2]), "ODOO_SOURCE_PATH": ""}
    for start in (["-m", "sudoo"], ["-c", "from sudoo.cli import app; app()"]):
        command = [sys.executable, *start, "snapshot", "build-v4", "19.0"]
        done = subprocess.run(command, env=settings, capture_output=True, text=True, timeout=60)
        assert done.returncode == 1
        assert "Error: There is no folder with the Odoo source." in done.stdout
        assert "Traceback" not in done.stdout + done.stderr


def test_a_missing_program_is_said_in_one_line():
    with patch(
        "sudoo.commands.odoo.odoo_bin.run_server", side_effect=FileNotFoundError(2, "No such file", "virtualenv")
    ):
        code, text = run("run", "x", "--version", "19.0")
    assert (code, text) == (1, "Error: [Errno 2] No such file: 'virtualenv'")


@pytest.mark.parametrize("returncode", [0, 3])
@pytest.mark.parametrize(("command", "service"), [("run", "run_server"), ("shell", "run_shell"), ("test", "run_tests")])
def test_the_result_of_odoo_is_the_result_of_the_command(command, service, returncode):
    with patch(f"sudoo.commands.odoo.odoo_bin.{service}", return_value=MagicMock(returncode=returncode)):
        assert run(command, "x", "--version", "19.0") == (returncode, "")


def test_the_install_hint_of_the_search_index_is_complete(monkeypatch):
    monkeypatch.setattr("sudoo.commands.rag.is_installed", lambda: False)
    for command in (["status"], ["query", "x"], ["index", "19.0"], ["rebuild", "19.0"]):
        code, text = run("rag", *command)
        assert code == 1
        assert 'pip install "sudoo[rag]"' in text


def test_the_severity_of_a_change_is_shown():
    code, text = run("migrate", "breaking-changes", "--from", "18.0", "--to", "19.0")
    assert code == 0
    assert "[critical]" in text


def test_generated_code_is_shown_as_it_is(tmp_path):
    module = tmp_path / "my_module"
    module.mkdir()
    (module / "__manifest__.py").write_text("{'name': 'My', 'version': '18.0.1.0.0', 'depends': ['sale']}")
    script = {module / "migrations" / "pre-migrate.py": "keys = [red]\nvalues = data[bold]\n"}
    with patch("sudoo.migration.script_generator.ScriptGenerator.generate", return_value=script):
        code, text = run("migrate", "generate", str(module), "--dry-run")
    assert code == 0
    assert "keys = [red] values = data[bold]" in text


def test_an_own_change_list_is_added(tmp_path, mock_config):
    changes = tmp_path / "18.0_to_19.0.yaml"
    changes.write_text("version: {from: '18.0', to: '19.0'}\nfield_renames: []\n")
    code, text = run("kb", "update", "--file", str(changes))
    assert code == 0
    assert (mock_config.kb_path / changes.name).is_file()
    assert run("kb", "update", "--git", "https://github.com/odoo/odoo")[0] == 2


@pytest.mark.parametrize("group", [("workspace", "prompt", "x"), ("scaffold", "add-model", ".", "x")])
def test_commands_that_never_worked_are_gone(group):
    assert run(*group)[0] == 2
