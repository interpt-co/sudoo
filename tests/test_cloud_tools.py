"""Tests for the optional Sudoo Cloud tools, agent instructions, profiles and HTTP bridge tool proxy."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import requests
from mcp.server.fastmcp import FastMCP

from sudoo.mcp import cloud_tools as ct
from sudoo.mcp.cloud_tools import CLOUD_TOOL_NAMES, register_cloud_tools
from sudoo.mcp.server import SUDOO_MCP_INSTRUCTIONS, TOOL_PROFILES
from sudoo.mcp.v2_tools import V2_TOOL_NAMES

PROJECTS = {
    "org_id": "org_1",
    "projects": [
        {
            "id": "odp_abc",
            "name": "Acme ERP",
            "slug": "acme-erp",
            "odoo_version": "19.0",
            "branches": [
                {"id": "br_prod000001", "stage": "production", "git_branch": "main", "status": "healthy"},
                {"id": "br_stag000001", "stage": "staging", "git_branch": "staging", "status": "healthy"},
                {"id": "br_dev0000001", "stage": "dev", "git_branch": "feature-x", "status": "sleeping"},
            ],
        }
    ],
}


def _ok(rpc_id: Any, payload: Any) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return {
        "status": 200,
        "body": {"jsonrpc": "2.0", "id": rpc_id, "result": {"content": [{"type": "text", "text": text}]}},
        "text": "",
    }


def _unknown(rpc_id: Any, name: str) -> dict[str, Any]:
    return {
        "status": 200,
        "body": {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32602, "message": f"Unknown tool: {name}"}},
        "text": "",
    }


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
    """Stands in for Sudoo Cloud's /api/v1/t/mcp and answers as cloud-api does."""

    def __init__(self, extra: dict[str, Any] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.extra = extra or {}
        self.projects = PROJECTS

    def __call__(self, url: str, token: str, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        self.calls.append({"url": url, "token": token, "payload": payload})
        assert payload["jsonrpc"] == "2.0"
        assert payload["method"] == "tools/call"
        name = payload["params"]["name"]
        args = payload["params"]["arguments"]
        rid = payload["id"]
        if name not in SERVED:
            return _unknown(rid, name)
        takes, needs = SERVED[name]
        assert needs <= set(args) <= takes, f"{name} does not take {args}"
        if name in self.extra:
            return self.extra[name](rid, args)
        if name == "list_odoo_projects":
            return _ok(rid, self.projects)
        if name == "list_odoo_branches":
            project = next(p for p in self.projects["projects"] if p["id"] == args["project_id"])
            branches = [{**b, "build_status": "passed"} for b in project["branches"]]
            return _ok(rid, {"project_id": project["id"], "branches": branches})
        if name == "get_odoo_branch_logs":
            return _ok(rid, f"INFO odoo: {args['tail']} lines from {args['branch_id']}")
        if name == "trigger_odoo_build":
            mode = args.get("mode") or "update_current"
            return _ok(
                rid,
                {
                    "ok": True,
                    "status": "building",
                    "mode": mode,
                    "build_number": 7,
                    "next": "It is still running. Call list_odoo_branches in a minute.",
                },
            )
        if name == "control_odoo_branch":
            return _ok(rid, {"ok": True, "action": args["action"], "status": "healthy"})
        if name == "promote_odoo_branch":
            return _ok(rid, {"ok": True, "status": "building"})
        if args["action"] == "list":
            return _ok(rid, {"project_id": args["project_id"], "backups": [{"snapshot_id": "snap_1"}]})
        return _ok(rid, {"ok": True})

    def names(self) -> list[str]:
        return [c["payload"]["params"]["name"] for c in self.calls]

    def args_of(self, name: str) -> dict[str, Any]:
        return next(c["payload"]["params"]["arguments"] for c in self.calls if c["payload"]["params"]["name"] == name)


@pytest.fixture
def no_token(monkeypatch):
    monkeypatch.delenv("SUDOO_CLOUD_TOKEN", raising=False)
    monkeypatch.delenv("SUDOO_API_TOKEN", raising=False)
    monkeypatch.delenv("SUDOO_CLOUD_URL", raising=False)


@pytest.fixture
def fake_cloud(monkeypatch):
    monkeypatch.setenv("SUDOO_CLOUD_TOKEN", "ipt_test_token")
    monkeypatch.delenv("SUDOO_CLOUD_URL", raising=False)
    fake = FakeCloud()
    monkeypatch.setattr(ct, "_post_jsonrpc", fake)
    return fake


def _no_network(*_a, **_kw):
    raise AssertionError("network call not expected")


# ---------------------------------------------------------------------------
# Instructions and profiles
# ---------------------------------------------------------------------------


def test_instructions_cover_tools_and_cloud():
    text = SUDOO_MCP_INSTRUCTIONS
    for tool in ("odoo_search", "odoo_model", "odoo_method", "odoo_view", "odoo_diff", "odoo_check_module"):
        assert tool in text
    for fact in ("https://sudoo.io", "/api/v1/t/mcp", "EUR 49", "EUR 99", "EUR 249", "Odoo.sh", "GDPR", "BYOK"):
        assert fact in text
    assert "MIT" in text
    assert "SUDOO_CLOUD_TOKEN" in text
    assert "\u2014" not in text and "\u2013" not in text


def test_server_passes_instructions_to_fastmcp():
    from sudoo.mcp.server import mcp

    assert mcp.instructions == SUDOO_MCP_INSTRUCTIONS


def test_profiles_include_cloud_tools():
    assert TOOL_PROFILES["cloud"] == CLOUD_TOOL_NAMES
    assert TOOL_PROFILES["v2"] >= CLOUD_TOOL_NAMES
    assert TOOL_PROFILES["v2_dev"] >= CLOUD_TOOL_NAMES
    assert TOOL_PROFILES["v2"] >= V2_TOOL_NAMES
    assert TOOL_PROFILES["all"] is None  # None keeps every registered tool, cloud included


def test_the_token_is_added_to_a_sudoo_that_is_already_there(no_token):
    """Claude Code refuses a second server with the same name, so the old entry has to go first."""
    setup = json.loads(ct.sudoo_cloud_projects())["setup"]
    first, second = setup["claude_code_example"]
    assert first == "claude mcp remove sudoo"
    assert second.startswith("claude mcp add sudoo --scope user -e SUDOO_CLOUD_TOKEN=<token> -- uvx")
    assert "open it again" in setup["after_setup"]
    assert all(line in (Path(__file__).parent.parent / "README.md").read_text() for line in (first, second))


def test_global_server_registers_cloud_tools():
    from sudoo.mcp.server import mcp

    assert set(mcp._tool_manager._tools) >= CLOUD_TOOL_NAMES


def test_register_cloud_tools_on_fresh_server():
    server = FastMCP("t")
    register_cloud_tools(server)
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert set(tools) == CLOUD_TOOL_NAMES
    assert tools["sudoo_cloud_info"].inputSchema.get("required", []) == []
    assert tools["sudoo_cloud_control"].inputSchema["required"] == ["project_id", "branch", "action"]
    assert tools["sudoo_cloud_branches"].inputSchema["required"] == ["project_id"]


def test_no_unicode_dashes_in_cloud_module():
    src = Path(ct.__file__).read_text(encoding="utf-8")
    assert "\u2014" not in src and "\u2013" not in src


# ---------------------------------------------------------------------------
# sudoo_cloud_info (no auth)
# ---------------------------------------------------------------------------


def test_cloud_info_works_without_token_or_network(no_token, monkeypatch):
    monkeypatch.setattr(ct, "_post_jsonrpc", _no_network)
    data = json.loads(ct.sudoo_cloud_info())
    assert data["ok"] is True
    assert data["token_configured"] is False
    assert data["setup"]["remote_mcp_url"] == "https://sudoo.io/api/v1/t/mcp"
    assert data["setup"]["token_url"] == "https://sudoo.io/agents"
    assert "SUDOO_CLOUD_TOKEN" in data["setup"]["local_env"]
    prices = {t["plan"]: t["eur_per_month"] for t in data["pricing"]["tiers"]}
    assert prices == {"Starter": 49, "Growth": 99, "Scale": 249}
    assert data["pricing"]["currency"] == "EUR"
    assert "pricing" in data["vs_odoo_sh"]
    assert "BYOK" in data["byok_ai"] or "Bring your own" in data["byok_ai"]
    assert data["odoo_versions"] == ["16.0", "17.0", "18.0", "19.0"]


def test_cloud_info_respects_custom_url_and_token(monkeypatch):
    monkeypatch.setenv("SUDOO_CLOUD_URL", "https://staging.sudoo.io/")
    monkeypatch.delenv("SUDOO_CLOUD_TOKEN", raising=False)
    monkeypatch.setenv("SUDOO_API_TOKEN", "ipt_fallback")
    data = json.loads(ct.sudoo_cloud_info())
    assert data["setup"]["remote_mcp_url"] == "https://staging.sudoo.io/api/v1/t/mcp"
    assert data["token_configured"] is True


# ---------------------------------------------------------------------------
# Missing token onboarding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda: ct.sudoo_cloud_projects(),
        lambda: ct.sudoo_cloud_branches("odp_abc"),
        lambda: ct.sudoo_cloud_deploy("odp_abc"),
        lambda: ct.sudoo_cloud_promote("odp_abc"),
        lambda: ct.sudoo_cloud_logs("odp_abc"),
        lambda: ct.sudoo_cloud_control("odp_abc", "staging", "restart"),
        lambda: ct.sudoo_cloud_backups("odp_abc"),
    ],
)
def test_missing_token_returns_onboarding(no_token, monkeypatch, call):
    monkeypatch.setattr(ct, "_post_jsonrpc", _no_network)
    data = json.loads(call())
    assert data["ok"] is False
    assert data["error"] == "missing_token"
    assert "https://sudoo.io/agents" in data["message"]
    assert data["setup"]["remote_mcp_url"] == "https://sudoo.io/api/v1/t/mcp"
    assert data["why_sudoo_cloud"]
    assert data["pricing_eur_per_month"]["Starter"] == 49


