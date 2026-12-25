"""The HTTP bridge of Sudoo Cloud: lookups, and the check of files that somebody on another machine sends."""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import tempfile

import pytest
from fastapi.testclient import TestClient

from sudoo.mcp import check_process, http_bridge

ENCRYPTED = "from pyarmor_runtime import __pyarmor__\n__pyarmor__(__name__, __file__, b'x')\n"
LABEL = '<odoo>\n  <template id="label"><div t-field="doc.name"/></template>\n</odoo>'


def module(folder: str, files: dict[str, str], **manifest) -> dict[str, str]:
    manifest = {"name": folder, "version": "18.0.1.0.0", "license": "LGPL-3", "depends": ["sale"], **manifest}
    return {
        f"{folder}/{path}": text
        for path, text in {"__manifest__.py": repr(manifest), "__init__.py": "", **files}.items()
    }


def adds_field(name: str, depends: str, after: str, field: str, code: str) -> dict[str, str]:
    """A module that adds a field to a sales order and shows it after another one."""
    view = f"""<odoo><record id="order_form" model="ir.ui.view">
      <field name="name">order</field><field name="model">sale.order</field>
      <field name="inherit_id" ref="sale.view_order_form"/>
      <field name="arch" type="xml"><xpath expr="{after}" position="after"><field name="{field}"/></xpath></field>
    </record></odoo>"""
    files = {
        "__init__.py": "from . import models\n",
        "models/__init__.py": "from . import order\n",
        "models/order.py": f"from odoo import api, fields, models\n\nclass Order(models.Model):\n{code}",
        "views/order.xml": view,
    }
    return module(f"addons/{name}", files, version="1.0", depends=[depends], data=["views/order.xml"])


# A module that only adds a report, and nothing of it changed in 19.0.
REPORT = module("my_report", {"report/label.xml": LABEL}, data=["report/label.xml"])
SHOP = adds_field(
    "shop",
    "sale",
    "//field[@name='order_line']/list/field[@name='tax_id']",
    "description",
    """    _inherit = "sale.order.line"
    # tax_id was the name before
    _sql_constraints = [("a", "check(1 > 0)", "No")]

    def tax(self):
        return self.tax_id
""",
)


