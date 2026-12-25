"""What the HTTP bridge answers to a caller whose files and Odoo are on another machine."""

from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sudoo.intelligence.v4_indexer import build_v4_snapshot
from sudoo.knowledge.playbooks import GOTCHA_RULES
from sudoo.mcp import http_bridge, sent_modules, upgrade_texts
from sudoo.mcp.http_bridge import create_http_bridge_app
from tests.test_v4_mcp import _make_mini_odoo_tree

PURCHASE = {
    "__manifest__.py": '{"name": "Purchase", "depends": ["base"], "data": ["views/purchase_views.xml"]}',
    "models/purchase_order.py": """from odoo import fields, models

class PurchaseOrder(models.Model):
    _name = "purchase.order"
    _description = "Purchase Order"

    partner_id = fields.Many2one("res.partner")
    date_order = fields.Datetime()
    amount_total = fields.Monetary()
    origin = fields.Char()
""",
    "views/purchase_views.xml": """<odoo>
  <record id="purchase_order_form" model="ir.ui.view">
    <field name="name">purchase.order.form</field>
    <field name="model">purchase.order</field>
    <field name="arch" type="xml">
      <form><sheet><group><field name="partner_id"/><field name="date_order"/></group></sheet></form>
    </field>
  </record>
</odoo>""",
}

# Odoo prefers the form of this module, where it is installed.
TRADE = {
    "__manifest__.py": '{"name": "Trade", "depends": ["purchase"], "data": ["views/trade_views.xml"]}',
    "views/trade_views.xml": PURCHASE["views/purchase_views.xml"]
    .replace('id="purchase_order_form"', 'id="trade_form"')
    .replace('<field name="arch"', '<field name="priority">1</field>\n    <field name="arch"'),
}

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
        for module, files in (("purchase", PURCHASE), ("trade", TRADE)):
            for path, text in files.items():
                target = source / "odoo" / "addons" / module / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
        if version == "18.0":
            for path in (source / "odoo" / "addons" / "sale").rglob("*.*"):
                if path.suffix in (".py", ".xml"):
                    path.write_text(path.read_text().replace("tax_ids", "tax_id"), encoding="utf-8")
        build_v4_snapshot(source, version, cache / f"{version}.sqlite", community_only=True)
    return TestClient(create_http_bridge_app(cache_dir=cache))


def upgrade(bridge: TestClient, files: dict[str, str] | None = None, lang: str = "en") -> dict:
    body = {"task_kind": "upgrade", "from_version": "18.0", "to_version": "19.0", "module": "my_report", "lang": lang}
    answer = bridge.post("/v1/analyze", json=body if files is None else {**body, "files": files})
    assert answer.status_code == 200, answer.text
    return answer.json()


def develop(bridge: TestClient, prompt: str) -> dict:
    body = {"task_kind": "feature", "from_version": "19.0", "to_version": "19.0", "prompt": prompt}
    return bridge.post("/v1/analyze", json=body).json()


# the lookups


def test_a_refused_call_says_what_is_missing_and_what_the_tool_takes(bridge: TestClient):
    answer = bridge.post("/v1/tool/odoo_view", json={"arguments": {"model": "sale.order", "version": "19.0"}})
    assert answer.status_code == 422
    said = answer.json()
    assert said["missing"] == ["target"]
    assert "odoo_view needs target." in said["error"]
    assert "target (required), version (required), view_type" in said["error"]

    said = bridge.post("/v1/tool/odoo_search", json={"query": "sale", "version": "19.0", "limit": "many"}).json()
    assert said["missing"] == [] and "limit: " in said["error"]


# the module check


def test_the_check_reads_the_files_it_is_sent(bridge: TestClient):
    answer = bridge.post("/v1/check", json={"version": "19.0", "files": SHOP}).json()
    (shop,) = answer["modules"]
    assert (shop["name"], shop["folder"]) == ("shop", "addons/shop")
    wrong = {f["where"].partition(":")[0] for f in shop["findings"] if f["severity"] == "critical"}
    assert "addons/shop/views/order.xml" in wrong and shop["critical"] >= 1

    fine = bridge.post("/v1/check", json={"version": "18.0", "files": SHOP}).json()["modules"][0]
    assert fine["critical"] == 0, fine["findings"]
    assert not list(Path(tempfile.gettempdir()).glob("sudoo-modules-*"))