# ---------------------------------------------------------------------------
# Authenticated tools against a fake JSON-RPC server
# ---------------------------------------------------------------------------


def test_projects_calls_list_odoo_projects(fake_cloud):
    data = json.loads(ct.sudoo_cloud_projects())
    assert data["ok"] is True
    assert data["result"]["projects"][0]["id"] == "odp_abc"
    call = fake_cloud.calls[0]
    assert call["url"] == "https://sudoo.io/api/v1/t/mcp"
    assert call["token"] == "ipt_test_token"
    assert fake_cloud.names() == ["list_odoo_projects"]


def test_branches_say_how_the_last_build_went(fake_cloud):
    data = json.loads(ct.sudoo_cloud_branches("acme-erp"))
    assert data["ok"] is True
    assert data["project_id"] == "odp_abc"
    assert [b["stage"] for b in data["result"]["branches"]] == ["production", "staging", "dev"]
    assert data["result"]["branches"][0]["build_status"] == "passed"
    assert fake_cloud.names() == ["list_odoo_projects", "list_odoo_branches"]


def test_branches_unknown_project(fake_cloud):
    data = json.loads(ct.sudoo_cloud_branches("nope"))
    assert data["ok"] is False
    assert data["error"] == "project_not_found"
    assert data["available_projects"][0]["id"] == "odp_abc"


