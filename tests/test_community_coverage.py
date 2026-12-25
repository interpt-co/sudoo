"""The snapshot that downloads by itself has no Enterprise modules. The answers must say so."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

from sudoo.mcp.v2_tools import V4Registry, register_v2_tools
from tests.odoo_tree import make_snapshot, write_module

QUESTIONS = [
    ("odoo_model", {"model": "helpdesk.ticket"}),
    ("odoo_method", {"model": "helpdesk.ticket", "method": "action_close"}),
    ("odoo_view", {"target": "helpdesk.ticket_form"}),
    ("odoo_view", {"target": "sale.view_order_form", "xpath": "//field[@name='ticket_ids']"}),
    ("odoo_search", {"query": "helpdesk"}),
    ("odoo_security", {"target": "helpdesk.ticket"}),
    ("odoo_frontend", {"query": "helpdesk"}),
    ("odoo_artifacts", {"kind": "module", "module": "helpdesk_sale"}),
    ("odoo_artifacts", {"model": "helpdesk.ticket"}),
    ("odoo_artifacts", {"kind": "route", "query": "helpdesk"}),
    ("odoo_model", {"model": "sale.order", "filter_text": "is_subscription"}),
    ("odoo_model", {"model": "sale.order", "filter_text": "is_subscription", "detail": "fields"}),
    ("odoo_search", {"query": "sale", "kind": "view", "module": "helpdesk"}),
    ("odoo_view", {"target": "sale.order", "view_type": "gantt"}),
    ("odoo_diff", {"target": "helpdesk.stage", "from_version": "18.0", "to_version": "19.0"}),
    ("odoo_diff", {"target": "ir.old", "from_version": "18.0", "to_version": "19.0"}),
]


def ask(folder: Path, tool: str, **arguments: object) -> str:
    server = FastMCP("test")
    register_v2_tools(server, V4Registry(folder))
    if tool != "odoo_diff":
        arguments["version"] = "19.0"
    result = asyncio.run(server.call_tool(tool, arguments))
    content = result[0] if isinstance(result, tuple) else result
    return content[0].text


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory) -> dict[bool, Path]:
    folders = {}
    for community_only in (True, False):
        root = tmp_path_factory.mktemp("odoo")
        for version in ("18.0", "19.0"):
            make_snapshot(root, version, community_only=community_only).close()
        folders[community_only] = root / "snapshots"
    return folders


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")


@pytest.mark.parametrize(("tool", "arguments"), QUESTIONS)
def test_not_found_in_community_data_is_not_called_missing_in_odoo(snapshots, tool, arguments):
    answer = ask(snapshots[True], tool, **arguments)
    assert "covers Odoo Community only" in answer
    assert "do not conclude that it was removed" in answer


def test_a_snapshot_with_enterprise_answers_without_the_note(snapshots):
    assert "helpdesk.ticket" in ask(snapshots[False], "odoo_model", model="helpdesk.ticket")
    for tool, arguments in QUESTIONS:
        assert "Community" not in ask(snapshots[False], tool, **arguments)


def test_answers_that_found_something_have_no_note(snapshots):
    found = [
        ("odoo_model", {"model": "sale.order", "filter_text": "partner"}),
        ("odoo_model", {"model": "sale.order", "detail": "methods"}),
        ("odoo_view", {"target": "sale.order"}),
        ("odoo_diff", {"target": "sale.order", "from_version": "18.0", "to_version": "19.0"}),
    ]
    for tool, arguments in found:
        answer = ask(snapshots[True], tool, **arguments)
        assert "Odoo 19.0 Community" in answer
        assert "covers Odoo Community only" not in answer


def test_comparison_of_something_that_only_one_version_has(snapshots):
    def compare(edition: bool, old: str, new: str) -> str:
        return ask(snapshots[edition], "odoo_diff", target="ir.old", from_version=old, to_version=new)

    gone = "The model `ir.old` was removed or renamed"
    assert f"{gone}**: it exists in Odoo 18.0 and not in Odoo 19.0." in compare(False, "18.0", "19.0")
    assert f"{gone}, or moved to Enterprise**: it exists in Odoo 18.0 Community" in compare(True, "18.0", "19.0")
    assert "The model `ir.old` is new**" in compare(False, "19.0", "18.0")
    assert "The model `ir.old` is new, or was in Enterprise before**" in compare(True, "19.0", "18.0")


def test_check_report_says_what_was_compared_and_what_was_not(snapshots, tmp_path):
    module = write_module(tmp_path, "my_module", depends=["sale", "helpdesk"])
    answer = ask(snapshots[True], "odoo_check_module", module_path=str(module))
    assert "PASS (0 critical, 1 warnings)" in answer
    assert "Compared with Odoo 19.0 Community: 0 view(s)" in answer
    assert "Not checked: everything that comes from `helpdesk`" in answer

    module = write_module(tmp_path, "other_module", depends=["sale"])
    answer = ask(snapshots[True], "odoo_check_module", module_path=str(module))
    assert "No problems found by these checks" in answer