def test_one_module_of_a_repository_can_be_asked_for(bridge: TestClient):
    files = {**SHOP, **REPORT, "README.md": "Not part of a module"}
    both = bridge.post("/v1/check", json={"version": "19.0", "files": files}).json()
    assert [m["name"] for m in both["modules"]] == ["my_report", "shop"]
    one = bridge.post("/v1/check", json={"version": "19.0", "files": files, "modules": ["my_report"]}).json()
    assert [m["name"] for m in one["modules"]] == ["my_report"]
    none = bridge.post("/v1/check", json={"version": "19.0", "files": files, "modules": ["till"]})
    assert none.status_code == 422 and "Modules here: my_report, shop" in none.json()["error"]


def test_the_check_for_a_newer_version_says_what_the_step_breaks(bridge: TestClient):
    # `tax_id` in a method is something that no comparison of screens and fields sees.
    body = {"version": "19.0", "from_version": "18.0", "files": {**SHOP, **REPORT}}
    report, shop = bridge.post("/v1/check", json=body).json()["modules"]
    assert (report["name"], report["findings"]) == ("my_report", [])
    assert shop["critical"] >= 2
    where = {f["where"] for f in shop["findings"]}
    assert {"addons/shop/models/line.py:8", "addons/shop/models/line.py:11"} <= where
    assert any(place.startswith("addons/shop/views/order.xml:") for place in where)
    alone = bridge.post("/v1/check", json={**body, "modules": ["my_report"]}).json()["modules"]
    assert [m["name"] for m in alone] == ["my_report"]


def test_the_check_takes_no_folder_of_this_machine(bridge: TestClient, tmp_path: Path):
    assert "odoo_check_module" not in [t["name"] for t in bridge.get("/v1/tools").json()["tools"]]
    by_folder = {"module_path": str(tmp_path), "version": "19.0"}
    assert bridge.post("/v1/tool/odoo_check_module", json=by_folder).status_code == 404
    for path in ("../shop/__manifest__.py", "/etc/shop/__manifest__.py", "shop/../../x/a.py", "shop\\..\\a.py"):
        refused = bridge.post("/v1/check", json={"version": "19.0", "files": {**REPORT, path: "{}"}})
        assert refused.status_code == 422 and "not a path inside a repository" in refused.json()["error"], path


def test_a_module_the_check_cannot_read_does_not_hide_the_others(bridge: TestClient, monkeypatch: pytest.MonkeyPatch):
    real = sent_modules.check_custom_module

    def check(module: Path, *args, **kwargs):
        if module.name == "shop":
            raise RecursionError
        return real(module, *args, **kwargs)

    monkeypatch.setattr(sent_modules, "check_custom_module", check)
    report, shop = bridge.post("/v1/check", json={"version": "19.0", "files": {**SHOP, **REPORT}}).json()["modules"]
    assert report["warnings"] == 0
    assert shop["warnings"] == 1 and "could not be checked" in shop["findings"][0]["message"]


def test_too_much_at_once_is_refused(bridge: TestClient, monkeypatch: pytest.MonkeyPatch):
    def check() -> tuple[int, str]:
        answer = bridge.post("/v1/check", json={"version": "19.0", "files": REPORT})
        return answer.status_code, answer.json().get("code", "")

    monkeypatch.setattr(sent_modules, "MAX_FILES", 2)
    assert check() == (422, "refused_files")
    monkeypatch.undo()
    monkeypatch.setattr(sent_modules, "MAX_CHARS", 20)
    assert check() == (422, "refused_files")
    monkeypatch.undo()
    monkeypatch.setattr(http_bridge, "MAX_BODY", 100)
    assert check() == (413, "refused_files")
    monkeypatch.undo()
    monkeypatch.setattr(http_bridge, "WAIT_FOR_A_TURN_S", 0.01)
    turns, bridge.app.state.turns = bridge.app.state.turns, asyncio.Semaphore(0)
    try:
        assert check() == (503, "busy")
        assert bridge.get("/v1/tools").status_code == 200
    finally:
        bridge.app.state.turns = turns
    assert check() == (200, "")


def test_a_version_without_data_is_named(bridge: TestClient):
    answer = bridge.post("/v1/check", json={"version": "17.0", "files": REPORT})
    assert answer.status_code == 404 and "Versions: 18.0, 19.0" in answer.json()["error"]


# the upgrade plan


def test_a_plan_names_nothing_that_is_not_in_the_module(bridge: TestClient):
    answer = upgrade(bridge, REPORT)
    assert answer["migration_plan"]["items"] == []
    assert answer["migration_plan"]["module"] == "my_report"
    assert "Nothing in it is known to break" in answer["summary"]
    assert "tokens_saved_estimate" not in answer