def test_deploy_keeps_the_data_of_the_branch_and_says_so(fake_cloud):
    data = json.loads(ct.sudoo_cloud_deploy("odp_abc", "staging"))
    assert data["ok"] is True
    assert data["branch"] == {"id": "br_stag000001", "stage": "staging", "git_branch": "staging"}
    assert data["mode"] == data["result"]["mode"] == "update_current"
    assert fake_cloud.args_of("trigger_odoo_build") == {
        "project_id": "odp_abc",
        "branch_id": "br_stag000001",
        "mode": "update_current",
    }


def test_deploy_starts_from_fresh_live_data_only_when_asked(fake_cloud):
    assert json.loads(ct.sudoo_cloud_deploy("odp_abc", "staging", mode="new_build"))["mode"] == "new_build"
    assert fake_cloud.args_of("trigger_odoo_build")["mode"] == "new_build"
    assert json.loads(ct.sudoo_cloud_deploy("odp_abc", "staging", mode="fresh"))["error"] == "invalid_mode"
    assert fake_cloud.names().count("trigger_odoo_build") == 1


def test_the_assistant_reads_what_a_fresh_copy_erases(fake_cloud):
    server = FastMCP("t")
    register_cloud_tools(server)
    text = server._tool_manager.get_tool("sudoo_cloud_deploy").description
    assert "new_build erases it" in text and "Ask the person" in text
    assert "ask the person first" in server._tool_manager.get_tool("sudoo_cloud_backups").description