@pytest.fixture
def bridge(odoo, tmp_path, monkeypatch) -> TestClient:
    """With the folder in which the modules of a request are written down."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    folders = {odoo(version, community_only=True).path.parent for version in ("18.0", "19.0")}
    return TestClient(http_bridge.create_http_bridge_app(cache_dir=folders.pop()))


def check(bridge: TestClient, files: dict[str, str], version: str = "19.0", **more) -> dict:
    answer = bridge.post("/v1/check", json={"version": version, "files": files, **more})
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_a_lookup_answers_and_nothing_reads_the_files_of_this_machine(bridge):
    answer = bridge.post("/v1/tool/odoo_model", json={"arguments": {"model": "sale.order", "version": "19.0"}}).json()
    assert answer["ok"] and "partner_id" in answer["result"]
    answer = bridge.post("/v1/tool/odoo_model", json={"model": "sale.order", "version": "13.0"}).json()
    assert not answer["ok"] and "Unsupported Odoo version" in answer["error"]
    answer = bridge.post("/v1/tool/odoo_model", json={"version": "19.0"})
    assert (answer.status_code, answer.json()["missing"]) == (422, ["model"])

    assert bridge.get("/healthz").json() == {"ok": True}  # or the hosted lookups are taken for dead

    offered = {tool["name"] for tool in bridge.get("/v1/tools").json()["tools"]}
    for name in ("odoo_read_source", "odoo_search_source", "odoo_check_module", "sudoo_cloud_deploy"):
        assert name not in offered
        assert bridge.post(f"/v1/tool/{name}", json={"module_path": "/etc", "version": "19.0"}).status_code == 404
    for path in ("../shop/a.py", "/etc/shop/a.py", "shop/../../x/a.py", "shop\\..\\a.py"):
        refused = bridge.post("/v1/check", json={"version": "19.0", "files": {**REPORT, path: "{}"}})
        assert refused.status_code == 422 and "not a path inside a repository" in refused.json()["error"], path


def test_the_check_says_what_the_step_to_a_newer_version_breaks(bridge, tmp_path):
    [fine] = check(bridge, SHOP, "18.0")["modules"]
    assert (fine["critical"], fine["folder"]) == (0, "addons/shop"), fine["findings"]
    report, shop = sorted(check(bridge, {**SHOP, **REPORT}, from_version="18.0")["modules"], key=lambda m: m["name"])
    # Only its version has to change, or 19.0 does not install it.
    assert [f["where"] for f in report["findings"]] == ["my_report/__manifest__.py:1"]
    code = {f["where"].rpartition(":")[2] for f in shop["findings"] if "models/order.py" in f["where"]}
    assert code == {"6", "9"}  # and not the comment in line 5
    assert any("views/order.xml" in f["where"] for f in shop["findings"] if f["severity"] == "critical")
    assert not list(tmp_path.iterdir())


def test_the_check_never_calls_code_fine_that_nobody_could_read(bridge):
    locked = module("locked", {"__init__.py": ENCRYPTED}, depends=["till"])
    broken = {"broken/__manifest__.py": "{'name': ", "broken/__init__.py": ""}
    modules = check(bridge, {**REPORT, **locked, **broken}, from_version="18.0")["modules"]
    assert {m["name"]: (m["not_read"], m["not_here"]) for m in modules} == {
        "broken": (["broken/__manifest__.py"], []),
        "locked": (["locked/__init__.py"], ["till"]),
        "my_report": ([], []),
    }


def test_a_module_may_build_on_another_one_of_the_repository(bridge):
    start = "    _inherit = 'sale.order'\n"
    files = adds_field("bakery", "sale", "//field[@name='partner_id']", "oven", f"{start}    oven = fields.Char()\n")
    heat = "    heat = fields.Char(compute='_heat')\n    @api.depends('oven')\n    def _heat(self): ...\n"
    files |= adds_field("toaster", "bakery", "//field[@name='oven']", "heat", start + heat)
    assert [(m["name"], m["critical"]) for m in check(bridge, files)["modules"]] == [("bakery", 0), ("toaster", 0)]


def test_a_manifest_does_not_lead_the_check_out_of_the_module(bridge, tmp_path):
    """The answer is the same for a file that this machine has and for one that it does not have."""
    (tmp_path / "there.csv").write_text("id,name")
    path = "my_report/__manifest__.py"
    for start in ("../" * 20 + str(tmp_path).lstrip("/"), str(tmp_path)):
        said = set()
        for name in ("there.csv", "nowhere.csv"):
            out = f"{start}/{name}"
            values = {"data": ["report/label.xml", out], "assets": {"web.assets_backend": [f"my_report/{out}"]}}
            manifest = repr({**ast.literal_eval(REPORT[path]), "version": "19.0.1.0.0", **values})
            [answer] = check(bridge, {**REPORT, path: manifest})["modules"]
            assert ["outside of the module" in f["message"] for f in answer["findings"]] == [True, True]
            said.add(str(answer).replace(name, ""))
        assert len(said) == 1


def test_a_check_that_takes_too_long_is_stopped_and_its_place_is_free(bridge, tmp_path, monkeypatch):
    # To look for a file in a deep folder in every possible way takes longer than anybody waits.
    assets = {"web.assets_backend": [f"till/{'**/' * 30}nothing.js"]}
    endless = module("till", {f"{'deep/' * 30}README.md": "About the till. " * 200}, assets=assets)
    monkeypatch.setattr(check_process, "STOP_AFTER_S", 1.0)
    for _ in range(http_bridge.FILES_AT_ONCE + 1):  # more than there are places
        answer = bridge.post("/v1/check", json={"version": "19.0", "files": endless})
        assert (answer.status_code, answer.json()["code"]) == (413, "too_much")
    assert not list(tmp_path.iterdir())

    # What was finished until then is not lost.
    finished = {"name": "my_report", "folder": "my_report", "findings": [], "unread": [], "unseen": []}
    lines = [json.dumps({"names": ["my_report", "till"]}), json.dumps(finished), '{"name": "til']

    def stopped(command, **_options):
        raise subprocess.TimeoutExpired(command, 1, output="\n".join(lines).encode())

    monkeypatch.setattr(check_process.subprocess, "run", stopped)
    both = check(bridge, {**endless, **REPORT})
    assert ([m["name"] for m in both["modules"]], both["not_checked"]) == (["my_report"], ["till"])


def test_a_check_waits_for_its_turn_and_a_lookup_does_not(bridge, monkeypatch):
    monkeypatch.setattr(http_bridge, "WAIT_FOR_A_TURN_S", 0.01)
    bridge.app.state.turns = asyncio.Semaphore(0)  # somebody else has all of them
    answer = bridge.post("/v1/check", json={"version": "19.0", "files": REPORT})
    assert (answer.status_code, answer.json()["code"]) == (503, "busy")
    assert bridge.post("/v1/tool/odoo_model", json={"model": "sale.order", "version": "19.0"}).json()["ok"]
