"""Unit tests for the revived sudoo-mcp & multi-model BYOK agent wrapper."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from mcp.server.fastmcp import FastMCP

from sudoo.intelligence.deep_diff import DeepDiffEngine
from sudoo.intelligence.module_parser import FieldDef, MethodDef, ViewDef
from sudoo.intelligence.snapshot import ModelSnapshot, ModuleManifest, SnapshotStore, VersionSnapshot
from sudoo.intelligence.sqlite_store import SQLiteSnapshotStore, compile_json_to_sqlite
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.mcp.http_bridge import create_http_bridge_app
from sudoo.mcp.server import AppContext, apply_tool_profile, diff_field, get_migration_plan
from sudoo.workspace.agent.providers import (
    anthropic_history_to_openai,
    anthropic_tools_to_openai,
    detect_provider,
)
from sudoo.workspace.agent.tools import ROOT_ONLY_MCP_TOOLS, ToolRegistry
from sudoo.workspace.agent.tools.filesystem import read_file, write_file
from sudoo.workspace.agent.tools.web import validate_public_url


def _sample_snapshot(
    version: str,
    *,
    renamed: bool = False,
    compute_source: str = "def _compute_amount(self):\n    for l in self:\n        l.price_subtotal = l.price_unit\n",
) -> VersionSnapshot:
    snap = VersionSnapshot(version=version)
    snap.modules["sale"] = ModuleManifest(name="Sales", version=f"{version}.1.0", depends=["base"])
    uom_name = "product_uom_id" if renamed else "product_uom"
    snap.models["sale.order.line"] = ModelSnapshot(
        name="sale.order.line",
        fields={
            uom_name: FieldDef(
                name=uom_name,
                field_type="Many2one",
                comodel_name="uom.uom",
                required=True,
            ),
            "price_subtotal": FieldDef(
                name="price_subtotal",
                field_type="Monetary",
                compute="_compute_amount",
                store=True,
            ),
        },
        methods={
            "_compute_amount": MethodDef(
                name="_compute_amount",
                source=compute_source,
            ),
        },
        source_modules=["sale"],
    )
    snap.views["sale.view_order_form"] = ViewDef(
        xml_id="sale.view_order_form",
        model="sale.order",
        view_type="form",
        arch="<form><field name='partner_id'/></form>",
        source_file="addons/sale/views/sale_order_views.xml",
    )
    return snap


def test_sqlite_snapshot_roundtrip_and_indexed_queries(tmp_path: Path):
    snap = _sample_snapshot("18.0")
    json_path = tmp_path / "18.0.json"
    SnapshotStore().save(snap, json_path)

    sqlite_path = compile_json_to_sqlite(json_path)
    assert sqlite_path.is_file()

    store = SQLiteSnapshotStore()
    loaded = store.load(sqlite_path)
    assert loaded.version == "18.0"
    assert "sale.order.line" in loaded.models
    assert "product_uom" in loaded.models["sale.order.line"].fields
    assert "sale.view_order_form" in loaded.views

    # Direct indexed lookups without loading full snapshot
    model = store.get_model(sqlite_path, "sale.order.line")
    assert model is not None
    assert model.fields["product_uom"].comodel_name == "uom.uom"
    assert store.get_model(sqlite_path, "sale.order.line", installed_modules={"other"}) is None
    assert store.search_models(sqlite_path, "order.line") == ["sale.order.line"]
    assert store.find_field_models(sqlite_path, "price_subtotal") == [("sale.order.line", "Monetary")]
    stats = store.stats(sqlite_path)
    assert stats["models"] == 1
    assert stats["fields"] == 2
    assert stats["methods"] == 1


async def test_get_migration_plan_detects_field_renames_and_diff_field_compute_change(tmp_path: Path):
    old_snap = _sample_snapshot(
        "18.0",
        renamed=False,
        compute_source="def _compute_amount(self):\n    return 1\n",
    )
    new_snap = _sample_snapshot(
        "19.0",
        renamed=True,
        compute_source="def _compute_amount(self):\n    return 2 * self.discount\n",
    )

    app_ctx = AppContext(
        snapshot_builder=SimpleNamespace(),
        snapshot_store=SnapshotStore(),
        sqlite_store=SQLiteSnapshotStore(),
        diff_engine=DeepDiffEngine(),
        source_path=None,
        cache_dir=tmp_path,
    )
    app_ctx._snapshots["18.0"] = old_snap
    app_ctx._snapshots["19.0"] = new_snap

    fake_ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app_ctx))

    # 1. diff_field must surface compute method body change
    field_report = await diff_field(fake_ctx, "sale.order.line", "price_subtotal", "18.0", "19.0")
    assert "Compute method changed" in field_report
    assert "_compute_amount" in field_report

    # 2. get_migration_plan must not drop FieldRenameDiff (.old / .new)
    mod_dir = tmp_path / "custom_sale_uom"
    (mod_dir / "models").mkdir(parents=True)
    (mod_dir / "__manifest__.py").write_text("{'name': 'Custom', 'version': '18.0.1.0.0', 'depends': ['sale']}\n")
    (mod_dir / "__init__.py").write_text("from . import models\n")
    (mod_dir / "models" / "__init__.py").write_text("from . import sale_order_line\n")
    (mod_dir / "models" / "sale_order_line.py").write_text(
        "from odoo import models\n"
        "class SaleOrderLine(models.Model):\n"
        "    _inherit = 'sale.order.line'\n"
        "    def _custom(self):\n"
        "        return self.product_uom\n"
    )
    plan_report = await get_migration_plan(fake_ctx, str(mod_dir), "18.0", "19.0")
    assert "product_uom" in plan_report
    assert "product_uom_id" in plan_report


def test_curated_yaml_knowledge_base_is_factually_accurate():
    kb = KnowledgeLoader()

    c17 = kb.load("16.0", "17.0")
    assert all(r.old != "detailed_type" for r in c17.field_renames)
    assert all(r.old != "type" or r.model != "account.move" for r in c17.field_renames)
    assert any(
        r.model == "stock.move" and r.old == "reserved_availability" and r.new == "quantity" for r in c17.field_renames
    )
    assert any(vc.old == "attrs" for vc in c17.view_changes)

    c18 = kb.load("17.0", "18.0")
    assert all(rem.field != "payment_term_id" for rem in c18.field_removals)
    assert any(
        r.model == "product.template" and r.old == "detailed_type" and r.new == "type" for r in c18.field_renames
    )
    assert any(vc.old == "<tree>" and vc.new == "<list>" for vc in c18.view_changes)

    c19 = kb.load("18.0", "19.0")
    assert any(
        r.model == "sale.order.line" and r.old == "product_uom" and r.new == "product_uom_id" for r in c19.field_renames
    )
    assert any(r.model == "sale.order.line" and r.old == "tax_id" and r.new == "tax_ids" for r in c19.field_renames)
    assert any(rem.model == "sale.order.line" and rem.field == "product_packaging_id" for rem in c19.field_removals)


def test_task_scoped_mcp_profiles_prune_unused_and_rag_tools():
    server = FastMCP("profile-test")
    for name in (
        "get_model",
        "diff_model",
        "analyze_module",
        "install_module",
        "rag_search",
        "rag_status",
        "summarize",
    ):
        server.tool(name=name)(lambda n=name: n)

    active = apply_tool_profile(server, "upgrade", include_rag=False)
    assert active == ["analyze_module", "diff_model", "get_model"]
    assert "rag_search" not in active
    assert "install_module" not in active


def test_http_bridge_endpoints(tmp_path: Path):
    # Pre-seed SQLite snapshots so /v1/analyze exercises the indexed SQLite path too
    SQLiteSnapshotStore().save(_sample_snapshot("18.0", renamed=False), tmp_path / "18.0.sqlite")
    SQLiteSnapshotStore().save(_sample_snapshot("19.0", renamed=True), tmp_path / "19.0.sqlite")

    app = create_http_bridge_app(cache_dir=tmp_path)
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert "18.0" in health.json()["available_versions"]

    profiles = client.get("/v1/profiles")
    assert profiles.status_code == 200
    assert "upgrade" in profiles.json()["profiles"]

    res = client.post(
        "/v1/analyze",
        json={
            "task_kind": "upgrade",
            "prompt": "Upgrade custom_logistics from 18.0 to 19.0",
            "from_version": "18.0",
            "to_version": "19.0",
            "modules": ["custom_logistics"],
        },
    )
    assert res.status_code == 200
    payload = res.json()
    assert payload["ok"] is True
    assert payload["migration_plan"]["from_version"] == "18.0"
    assert payload["migration_plan"]["to_version"] == "19.0"
    assert payload["migration_plan"]["counts"]["critical"] >= 2
    assert any(t["name"] == "diff_model" for t in payload["tools"])


def test_multimodel_byok_provider_detection_and_translation():
    assert detect_provider("claude-sonnet-4-6") == "anthropic"
    assert detect_provider("gpt-4.1") == "openai"
    assert detect_provider("o4-mini") == "openai"
    assert detect_provider("gemini-2.5-pro") == "gemini"
    assert detect_provider("anthropic/claude-sonnet-4") == "openrouter"
    assert detect_provider("custom-model", explicit_provider="openrouter") == "openrouter"

    tools = anthropic_tools_to_openai(
        [{"name": "diff_model", "description": "Diff a model", "input_schema": {"type": "object", "properties": {}}}]
    )
    assert tools[0]["type"] == "function"
    assert tools[0]["function"]["name"] == "diff_model"

    history = [
        {"role": "user", "content": "Check sale.order"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Checking..."},
                {"type": "tool_use", "id": "tu_1", "name": "diff_model", "input": {"model": "sale.order"}},
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": [{"type": "text", "text": "ok"}]}],
        },
    ]
    oai = anthropic_history_to_openai("System prompt", history)
    assert oai[0] == {"role": "system", "content": "System prompt"}
    assert oai[2]["tool_calls"][0]["function"]["name"] == "diff_model"
    assert oai[3] == {"role": "tool", "tool_call_id": "tu_1", "content": "ok"}


async def test_subagent_tool_registry_strips_root_terminal_tools():
    fake_bridge = SimpleNamespace(
        get_tool_params=lambda: [
            {"name": "get_model", "description": "", "input_schema": {"type": "object"}},
            {"name": "signal_completion", "description": "", "input_schema": {"type": "object"}},
            {"name": "signal_failure", "description": "", "input_schema": {"type": "object"}},
            {"name": "submit_analysis", "description": "", "input_schema": {"type": "object"}},
        ],
        call_tool=AsyncMock(return_value=("ok", False)),
    )
    root_reg = ToolRegistry(mcp_bridge=fake_bridge, recursion_depth=0)
    root_names = {t["name"] for t in root_reg.get_all_tool_params()}
    assert ROOT_ONLY_MCP_TOOLS.issubset(root_names)
    assert "finish_subtask" not in root_names

    child_reg = root_reg.create_child_registry(1)
    child_names = {t["name"] for t in child_reg.get_all_tool_params()}
    assert not (child_names & ROOT_ONLY_MCP_TOOLS)
    assert "finish_subtask" in child_names
    assert "get_model" in child_names

    # Direct dispatch to signal_completion from child is blocked
    out, is_err = await child_reg.dispatch("signal_completion", {"summary": "bad"})
    assert is_err is True
    assert "finish_subtask" in out

    # finish_subtask succeeds safely
    out2, is_err2 = await child_reg.dispatch("finish_subtask", {"summary": "done"})
    assert is_err2 is False
    assert out2 == "done"


async def test_ssrf_and_workspace_path_confinement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for bad_url in (
        "file:///etc/passwd",
        "http://127.0.0.1:8069/web",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://localhost:8000/",
    ):
        with pytest.raises(ValueError):
            validate_public_url(bad_url)

    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret")

    monkeypatch.setenv("SUDOO_WORKSPACE_ROOT", str(ws))
    monkeypatch.setenv("SUDOO_ALLOWED_READ_ROOTS", "")

    # Allowed inside workspace
    res = await write_file(str(ws / "addon.py"), "x = 1\n")
    assert "Written 1 lines" in res
    txt = await read_file(str(ws / "addon.py"))
    assert "x = 1" in txt

    # Blocked outside workspace
    with pytest.raises(PermissionError):
        await read_file(str(outside))
    with pytest.raises(PermissionError):
        await write_file(str(outside), "overwrite")