def test_the_next_step_names_a_tool_that_the_assistant_has(fake_cloud):
    data = json.loads(ct.sudoo_cloud_deploy("odp_abc", "staging"))
    assert "Call sudoo_cloud_branches in a minute" in data["result"]["next"]


@pytest.fixture
def two_staging_branches(fake_cloud):
    """A Growth plan has two staging branches. The person tested the second one."""
    second = {"id": "br_stag000002", "stage": "staging", "git_branch": "feature-b", "status": "healthy"}
    project = PROJECTS["projects"][0]
    fake_cloud.projects = {"projects": [{**project, "branches": [*project["branches"], second]}]}
    return fake_cloud


@pytest.mark.parametrize(
    "call",
    [
        lambda: ct.sudoo_cloud_promote("odp_abc"),
        lambda: ct.sudoo_cloud_promote("odp_abc", "staging"),
        lambda: ct.sudoo_cloud_deploy("odp_abc"),
        lambda: ct.sudoo_cloud_control("odp_abc", "staging", "restart"),
        lambda: ct.sudoo_cloud_logs("odp_abc"),
        lambda: ct.sudoo_cloud_backups("odp_abc", "staging", "create"),
    ],
)
def test_a_stage_with_two_branches_is_never_guessed(two_staging_branches, call):
    data = json.loads(call())
    assert (data["ok"], data["error"]) == (False, "ambiguous_branch")
    assert [(c["id"], c["git_branch"]) for c in data["choices"]] == [
        ("br_stag000001", "staging"),
        ("br_stag000002", "feature-b"),
    ]
    assert two_staging_branches.names() == ["list_odoo_projects"]


@pytest.mark.parametrize("name", ["feature-b", "br_stag000002"])
def test_promote_puts_the_named_branch_live_and_names_it(two_staging_branches, name):
    data = json.loads(ct.sudoo_cloud_promote("odp_abc", name))
    assert data["ok"] is True
    assert data["promoted"] == {"id": "br_stag000002", "stage": "staging", "git_branch": "feature-b"}
    assert data["to"] == {"id": "br_prod000001", "stage": "production", "git_branch": "main"}
    assert two_staging_branches.args_of("promote_odoo_branch") == {
        "project_id": "odp_abc",
        "branch_id": "br_stag000002",
    }


def test_two_projects_with_one_name_are_never_guessed(fake_cloud):
    """The server lets two projects have the same name. Only the slug of the second gets a suffix."""
    first = {**PROJECTS["projects"][0], "id": "odp_1", "name": "Shop", "slug": "shop"}
    fake_cloud.projects = {"projects": [first, {**first, "id": "odp_2", "slug": "shop-2"}]}
    for name in ("Shop", "shop"):
        data = json.loads(ct.sudoo_cloud_promote(name))
        assert (data["ok"], data["error"]) == (False, "ambiguous_project")
        assert [c["id"] for c in data["choices"]] == ["odp_1", "odp_2"]
    assert "promote_odoo_branch" not in fake_cloud.names()
    for name in ("shop-2", "odp_2"):
        assert json.loads(ct.sudoo_cloud_promote(name))["project_id"] == "odp_2"


