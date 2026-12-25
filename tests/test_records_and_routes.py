"""Access rights, rules, groups, menus and web addresses that several modules write together."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.view_tree import Source


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    source = Source(tmp_path)
    group = '<record id="group_user" model="res.groups"><field name="name">Internal User</field><field name="category_id" ref="cat"/></record>'
    source.module("base", [], {"security/groups.xml": group})
    return source


def record(xml_id: str, model: str, /, **fields: str) -> str:
    """Fields are given as text, or as `ref:...`, `eval:...` and `search:...`."""
    lines = []
    for name, value in fields.items():
        kind, _, rest = value.partition(":")
        lines.append(
            f'<field name="{name}" {kind}="{rest}"/>'
            if kind in ("ref", "eval", "search")
            else f'<field name="{name}">{value}</field>'
        )
    return f'<record id="{xml_id}" model="{model}">{"".join(lines)}</record>'


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


def test_a_group_keeps_its_name_when_other_modules_add_to_it(source: Source):
    add = record("base.group_user", "res.groups", implied_ids="eval:[(4, ref('group_variant'))]")
    source.module("product", ["base"], {"security/p.xml": add})
    swap = record(
        "base.group_user",
        "res.groups",
        implied_ids="eval:[Command.unlink(ref('product.group_variant')), Command.link(ref('group_lot'))]",
    )
    source.module("stock", ["product"], {"security/s.xml": swap})
    db = source.build()
    answer = source.ask("odoo_security", target="base.group_user", version="19.0")
    assert (
        "- `base.group_user`: **Internal User** (category=`base.cat`, implies=['stock.group_lot']) "
        "(`odoo/addons/base/security/groups.xml`) | changed by: product (implied_ids), stock (implied_ids)"
    ) in answer
    [group] = db.query_security("base.group_user", installed=db.expand_installed_modules(["product"]))["groups"]
    assert json.loads(group["implied_ids_json"]) == ["product.group_variant"]
    assert "implies=[]" in source.ask("odoo_security", target="group_user", version="19.0", installed_modules=["base"])


def test_a_rule_says_for_which_actions_it_counts(source: Source):
    rule = record(
        "own_orders",
        "ir.rule",
        name="Own orders",
        model_id="ref:model_order",
        domain_force="[('user_id', '=', user.id)]",
        groups="eval:[(4, ref('base.group_user'))]",
        perm_read="eval:False",
        perm_unlink="eval:0",
        perm_create="0",
    )
    model = "from odoo import models\nclass Order(models.Model):\n    _name = 'order'\n"
    source.module("sale", ["base"], {"models/o.py": model, "security/rules.xml": rule})
    wider = record("sale.own_orders", "ir.rule", domain_force="[(1, '=', 1)]")
    source.module("sale_team", ["sale"], {"security/rules.xml": wider})
    source.build().close()
    for tool, arguments in {
        "odoo_security": {"target": "order"},
        "odoo_model": {"model": "order", "detail": "security"},
    }.items():
        answer = source.ask(tool, version="19.0", **arguments)
        assert "- Rule `sale.own_orders` on `order` (groups=[\"base.group_user\"], for `W`): `[(1, '=', 1)]`" in answer
        assert "changed by: sale_team (domain_force)" in answer
        assert "U = delete" in answer
    alone = source.ask("odoo_security", target="order", version="19.0", installed_modules=["sale"])
    assert "for `W`): `[('user_id', '=', user.id)]`" in alone and "changed by" not in alone


def test_the_model_of_a_rule_however_it_is_written(source: Source):
    model = "from odoo import models\nclass Order(models.Model):\n    _name = 'order'\n"
    rules = [
        record(f"rule_{n}", "ir.rule", name=str(n), model_id=written, domain_force="[]")
        for n, written in enumerate(("ref:model_order", "eval:ref('model_order')", "search:[('model','=','order')]"))
    ]
    # A model that a data file makes can have any external id.
    rules.append(record("fee_model", "ir.model", name="Fee", model="x_fee_rate"))
    rules.append(record("rule_3", "ir.rule", name="3", model_id="ref:fee_model", domain_force="[]"))
    source.module("sale", ["base"], {"models/o.py": model, "security/rules.xml": "".join(rules)})
    db = source.build()
    assert [rule["xml_id"] for rule in db.model_security("order")["rules"]] == [f"sale.rule_{n}" for n in range(3)]
    assert [rule["xml_id"] for rule in db.model_security("x_fee_rate")["rules"]] == ["sale.rule_3"]


def test_access_rights_written_as_records_and_only_the_files_of_the_manifest(source: Source):
    access = record(
        "access_a",
        "ir.model.access",
        name="a",
        model_id="ref:model_order_line",
        group_id="ref:base.group_user",
        perm_read="1",
        perm_write="eval:1",
    )
    off = record("access_b", "ir.model.access", name="b", model_id="ref:model_order_line", perm_read="1", active="0")
    model = "from odoo import models\nclass Line(models.Model):\n    _name = 'order.line'\n"
    source.module("sale", ["base"], {"models/l.py": model, "security/a.xml": access + off})
    stray = source.root / "tree" / "odoo" / "addons" / "sale" / "security" / "ir.model.access.csv"
    stray.write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\nstray,s,model_order_line,,1,1,1,1\n"
    )
    source.build().close()
    answer = source.ask("odoo_model", model="order.line", detail="security", version="19.0")
    assert "- `sale.access_a`: model=`order.line` group=`base.group_user` perms=`RW`\n" in answer
    assert (
        "- `sale.access_b`: model=`order.line` group=`ALL` perms=`R`, **switched off, so it has no effect**" in answer
    )
    assert "stray" not in answer


def test_the_joined_access_file_of_odoo_20(source: Source):
    rows = "id,name,model_id,group_id/id,operation,domain\nown,Own,order.line,base.group_user,ru,\"[('user_id', '=', user.id)]\"\n"
    model = "from odoo import models\nclass Line(models.Model):\n    _name = 'order.line'\n"
    source.module("sale", ["base"], {"models/l.py": model, "security/ir.access.csv": rows})
    source.module("team", ["sale"], {"security/t.xml": record("sale.own", "ir.access", domain="[(1, '=', 1)]")})
    source.build("20.0").close()
    answer = source.ask("odoo_security", target="order.line", version="20.0")
    assert "- `sale.own`: model=`order.line` group=`base.group_user` perms=`RW`" in answer
    assert "(groups=[\"base.group_user\"], for `RW`): `[(1, '=', 1)]`" in answer


def test_a_menu_and_an_action_that_are_changed_later(source: Source):
    menus = '<menuitem id="root" name="Sales"><menuitem id="orders" name="Orders" action="action_orders" groups="base.group_user"/></menuitem>'
    action = record("action_orders", "ir.actions.act_window", name="Orders", res_model="order", view_mode="list,form")
    source.module("sale", ["base"], {"views/m.xml": menus + action})
    changes = record("sale.orders", "ir.ui.menu", group_ids="eval:[(4, ref('group_team'))]") + record(
        "sale.action_orders", "ir.actions.act_window", view_mode="kanban,list"
    )
    source.module("team", ["sale"], {"views/m.xml": changes})
    db = source.build()
    menu = json.loads(db.query_artifacts(kind="menu", query="orders")[0]["fields_json"])
    assert menu == {
        "name": "Orders",
        "action": "ref(sale.action_orders)",
        "parent_id": "ref(sale.root)",
        "group_ids": ["base.group_user", "team.group_team"],
    }
    answer = source.ask("odoo_artifacts", version="19.0", kind="action_window", model="order")
    assert "`sale.action_orders` (model=`order`): name=Orders, res_model=order, view_mode=kanban,list" in answer
    assert "| changed by: team (view_mode)" in answer
