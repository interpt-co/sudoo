"""Where sudoo has no change list, it says so and never calls a module compatible."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from sudoo.commands import knowledge
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.mcp.http_bridge import create_http_bridge_app
from sudoo.mcp.server import analyze_module, get_migration_plan, get_version_conventions, query_version_changes

NO_LIST = "no change list for 14.0 to 15.0, 15.0 to 16.0"


@pytest.fixture
def module(tmp_path: Path) -> str:
    (tmp_path / "mod" / "models").mkdir(parents=True)
    (tmp_path / "mod" / "__init__.py").write_text("")
    (tmp_path / "mod" / "__manifest__.py").write_text("{'name': 'Mod', 'version': '16.0.1.0.0', 'depends': ['sale']}")
    return str(tmp_path / "mod")


def _no_snapshots() -> SimpleNamespace:
    async def get_snapshot_async(version: str):
        raise FileNotFoundError(f"No snapshot for {version}")

    app = SimpleNamespace(get_snapshot_async=get_snapshot_async)
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))


async def test_every_tool_names_the_missing_steps(module):
    outputs = [
        await get_migration_plan(_no_snapshots(), module, "14.0", "16.0"),
        await analyze_module(_no_snapshots(), module, "14.0", "16.0"),
        await query_version_changes(_no_snapshots(), "14.0", "16.0"),
    ]
    for output in outputs:
        assert NO_LIST in output
        assert "compatible" not in output
    assert "no change list for 15.0 to 16.0" in await get_version_conventions(_no_snapshots(), "16.0")


async def test_a_plan_without_snapshots_says_that_nothing_was_compared(module):
    plan = await get_migration_plan(_no_snapshots(), module, "15.0", "16.0")
    assert "This plan is not complete" in plan and "could not be compared" in plan
    assert "compatible" not in plan


def test_the_command_and_the_bridge_name_the_missing_steps():
    app = typer.Typer()
    app.command()(knowledge.show)
    result = CliRunner().invoke(app, ["--from", "14.0", "--to", "16.0"])
    assert NO_LIST in " ".join(result.output.split())

    client = TestClient(create_http_bridge_app())
    body = {"task_kind": "upgrade", "from_version": "15.0", "to_version": "16.0", "prompt": ""}
    plan = client.post("/v1/analyze", json=body).json()["migration_plan"]
    assert any("no change list for 15.0 to 16.0" in item["detail"] for item in plan["items"])


def test_the_upgrade_to_20_has_a_list():
    changes = KnowledgeLoader().load("19.0", "20.0")
    assert changes.gap_note == ""
    assert {"sec_ir_access_20", "owl_version_3_20"} <= {rule.id for rule in changes.rules}


def test_a_screen_that_the_new_version_refuses_is_critical_in_the_plan():
    body = {"task_kind": "upgrade", "from_version": "17.0", "to_version": "18.0", "prompt": ""}
    items = TestClient(create_http_bridge_app()).post("/v1/analyze", json=body).json()["migration_plan"]["items"]
    assert {i["severity"] for i in items if "<tree> -> <list>" in i["title"]} == {"critical"}