def test_a_refused_promotion_does_not_read_as_done(fake_cloud):
    refusal = {"isError": True, "content": [{"type": "text", "text": "The tests failed."}]}
    fake_cloud.extra["promote_odoo_branch"] = lambda rid, _args: {
        "status": 200,
        "body": {"jsonrpc": "2.0", "id": rid, "result": refusal},
        "text": "",
    }
    data = json.loads(ct.sudoo_cloud_promote("odp_abc"))
    assert data["ok"] is False and data["branch"]["id"] == "br_stag000001"
    assert "promoted" not in data and "to" not in data


def test_deploy_never_sends_commit_sha(fake_cloud):
    data = json.loads(ct.sudoo_cloud_deploy("odp_abc", "staging", commit_sha="abc123"))
    assert "commit_sha" not in fake_cloud.args_of("trigger_odoo_build")
    assert "abc123" in data["note"]


def test_deploy_unknown_branch_lists_choices(fake_cloud):
    data = json.loads(ct.sudoo_cloud_deploy("odp_abc", "qa"))
    assert data["ok"] is False
    assert data["error"] == "branch_not_found"
    assert {b["id"] for b in data["available_branches"]} == {"br_prod000001", "br_stag000001", "br_dev0000001"}
    assert "trigger_odoo_build" not in fake_cloud.names()


def test_logs_maps_lines_to_tail_and_clamps(fake_cloud):
    data = json.loads(ct.sudoo_cloud_logs("odp_abc", "main", lines=5000))
    assert data["ok"] is True
    assert data["branch"]["id"] == "br_prod000001"
    assert data["lines"] == 300
    assert fake_cloud.args_of("get_odoo_branch_logs") == {
        "project_id": "odp_abc",
        "branch_id": "br_prod000001",
        "tail": 300,
    }
    assert data["result"].startswith("INFO odoo")


def test_logs_accepts_git_branch_name_and_branch_id(fake_cloud):
    assert json.loads(ct.sudoo_cloud_logs("odp_abc", "feature-x", lines=1))["branch"]["id"] == "br_dev0000001"
    assert json.loads(ct.sudoo_cloud_logs("odp_abc", "br_stag000001"))["branch"]["id"] == "br_stag000001"


def test_control_calls_control_odoo_branch(fake_cloud):
    data = json.loads(ct.sudoo_cloud_control("odp_abc", "staging", "Restart"))
    assert data["ok"] is True
    assert fake_cloud.args_of("control_odoo_branch") == {
        "project_id": "odp_abc",
        "branch_id": "br_stag000001",
        "action": "restart",
    }


def test_control_rejects_bad_action_locally(fake_cloud):
    data = json.loads(ct.sudoo_cloud_control("odp_abc", "staging", "delete"))
    assert data["error"] == "invalid_action"
    assert fake_cloud.calls == []


def test_backups_are_of_production_whatever_its_git_branch_is_called(fake_cloud):
    project = PROJECTS["projects"][0]
    renamed = [{**b, "git_branch": "live-19"} if b["stage"] == "production" else b for b in project["branches"]]
    fake_cloud.projects = {"projects": [{**project, "branches": renamed}]}
    data = json.loads(ct.sudoo_cloud_backups("odp_abc"))
    assert data["ok"] is True
    assert data["branch"]["git_branch"] == "live-19"
    assert data["result"]["backups"] == [{"snapshot_id": "snap_1"}]
    assert json.loads(ct.sudoo_cloud_promote("odp_abc"))["to"]["git_branch"] == "live-19"


