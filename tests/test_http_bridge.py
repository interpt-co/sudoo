"""What the HTTP bridge answers to a caller whose files and Odoo are on another machine."""

from __future__ import annotations

import ast
import asyncio
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sudoo.intelligence.v4_indexer import build_v4_snapshot
from sudoo.mcp import check_process, http_bridge
from sudoo.mcp.http_bridge import create_http_bridge_app
from tests.test_v4_mcp import _make_mini_odoo_tree

# A module that only adds a report, and nothing of it changed in 19.0.
REPORT = {
    "my_report/__manifest__.py": '{"name": "My report", "version": "18.0.1.0.0", "depends": ["sale"], '
    '"license": "LGPL-3", "data": ["report/label.xml"]}',
    "my_report/__init__.py": "",
    "my_report/report/label.xml": '<odoo>\n  <template id="label"><div t-field="doc.name"/></template>\n</odoo>',
}
SHOP = {
    "addons/shop/__manifest__.py": '{"name": "Shop", "version": "18.0.1.0.0", "depends": ["sale"], '
    '"license": "LGPL-3", "data": ["views/order.xml"]}',
    "addons/shop/__init__.py": "from . import models\n",
    "addons/shop/models/__init__.py": "from . import line\n",
    "addons/shop/models/line.py": """from odoo import fields, models

class Line(models.Model):
    _inherit = "sale.order.line"

    # tax_id was the name before
    margin = fields.Float()
    _sql_constraints = [("margin_ok", "check(margin >= 0)", "No loss")]

    def tax(self):
        return self.tax_id
""",
    "addons/shop/views/order.xml": """<odoo>
  <record id="order_form" model="ir.ui.view">
    <field name="name">order.form</field>
    <field name="model">sale.order</field>
    <field name="inherit_id" ref="sale.view_order_form"/>
    <field name="arch" type="xml">
      <xpath expr="//field[@name='order_line']/list/field[@name='tax_id']" position="after">
        <field name="margin"/>
      </xpath>
    </field>
  </record>
</odoo>""",
}