def test_a_plan_gives_the_real_file_and_line_once(bridge: TestClient):
    plan = upgrade(bridge, SHOP)["migration_plan"]
    where = [place for item in plan["items"] for place in item["locations"]]
    lines = {path: text.splitlines() for path, text in SHOP.items()}
    assert sorted(where) == sorted(set(where)), "one line is told twice"
    told = {}
    for place in where:
        path, _, number = place.rpartition(":")
        told[place] = lines[path][int(number) - 1]
    assert any("self.tax_id" in line for line in told.values())
    assert any("_sql_constraints" in line for line in told.values())
    assert any(place.startswith("addons/shop/views/order.xml:") for place in told)
    assert not any("was the name before" in line for line in told.values())
    # The file names the model that lost the field, so there is no doubt about it.
    tax = next(i for i in plan["items"] if i["title"] == "sale.order.line: tax_id -> tax_ids")
    assert tax["severity"] == "critical"
    assert plan["counts"]["critical"] == sum(1 for i in plan["items"] if i["severity"] == "critical")


def test_a_name_that_another_model_still_has_is_only_a_warning(bridge: TestClient):
    order = 'class Order(models.Model):\n    _inherit = "purchase.order"\n\n    def tax(self):\n        return self.tax_id\n'
    files = {
        **REPORT,
        "my_report/__init__.py": "from . import models\n",
        "my_report/models/__init__.py": "from . import order\n",
        "my_report/models/order.py": f"from odoo import models\n\n\n{order}",
    }
    (item,) = upgrade(bridge, files)["migration_plan"]["items"]
    assert item["severity"] == "warning" and item["locations"] == ["my_report/models/order.py:8"]
    assert "Check that this field is meant" in item["detail"]


def test_a_plan_without_files_says_that_no_code_was_read(bridge: TestClient):
    answer = upgrade(bridge)
    assert "No module code was read" in answer["summary"] and "my_report" not in str(answer["migration_plan"])
    items = answer["migration_plan"]["items"]
    texts = "\n".join(f"{i['title']} {i['detail']}" for i in items)
    for change in ("_sql_constraints", "move_ids_without_package", "category_id", "group_ids", "kanban-box"):
        assert change in texts, change
    assert len([i for i in items if "tax_id" in i["title"]]) == 1
    assert upgrade(bridge, {}, "pt")["summary"].startswith("Estas são as mudanças conhecidas")


def test_every_breaking_change_can_be_found_in_code():
    unfindable = [r.id for r in GOTCHA_RULES if "migrations" in r.topics and r.min_version > "16.0" and not r.code]
    assert unfindable == []


def test_every_sentence_of_a_plan_exists_in_all_languages():
    for key, sentences in upgrade_texts._TEXTS.items():
        assert set(sentences) == {"en", "pt", "es", "fr", "de", "pl", "it"}, key
        gaps = {lang: set(re.findall(r"{(\w+)}", sentence)) for lang, sentence in sentences.items()}
        assert all(names == gaps["en"] for names in gaps.values()), (key, gaps)


# the facts for a new feature


def test_a_new_field_goes_on_the_screen_of_its_own_model(bridge: TestClient):
    for prompt in (
        "Add a delivery deadline to purchase orders",
        "Novo campo nas ordens de compra",
        "In purchase.order",
    ):
        facts = develop(bridge, prompt)["model_context"]
        assert (facts["model"], facts["parent_view_ref"], facts["base_depends"]) == (
            "purchase.order",
            "purchase.purchase_order_form",
            "purchase",
        ), prompt
        assert facts["fields"]["partner_id"] == "Many2one res.partner"
        assert facts["fields"]["date_order"] == "Datetime"


def test_a_draft_builds_on_a_field_that_stands_on_the_screen(bridge: TestClient):
    answer = develop(bridge, 'Add a field "Lote" after origin on purchase.order')
    view = next(d["patch"] for d in answer["diffs"] if d["path"].endswith("_views.xml"))
    assert 'ref="purchase.purchase_order_form"' in view
    # origin is a field of the model, but this form does not show it.
    assert "@name='origin'" not in view and "@name='date_order'" in view


def test_a_request_without_a_model_gets_no_facts_about_another_one(bridge: TestClient):
    answer = develop(bridge, "Make it nicer")
    assert answer["diffs"] == [] and answer["model_context"]["model"] == ""
    assert "It is not clear which part of Odoo" in answer["summary"]
    unknown = develop(bridge, "Add a field to helpdesk.ticket")
    assert unknown["model_context"]["model"] == "helpdesk.ticket"
    assert unknown["model_context"]["parent_view_ref"] == "" and unknown["diffs"] == []