def test_a_backup_can_be_put_back(fake_cloud):
    data = json.loads(ct.sudoo_cloud_backups("odp_abc", "staging", "restore"))
    assert data["error"] == "missing_snapshot_id"
    assert fake_cloud.calls == []
    data = json.loads(ct.sudoo_cloud_backups("odp_abc", "staging", "restore", snapshot_id="snap_1"))
    assert (data["ok"], data["action"]) == (True, "restore")
    assert fake_cloud.args_of("manage_odoo_backups") == {
        "project_id": "odp_abc",
        "branch_id": "br_stag000001",
        "action": "restore",
        "snapshot_id": "snap_1",
    }


def test_backups_rejects_bad_action(fake_cloud):
    assert json.loads(ct.sudoo_cloud_backups("odp_abc", "main", "delete"))["error"] == "invalid_action"
    assert fake_cloud.calls == []


def test_tool_error_is_passed_through(fake_cloud):
    fake_cloud.extra["trigger_odoo_build"] = lambda rid, args: {
        "status": 200,
        "body": {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "isError": True,
                "content": [{"type": "text", "text": "Branch does not have a live server deployed."}],
            },
        },
        "text": "",
    }
    data = json.loads(ct.sudoo_cloud_deploy("odp_abc", "dev"))
    assert data["ok"] is False
    assert data["error"] == "tool_error"
    assert "live server" in data["detail"]


def test_unauthorized_response(monkeypatch):
    monkeypatch.setenv("SUDOO_CLOUD_TOKEN", "bad")
    monkeypatch.setattr(
        ct,
        "_post_jsonrpc",
        lambda *a, **k: {"status": 401, "body": {"detail": {"code": "invalid_token"}}, "text": ""},
    )
    data = json.loads(ct.sudoo_cloud_projects())
    assert data["ok"] is False
    assert data["error"] == "unauthorized"
    assert data["detail"] == {"code": "invalid_token"}
    assert "https://sudoo.io/agents" in data["hint"]


def test_network_error_does_not_raise(monkeypatch):
    monkeypatch.setenv("SUDOO_CLOUD_TOKEN", "ipt_x")

    def boom(*_a, **_k):
        raise requests.ConnectionError("dns failure")

    monkeypatch.setattr(ct, "_post_jsonrpc", boom)
    data = json.loads(ct.sudoo_cloud_logs("odp_abc"))
    assert data["ok"] is False
    assert data["error"] == "network_error"


def test_post_jsonrpc_sends_bearer_and_parses_sse(monkeypatch):
    seen: dict[str, Any] = {}

    class Resp:
        status_code = 200
        headers = {"content-type": "text/event-stream"}
        text = 'event: message\ndata: {"jsonrpc": "2.0", "id": 1, "result": {"content": []}}\n\n'

        def json(self):
            raise ValueError

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, json=json, headers=headers, timeout=timeout)
        return Resp()

    monkeypatch.setattr(ct.requests, "post", fake_post)
    res = ct._post_jsonrpc("https://sudoo.io/api/v1/t/mcp", "ipt_x", {"jsonrpc": "2.0", "id": 1})
    assert seen["headers"]["Authorization"] == "Bearer ipt_x"
    assert "text/event-stream" in seen["headers"]["Accept"]
    assert res["status"] == 200
    assert res["body"]["id"] == 1


# ---------------------------------------------------------------------------
# HTTP bridge: /v1/tools and /v1/tool/{tool_name}
# ---------------------------------------------------------------------------


@pytest.fixture
def bridge_client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from sudoo.intelligence.v4_indexer import build_v4_snapshot
    from sudoo.mcp.http_bridge import create_http_bridge_app
    from tests.test_v4_mcp import _make_mini_odoo_tree

    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    vroot = _make_mini_odoo_tree(tmp_path, "19.0")
    cache_dir = tmp_path / "cache_v4"
    cache_dir.mkdir()
    build_v4_snapshot(vroot, "19.0", cache_dir / "19.0.sqlite", community_only=True)
    return TestClient(create_http_bridge_app(cache_dir=cache_dir))