@pytest.fixture(scope="module")
def bridge(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    root = tmp_path_factory.mktemp("odoo")
    cache = root / "snapshots"
    cache.mkdir()
    for version in ("18.0", "19.0"):
        source = _make_mini_odoo_tree(root, version)
        if version == "18.0":
            for path in (source / "odoo" / "addons" / "sale").rglob("*.*"):
                if path.suffix in (".py", ".xml"):
                    path.write_text(path.read_text().replace("tax_ids", "tax_id"), encoding="utf-8")
        build_v4_snapshot(source, version, cache / f"{version}.sqlite", community_only=True)
    return TestClient(create_http_bridge_app(cache_dir=cache))


def check(bridge: TestClient, files: dict[str, str], version: str = "19.0", **more) -> dict:
    answer = bridge.post("/v1/check", json={"version": version, "files": files, **more})
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.fixture
def workplace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder in which the modules of a request are written down."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def test_the_check_reads_the_files_it_is_sent(bridge: TestClient, workplace: Path):
    answer = bridge.post("/v1/check", json={"version": "19.0", "files": SHOP}).json()
    (shop,) = answer["modules"]
    assert (shop["name"], shop["folder"]) == ("shop", "addons/shop")
    wrong = {f["where"].partition(":")[0] for f in shop["findings"] if f["severity"] == "critical"}
    assert "addons/shop/views/order.xml" in wrong and shop["critical"] >= 1

    fine = bridge.post("/v1/check", json={"version": "18.0", "files": SHOP}).json()["modules"][0]
    assert fine["critical"] == 0, fine["findings"]
    assert not list(workplace.iterdir())


def test_the_check_for_a_newer_version_says_what_the_step_breaks(bridge: TestClient):
    # `tax_id` in a method is something that no comparison of screens and fields sees.
    body = {"version": "19.0", "from_version": "18.0", "files": {**SHOP, **REPORT}}
    report, shop = bridge.post("/v1/check", json=body).json()["modules"]
    # Only its version has to change, or 19.0 does not install it.
    assert [f["where"] for f in report["findings"]] == ["my_report/__manifest__.py:1"]
    assert shop["critical"] >= 2
    where = {f["where"] for f in shop["findings"]}
    assert {"addons/shop/models/line.py:8", "addons/shop/models/line.py:11"} <= where
    assert any(place.startswith("addons/shop/views/order.xml:") for place in where)
    # A comment may name what is gone.
    assert "addons/shop/models/line.py:6" not in where
    alone = bridge.post("/v1/check", json={**body, "modules": ["my_report"]}).json()["modules"]
    assert [m["name"] for m in alone] == ["my_report"]


def test_the_step_to_a_newer_version_never_calls_code_fine_that_nobody_could_read(bridge: TestClient):
    locked = {
        "locked/__manifest__.py": '{"name": "Locked", "version": "18.0.1.0.0", "license": "LGPL-3", "depends": ["till"]}',
        "locked/__init__.py": "from pyarmor_runtime import __pyarmor__\n__pyarmor__(__name__, __file__, b'x')\n",
    }
    broken = {"broken/__manifest__.py": "{'name': ", "broken/__init__.py": ""}
    modules = check(bridge, {**REPORT, **locked, **broken}, from_version="18.0")["modules"]
    assert {m["name"]: (m["not_read"], m["not_here"]) for m in modules} == {
        "broken": (["broken/__manifest__.py"], []),
        "locked": (["locked/__init__.py"], ["till"]),
        "my_report": ([], []),
    }


def test_the_check_takes_no_folder_of_this_machine(bridge: TestClient, tmp_path: Path):
    assert "odoo_check_module" not in [t["name"] for t in bridge.get("/v1/tools").json()["tools"]]
    by_folder = {"module_path": str(tmp_path), "version": "19.0"}
    assert bridge.post("/v1/tool/odoo_check_module", json=by_folder).status_code == 404
    for path in ("../shop/__manifest__.py", "/etc/shop/__manifest__.py", "shop/../../x/a.py", "shop\\..\\a.py"):
        refused = bridge.post("/v1/check", json={"version": "19.0", "files": {**REPORT, path: "{}"}})
        assert refused.status_code == 422 and "not a path inside a repository" in refused.json()["error"], path


def with_manifest(**manifest) -> dict[str, str]:
    """The report module with some other values in its manifest."""
    path = "my_report/__manifest__.py"
    return {**REPORT, path: repr({**ast.literal_eval(REPORT[path]), "version": "19.0.1.0.0", **manifest})}


def test_a_manifest_does_not_lead_the_check_out_of_the_module(bridge: TestClient, tmp_path: Path):
    """The answer is the same for a file that this machine has and for one that it does not have."""
    (tmp_path / "there.csv").write_text("id,name")
    up = "../" * 20
    for start in (up + str(tmp_path).lstrip("/"), str(tmp_path)):
        said = set()
        for name in ("there.csv", "nowhere.csv"):
            files = with_manifest(
                data=["report/label.xml", f"{start}/{name}"],
                assets={"web.assets_backend": [f"my_report/{start}/{name}"]},
            )
            (module,) = check(bridge, files)["modules"]
            assert module["critical"] == 0 and [f["severity"] for f in module["findings"]] == ["warning"] * 2
            assert all("outside of the module" in f["message"] for f in module["findings"])
            said.add(str(module["findings"]).replace(name, ""))
        assert len(said) == 1


# To look for a file in a deep folder in every possible way takes longer than anybody waits.
ENDLESS = {
    "till/__manifest__.py": repr(
        {
            "name": "Till",
            "version": "18.0.1.0.0",
            "license": "LGPL-3",
            "depends": ["sale"],
            "assets": {"web.assets_backend": [f"till/{'**/' * 30}nothing.js"]},
        }
    ),
    "till/__init__.py": "",
    f"till/{'deep/' * 30}README.md": "About the till. " * 200,
}


def test_a_check_that_takes_too_long_is_stopped_and_its_place_is_free(
    bridge: TestClient, workplace: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(check_process, "STOP_AFTER_S", 1.0)
    for _ in range(http_bridge.FILES_AT_ONCE + 1):  # more than there are places
        answer = bridge.post("/v1/check", json={"version": "19.0", "files": ENDLESS})
        assert (answer.status_code, answer.json()["code"]) == (413, "too_much")
    assert not list(workplace.iterdir())

    # What was finished until then is not lost.
    monkeypatch.setattr(check_process, "STOP_AFTER_S", 20.0)
    both = check(bridge, {**ENDLESS, **REPORT})
    assert [m["name"] for m in both["modules"]] == ["my_report"] and both["not_checked"] == ["till"]


def test_a_check_waits_for_its_turn_and_a_lookup_does_not(bridge: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(http_bridge, "WAIT_FOR_A_TURN_S", 0.01)
    turns = bridge.app.state.turns
    try:
        bridge.app.state.turns = asyncio.Semaphore(0)  # somebody else has all of them
        answer = bridge.post("/v1/check", json={"version": "19.0", "files": REPORT})
        assert (answer.status_code, answer.json()["code"]) == (503, "busy")
        assert bridge.post("/v1/tool/odoo_model", json={"model": "sale.order", "version": "19.0"}).json()["ok"]
    finally:
        bridge.app.state.turns = turns


def test_a_module_may_build_on_another_one_of_the_repository(bridge: TestClient):
    compute = "    heat = fields.Char(compute='_heat')\n\n    @api.depends('oven')\n    def _heat(self):\n        self.heat = 'x'\n"
    files = {**sale_module("bakery", "sale", "partner_id", "oven", "    oven = fields.Char()\n")}
    files |= sale_module("toaster", "bakery", "oven", "heat", compute)
    for version, more in (("18.0", {}), ("19.0", {"from_version": "18.0"})):
        for module in check(bridge, files, version, **more)["modules"]:
            assert module["critical"] == 0, module["findings"]


def sale_module(name: str, depends: str, after: str, field: str, body: str) -> dict[str, str]:
    """A module that adds a field to a sales order and shows it after another one."""
    manifest = {"name": name, "version": "1.0", "license": "LGPL-3", "depends": [depends], "data": ["views/order.xml"]}
    code = (
        f"from odoo import api, fields, models\n\n\nclass Order(models.Model):\n    _inherit = 'sale.order'\n\n{body}"
    )
    return {
        f"addons/{name}/__manifest__.py": repr(manifest),
        f"addons/{name}/__init__.py": "from . import models\n",
        f"addons/{name}/models/__init__.py": "from . import order\n",
        f"addons/{name}/models/order.py": code,
        f"addons/{name}/views/order.xml": f"""<odoo><record id="order_form" model="ir.ui.view">
  <field name="name">order</field><field name="model">sale.order</field>
  <field name="inherit_id" ref="sale.view_order_form"/>
  <field name="arch" type="xml"><field name="{after}" position="after"><field name="{field}"/></field></field>
</record></odoo>""",
    }
