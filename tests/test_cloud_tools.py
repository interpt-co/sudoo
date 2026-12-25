"""The sudoo_cloud_* tools: they do what the person asked, to the branch they meant, and say how it ended."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import requests

from sudoo.mcp import cloud_tools as ct
from sudoo.mcp.server import SUDOO_MCP_INSTRUCTIONS

LIVE = {"id": "br_live", "stage": "production", "git_branch": "main"}
STAGING = {"id": "br_stag", "stage": "staging", "git_branch": "staging"}
SECOND = {"id": "br_stag2", "stage": "staging", "git_branch": "feature-b"}
ACME = {"id": "odp_abc", "name": "Acme ERP", "slug": "acme-erp", "branches": [LIVE, STAGING]}

# The tools of Sudoo Cloud that this program calls, with the arguments that each one takes and needs. The real server
# refuses a call with another argument.
SERVED: dict[str, tuple[set[str], set[str]]] = {
    "list_odoo_projects": (set(), set()),
    "list_odoo_branches": ({"project_id"}, {"project_id"}),
    "get_odoo_branch_logs": ({"project_id", "branch_id", "tail"}, {"project_id", "branch_id"}),
    "trigger_odoo_build": ({"project_id", "branch_id", "mode"}, {"project_id", "branch_id"}),
    "control_odoo_branch": ({"project_id", "branch_id", "action"}, {"project_id", "branch_id", "action"}),
    "promote_odoo_branch": ({"project_id", "branch_id", "merge_strategy"}, {"project_id", "branch_id"}),
    "manage_odoo_backups": ({"project_id", "action", "branch_id", "snapshot_id"}, {"project_id", "action"}),
}


class FakeCloud:
    """Stands in for Sudoo Cloud's /api/v1/t/mcp."""

    def __init__(self) -> None:
        self.projects: list[dict[str, Any]] = [ACME]
        self.done: list[tuple[str, dict[str, Any]]] = []  # everything but the list of projects
        self.refuses = ""

    def __call__(self, url: str, token: str, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        assert (url, token, payload["method"]) == ("https://sudoo.io/api/v1/t/mcp", "ipt_test", "tools/call")
        name, arguments = payload["params"]["name"], payload["params"]["arguments"]
        takes, needs = SERVED[name]
        assert needs <= set(arguments) <= takes, f"{name} does not take {arguments}"
        answer: dict[str, Any] = {"ok": True, "next": "Call list_odoo_branches in a minute.", "branches": []}
        if name == "list_odoo_projects":
            answer = {"projects": self.projects}
        else:
            self.done.append((name, arguments))
        text = self.refuses if self.refuses and name != "list_odoo_projects" else json.dumps(answer)
        result = {"content": [{"type": "text", "text": text}], "isError": text == self.refuses}
        return {"status": 200, "body": {"jsonrpc": "2.0", "id": payload["id"], "result": result}, "text": ""}


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("SUDOO_CLOUD_TOKEN", "ipt_test")
    fake = FakeCloud()
    monkeypatch.setattr(ct, "_post_jsonrpc", fake)
    return fake


CALLS = {
    "projects": lambda: ct.sudoo_cloud_projects(),
    "branches": lambda: ct.sudoo_cloud_branches("odp_abc"),
    "deploy": lambda: ct.sudoo_cloud_deploy("odp_abc"),
    "promote": lambda: ct.sudoo_cloud_promote("odp_abc"),
    "logs": lambda: ct.sudoo_cloud_logs("odp_abc"),
    "control": lambda: ct.sudoo_cloud_control("odp_abc", "staging", "restart"),
    "backups": lambda: ct.sudoo_cloud_backups("odp_abc", "staging", "create"),
}


@pytest.mark.parametrize(
    ("call", "asked"),
    [
        (lambda: ct.sudoo_cloud_branches("acme-erp"), ("list_odoo_branches", {})),
        # The data of a test copy goes only when the person asked for a fresh one.
        (
            lambda: ct.sudoo_cloud_deploy("Acme ERP"),
            ("trigger_odoo_build", {"branch_id": "br_stag", "mode": "update_current"}),
        ),
        (
            lambda: ct.sudoo_cloud_deploy("odp_abc", "staging", mode="new_build"),
            ("trigger_odoo_build", {"branch_id": "br_stag", "mode": "new_build"}),
        ),
        (lambda: ct.sudoo_cloud_promote("odp_abc"), ("promote_odoo_branch", {"branch_id": "br_stag"})),
        (
            lambda: ct.sudoo_cloud_logs("odp_abc", "main", 5000),
            ("get_odoo_branch_logs", {"branch_id": "br_live", "tail": 300}),
        ),
        (
            lambda: ct.sudoo_cloud_control("odp_abc", "br_stag", "Restart"),
            ("control_odoo_branch", {"branch_id": "br_stag", "action": "restart"}),
        ),
        (
            lambda: ct.sudoo_cloud_backups("odp_abc"),
            ("manage_odoo_backups", {"branch_id": "br_live", "action": "list"}),
        ),
        (
            lambda: ct.sudoo_cloud_backups("odp_abc", "staging", "restore", snapshot_id="snap_1"),
            ("manage_odoo_backups", {"branch_id": "br_stag", "action": "restore", "snapshot_id": "snap_1"}),
        ),
    ],
)
def test_a_tool_does_what_was_asked_to_the_right_branch(cloud, call, asked):
    data = json.loads(call())
    name, arguments = asked
    assert cloud.done == [(name, {"project_id": "odp_abc", **arguments})]
    assert (data["ok"], data["project"]) == (True, "Acme ERP")
    if name == "promote_odoo_branch":
        assert (data["promoted"], data["to"]) == (STAGING, LIVE)
    if name != "get_odoo_branch_logs":
        assert "sudoo_cloud_branches" in data["result"]["next"]  # a tool that the assistant has


@pytest.mark.parametrize("name", ["deploy", "promote", "logs", "control", "backups"])
def test_two_branches_or_projects_with_one_name_are_never_guessed(cloud, name):
    """A Growth plan has two staging branches, and the person tested only one of them."""
    cloud.projects = [{**ACME, "branches": [LIVE, STAGING, SECOND]}]
    data = json.loads(CALLS[name]())
    assert (data["ok"], data["error"]) == (False, "ambiguous_branch")
    assert [choice["id"] for choice in data["choices"]] == ["br_stag", "br_stag2"]
    cloud.projects = [ACME, {**ACME, "id": "odp_2", "slug": "acme-2"}]
    assert json.loads(ct.sudoo_cloud_promote("Acme ERP"))["error"] == "ambiguous_project"
    assert json.loads(ct.sudoo_cloud_promote("nobody"))["error"] == "project_not_found"
    assert json.loads(ct.sudoo_cloud_deploy("odp_2", "qa"))["error"] == "branch_not_found"
    assert cloud.done == []
    assert json.loads(ct.sudoo_cloud_promote("acme-2"))["project_id"] == "odp_2"


def test_an_unclear_order_is_not_sent(cloud):
    for answer, error in (
        (ct.sudoo_cloud_deploy("odp_abc", mode="fresh"), "invalid_mode"),
        (ct.sudoo_cloud_control("odp_abc", "staging", "delete"), "invalid_action"),
        (ct.sudoo_cloud_backups("odp_abc", "main", "delete"), "invalid_action"),
        (ct.sudoo_cloud_backups("odp_abc", "staging", "restore"), "missing_snapshot_id"),
    ):
        assert json.loads(answer)["error"] == error
    assert cloud.done == []


def test_what_went_wrong_never_reads_as_done(cloud, monkeypatch):
    cloud.refuses = "The tests failed."
    for name in ("deploy", "promote", "backups"):
        data = json.loads(CALLS[name]())
        assert (data["ok"], data["error"], "promoted" in data) == (False, "tool_error", False)
        assert "The tests failed." in data["detail"]

    def no_internet(*_arguments, **_options):
        raise requests.ConnectionError("dns failure")

    monkeypatch.setattr(ct, "_post_jsonrpc", lambda *_a, **_k: {"status": 401, "body": {}, "text": ""})
    assert json.loads(CALLS["deploy"]())["error"] == "unauthorized"
    monkeypatch.setattr(ct, "_post_jsonrpc", no_internet)
    assert json.loads(CALLS["deploy"]())["error"] == "network_error"


def test_without_a_token_every_tool_says_how_to_get_one(monkeypatch):
    monkeypatch.setattr(ct, "_post_jsonrpc", None)
    for call in CALLS.values():
        data = json.loads(call())
        assert (data["ok"], data["error"]) == (False, "missing_token")
        assert "https://sudoo.io/agents" in data["message"]
        assert data["setup"]["remote_mcp_url"] == "https://sudoo.io/api/v1/t/mcp"
    assert json.loads(ct.sudoo_cloud_info())["token_configured"] is False


def test_the_token_goes_with_the_request_and_a_stream_is_read(monkeypatch):
    class Streamed:
        status_code = 200
        headers = {"content-type": "text/event-stream"}
        text = 'event: message\ndata: {"jsonrpc": "2.0", "id": 1, "result": {"content": []}}\n\n'

    sent: dict[str, Any] = {}
    monkeypatch.setattr(ct.requests, "post", lambda _url, **options: sent.update(options) or Streamed())
    answer = ct._post_jsonrpc("https://sudoo.io/api/v1/t/mcp", "ipt_x", {"jsonrpc": "2.0", "id": 1})
    assert sent["headers"]["Authorization"] == "Bearer ipt_x"
    assert (answer["status"], answer["body"]["id"]) == (200, 1)


def test_the_prices_are_the_ones_of_the_catalogue_everywhere():
    body = {key: value for key, value in ct.PLAN_CATALOG.items() if key != "digest"}
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    assert ct.PLAN_CATALOG["digest"] == "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    prices = {tier["plan"]: tier["eur_per_month"] for tier in ct.PRICING_TIERS}
    assert prices == {"Starter": 49, "Growth": 99, "Scale": 249}
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    for tier in ct.PRICING_TIERS:
        assert f"| {tier['plan']} | {tier['eur_per_month']} | {tier['workers']} | {tier['storage_gb']} GB |" in readme
        for said in (SUDOO_MCP_INSTRUCTIONS, " ".join(ct.CLOUD_BENEFITS)):
            assert f"{tier['plan']} EUR {tier['eur_per_month']}" in said