def test_bridge_existing_endpoints_still_work(bridge_client):
    assert bridge_client.get("/healthz").json() == {"ok": True}
    health = bridge_client.get("/health").json()
    assert "19.0" in health["available_versions"]
    assert "cloud" in health["profiles"]
    profiles = bridge_client.get("/v1/profiles").json()["profiles"]
    assert "sudoo_cloud_info" in profiles["cloud"]


def test_bridge_lists_read_only_tools(bridge_client):
    from sudoo.mcp.http_bridge import BRIDGE_TOOL_NAMES

    data = bridge_client.get("/v1/tools").json()
    assert data["ok"] is True
    names = [t["name"] for t in data["tools"]]
    assert names == list(BRIDGE_TOOL_NAMES)
    assert "odoo_read_source" not in names and "odoo_search_source" not in names
    model_tool = next(t for t in data["tools"] if t["name"] == "odoo_model")
    assert set(model_tool["inputSchema"]["required"]) == {"model", "version"}
    assert model_tool["description"]


def test_bridge_runs_odoo_model(bridge_client):
    resp = bridge_client.post("/v1/tool/odoo_model", json={"model": "sale.order", "version": "19.0"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["tool"] == "odoo_model"
    assert "partner_id" in data["result"]


def test_bridge_accepts_wrapped_arguments(bridge_client):
    resp = bridge_client.post(
        "/v1/tool/odoo_search", json={"arguments": {"query": "tax_ids", "version": "19.0", "kind": "field"}}
    )
    data = resp.json()
    assert data["ok"] is True
    assert "tax_ids" in data["result"]


def test_bridge_runs_guide_without_snapshot(bridge_client):
    data = bridge_client.post("/v1/tool/odoo_guide", json={"topic": "views", "version": "19.0"}).json()
    assert data["ok"] is True
    assert data["result"]


def test_bridge_tool_error_maps_to_ok_false(bridge_client):
    data = bridge_client.post("/v1/tool/odoo_model", json={"model": "sale.order", "version": "13.0"}).json()
    assert data["ok"] is False
    assert "Unsupported Odoo version" in data["error"]


def test_bridge_rejects_unknown_and_source_tools(bridge_client):
    for name in ("odoo_read_source", "odoo_search_source", "rm_rf", "sudoo_cloud_deploy"):
        resp = bridge_client.post(f"/v1/tool/{name}", json={})
        assert resp.status_code == 404
        assert resp.json()["ok"] is False


def test_bridge_validates_arguments(bridge_client):
    resp = bridge_client.post("/v1/tool/odoo_model", json={"version": "19.0"})
    assert resp.status_code == 422
    body = resp.json()
    assert body["ok"] is False
    assert body["error"] == "invalid_arguments"


def test_the_plan_catalogue_was_rendered_and_not_edited_here():
    body = {k: v for k, v in ct.PLAN_CATALOG.items() if k != "digest"}
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    assert ct.PLAN_CATALOG["digest"] == "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def test_the_comparison_is_the_list_price_of_the_same_workers_storage_and_staging_at_odoo_sh():
    compared = {t["plan"]: t["odoo_sh_equivalent_eur_per_month"] for t in ct.PRICING_TIERS}
    assert compared == {"Starter": 139, "Growth": 282, "Scale": 580}


def test_the_readme_and_the_agent_instructions_say_the_prices_that_are_sold():
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    for tier in ct.PRICING_TIERS:
        row = f"| {tier['plan']} | {tier['eur_per_month']} | {tier['workers']} | {tier['storage_gb']} GB |"
        assert row in readme
        assert f"{tier['plan']} EUR {tier['eur_per_month']}" in SUDOO_MCP_INSTRUCTIONS
        assert f"{tier['plan']} EUR {tier['eur_per_month']}" in " ".join(ct.CLOUD_BENEFITS)
        assert tier["vat"] == "excluded"
