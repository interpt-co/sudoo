"""Reading and searching a local copy of the Odoo source."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

from sudoo.mcp.v2_tools import V4Registry, register_v2_tools

needs_ripgrep = pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep is not installed")
SALE_ORDER = """from odoo import models


class SaleOrder(models.Model):
    _name = "sale.order"

    def action_confirm(self):
        return super().action_confirm()

    def _title(self) -> str:
        return ""
"""


@pytest.fixture
def odoo(tmp_path) -> Path:
    """A source folder with one version."""
    addons = tmp_path / "src" / "19.0" / "odoo" / "addons"
    for name, text in {
        "sale/models/sale_order.py": SALE_ORDER,
        "account/models/move.py": "\n".join(f"def button_{n}(self): ..." for n in range(30)),
        "crm/models/lead.py": "_name = 'crm.lead'\n",
        "hr/models/hr.py": "_name = 'hr.job'\n",
    }.items():
        (addons / name).parent.mkdir(parents=True)
        (addons / name).write_text(text, encoding="utf-8")
    return tmp_path / "src"


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Call a tool as an assistant does. No source folder is set."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ODOO_SOURCE_PATH", raising=False)
    server = FastMCP("test")
    register_v2_tools(server, registry=V4Registry(cache_dir=tmp_path / "cache"))

    def call(tool: str, **arguments) -> str:
        return server._tool_manager.get_tool(tool).fn(**{"version": "19.0", **arguments})

    return call


@pytest.fixture
def source(ask, odoo, monkeypatch):
    """The same with a source folder."""
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(odoo))
    return ask


def test_a_missing_source_folder_is_named_as_the_reason(ask, monkeypatch, tmp_path):
    for tool, arguments in (("odoo_search_source", {"pattern": "x"}), ("odoo_read_source", {"path": "x"})):
        monkeypatch.delenv("ODOO_SOURCE_PATH", raising=False)
        answer = ask(tool, **arguments)
        assert "ODOO_SOURCE_PATH is not set" in answer and "ripgrep" not in answer
        monkeypatch.setenv("ODOO_SOURCE_PATH", str(tmp_path / "gone"))
        assert f"ODOO_SOURCE_PATH is {tmp_path / 'gone'}, which is not a folder" in ask(tool, **arguments)


def test_a_missing_ripgrep_is_named_as_the_reason(source, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert "ripgrep" in source("odoo_search_source", pattern="action_confirm")


@needs_ripgrep
def test_the_source_can_stand_behind_a_link(ask, odoo, monkeypatch, tmp_path):
    (tmp_path / "linked").symlink_to(odoo)
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(tmp_path / "linked"))
    assert "odoo/addons/sale/models/sale_order.py:7:" in ask("odoo_search_source", pattern="def action_confirm")
    path = "odoo/addons/sale/models/sale_order.py"
    assert "_name" in ask("odoo_read_source", path=path)

    # Also when only the checkout inside the version folder is a link.
    (tmp_path / "versions" / "19.0").mkdir(parents=True)
    (tmp_path / "versions" / "19.0" / "odoo").symlink_to(odoo / "19.0" / "odoo")
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(tmp_path / "versions"))
    for scope in ("", "odoo/addons/sale", path):
        assert f"{path}:7:" in ask("odoo_search_source", pattern="def action_confirm", scope=scope), scope
    assert "_name" in ask("odoo_read_source", path=path)


@needs_ripgrep
def test_special_characters_are_searched_as_text(source):
    for pattern in ("def action_confirm(", "super().action_confirm()"):
        answer = source("odoo_search_source", pattern=pattern)
        assert "as plain text" in answer and "sale_order.py" in answer, pattern
    assert "as plain text" not in source("odoo_search_source", pattern=r"def action_\w+\(")
    assert "No source matches" in source("odoo_search_source", pattern=r"no_such_function\(")
    answer = source("odoo_search_source", pattern="action_confirm", file_glob="[")
    assert answer.startswith("Error: The search could not be completed") and "glob" in answer


@needs_ripgrep
def test_an_expression_that_was_never_searched_is_no_missing_match(source):
    for pattern in ("def (action_confirm|action_cancel)(", "action_confirm|button_draft(", "no_such_function("):
        answer = source("odoo_search_source", pattern=pattern)
        assert "No source matches" not in answer, pattern
        assert answer.startswith(f"Error: `{pattern}` is not a valid regular expression (unclosed group)")
        assert "As plain text it does not occur" in answer and r"`\(`" in answer
    answer = source("odoo_search_source", pattern=r"def (?!_)\w+_confirm")
    assert "sale_order.py:7:" in answer or "look-around" in answer  # depends on how ripgrep was built
    for two_lines in (r"action_confirm\(self\):\n\s+return", "action_confirm(self):\n        return"):
        assert "sale_order.py:8:" in source("odoo_search_source", pattern=two_lines), two_lines


@needs_ripgrep
def test_a_search_text_may_start_with_a_dash(source):
    assert "sale_order.py:10:" in source("odoo_search_source", pattern="-> str")
    assert "No source matches" in source("odoo_search_source", pattern="--files")


@needs_ripgrep
def test_the_source_search_says_what_it_left_out(source):
    answer = source("odoo_search_source", pattern="def button_")
    assert "more matches than the 3 lines per file" in answer
    path = "odoo/addons/account/models/move.py"
    in_file = source("odoo_search_source", pattern="def button_", scope=path, limit=10)
    assert in_file.count("move.py:") == 10 and "more matches than the 10 lines" in in_file
    assert "Only the first 2 of" in source("odoo_search_source", pattern="_name = ", limit=2)
    assert "more matches" not in source("odoo_search_source", pattern="def action_confirm")


def test_only_files_of_this_version_are_read(source, odoo):
    (odoo / "19.0-client").mkdir()
    (odoo / "19.0-client" / "secret.py").write_text("secret = 1\n")
    (odoo / "19.0" / "odoo" / "way_out").symlink_to(odoo / "19.0-client")
    for path in ("../19.0-client/secret.py", "odoo/way_out/secret.py", "odoo/../../19.0-client/secret.py"):
        assert "escapes" in source("odoo_read_source", path=path), path
        assert "Invalid scope" in source("odoo_search_source", pattern="secret", scope=path), path
    answer = source("odoo_read_source", path="odoo/addons/sale/models/sale_order.py", start_line=7, end_line=8)
    assert "7:     def action_confirm(self):\n8:         return super().action_confirm()\n```" in answer
    assert "has only 11 lines" in source(
        "odoo_read_source", path="odoo/addons/sale/models/sale_order.py", start_line=90
    )
