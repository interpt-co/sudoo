"""Access rights, rules, groups, menus and web addresses that several modules write together."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.view_tree import Source

COLUMNS = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
MINE = "[('user_id', '=', user.id)]"
ALL = "[(1, '=', 1)]"


def record(xml_id: str, model: str, /, **fields: str) -> str:
    """Fields are given as text, or as `ref:...`, `eval:...` and `search:...`."""
    lines = []
    for name, value in fields.items():
        kind, _, rest = value.partition(":")
        written = f' {kind}="{rest}"/>' if kind in ("ref", "eval", "search") else f">{value}</field>"
        lines.append(f'<field name="{name}"{written}')
    return f'<record id="{xml_id}" model="{model}">{"".join(lines)}</record>'


def models(*names: str) -> dict[str, str]:
    classes = "".join(f"class M{n}(models.Model):\n    _name = '{name}'\n" for n, name in enumerate(names))
    return {"models/m.py": f"from odoo import models\n{classes}"}


@pytest.fixture
def source(tmp_path: Path) -> Source:
    source = Source(tmp_path)
    group = record("group_user", "res.groups", name="Internal User", category_id="ref:cat")
    source.module("base", [], {"security/groups.xml": group})
    return source


def test_a_group_keeps_its_name_when_other_modules_add_to_it(source):
    implied = "eval:[(4, ref('group_variant'))]"
    source.module("product", ["base"], {"security/p.xml": record("base.group_user", "res.groups", implied_ids=implied)})
    implied = "eval:[Command.unlink(ref('product.group_variant')), Command.link(ref('group_lot'))]"
    swap = record("base.group_user", "res.groups", implied_ids=implied)
    by = "eval:[Command.link(ref('base.group_user'))]"
    technical = record("group_technical", "res.groups", name="Technical", implied_by_ids=by)
    source.module("stock", ["product"], {"security/s.xml": swap + technical})
    source.build().close()
    line = "- `base.group_user`: **Internal User** (category=`base.cat`, implies="
    for installed, implies in (
        (None, "['stock.group_lot', 'stock.group_technical']"),
        (["product"], "['product.group_variant']"),
        (["base"], "[]"),
    ):
        answer = source.ask("odoo_security", target="base.group_user", installed_modules=installed)
        assert f"{line}{implies})" in answer, answer
    assert "changed by: product (implied_ids)" in source.ask("odoo_security", target="base.group_user")


def test_a_rule_says_for_whom_and_for_which_actions_it_counts(source):
    group = "eval:[(4, ref('base.group_user'))]"
    only_write = {"perm_read": "eval:False", "perm_unlink": "eval:0", "perm_create": "0"}
    rule = record("own", "ir.rule", model_id="ref:model_order", domain_force=MINE, groups=group, **only_write)
    # The model of a rule can be written in other ways, and a model that a data file makes has any external id.
    written = {"order": ("eval:ref('model_order')", "search:[('model','=','order')]"), "x_fee": ("ref:fee",)}
    rules = [
        record(f"rule_{name}_{n}", "ir.rule", model_id=way, domain_force="[]")
        for name, ways in written.items()
        for n, way in enumerate(ways)
    ]
    fee = record("fee", "ir.model", name="Fee", model="x_fee")
    csv = f'"id","model_id/id","perm_read","domain_force","groups/id"\n"tours","model_order","False","{MINE}","base.group_user"\n'
    files = {**models("order"), "security/r.xml": "".join([rule, fee, *rules]), "security/ir.rule-tours.csv": csv}
    source.module("sale", ["base"], files)
    source.module("team", ["sale"], {"security/r.xml": record("sale.own", "ir.rule", domain_force=ALL)})
    db = source.build()
    names = {name: {rule["xml_id"] for rule in db.model_security(name)["rules"]} for name in written}
    assert names["x_fee"] == {"sale.rule_x_fee_0"}
    assert names["order"] == {"sale.own", "sale.rule_order_0", "sale.rule_order_1", "sale.tours"}
    answer = source.ask("odoo_security", target="order")
    assert f'- Rule `sale.own` on `order` (groups=["base.group_user"], for `W`): `{ALL}`' in answer
    assert "changed by: team (domain_force)" in answer
    assert '- Rule `sale.tours` on `order` (groups=["base.group_user"], for `WCU`)' in answer
    alone = source.ask("odoo_security", target="order", installed_modules=["sale"])
    assert f"for `W`): `{MINE}`" in alone and "changed by" not in alone


def test_an_access_right_is_what_the_last_module_makes_of_it(source):
    off = record("off", "ir.model.access", model_id="ref:model_job_line", perm_read="1", active="0")
    own = f"{COLUMNS}user,job,model_job_line,base.group_user,1,1,1,1\n"
    source.module("hr", ["base"], {**models("job.line"), "security/ir.model.access.csv": own, "security/a.xml": off})
    less = f"{COLUMNS}hr.user,job,hr.model_job_line,base.group_user,1,0,0,0\n"
    source.module("recruitment", ["hr"], {"security/ir.model.access.csv": less})
    # A file that the manifest does not list is not loaded.
    stray = source.root / "tree" / "odoo" / "addons" / "hr" / "security" / "stray.xml"
    stray.write_text(f"<odoo>{record('stray', 'ir.model.access', model_id='ref:model_job_line', perm_read='1')}</odoo>")
    source.build().close()
    answer = source.ask("odoo_security", target="job.line")
    line = "- `hr.user`: model=`job.line` group=`base.group_user` perms="
    assert f"{line}`R` | changed by: recruitment (perm_create, perm_unlink, perm_write)\n" in answer
    assert "`hr.off`: model=`job.line` group=`ALL` perms=`R`, **switched off, so it has no effect**" in answer
    assert "stray" not in answer
    assert f"{line}`RWCU`\n" in source.ask("odoo_security", target="job.line", installed_modules=["hr"])


def test_the_joined_access_records_of_odoo_20(source):
    """With a group a record gives rights, without one it is a limit for everyone."""
    rows = (
        "id,name,model_id,group_id/id,operation,domain\n"
        f'own,Own,order,base.group_user,ru,"{MINE}"\n'
        "all,All,order,base.group_user,crud,\n"
        "company,Company,order,,crud,\"[('company_id', 'in', company_ids)]\"\n"
    )
    source.module("sale", ["base"], {**models("order"), "security/ir.access.csv": rows})
    source.module("team", ["sale"], {"security/t.xml": record("sale.own", "ir.access", domain=ALL)})
    source.build("20.0").close()
    answer = source.ask("odoo_security", target="order", version="20.0")
    limited = f"`base.group_user` perms=`RW`, **only for the records in** `{ALL}` | changed by: team (domain)"
    assert f"- `sale.own`: model=`order` group={limited}" in answer
    assert "- `sale.all`: model=`order` group=`base.group_user` perms=`RWCU`\n" in answer
    assert "- Rule `sale.company` on `order` (GLOBAL, limits everyone, for `RWCU`)" in answer
    assert "`sale.company`: model" not in answer and "group=`ALL`" not in answer


def test_a_menu_and_an_action_that_are_changed_later(source):
    menu = '<menuitem id="root" name="Sales"><menuitem id="orders" name="Orders" action="act" groups="base.group_user"/></menuitem>'
    action = record("act", "ir.actions.act_window", name="Orders", res_model="order", view_mode="list,form")
    source.module("sale", ["base"], {"views/m.xml": menu + action})
    changes = record("sale.orders", "ir.ui.menu", group_ids="eval:[(4, ref('group_team'))]")
    changes += record("sale.act", "ir.actions.act_window", view_mode="kanban,list")
    source.module("team", ["sale"], {"views/m.xml": changes})
    source.build().close()
    answer = source.ask("odoo_artifacts", kind="menu", query="orders")
    for part in ("sale.root", "sale.act", "base.group_user", "team.group_team"):
        assert part in answer, answer
    answer = source.ask("odoo_artifacts", kind="action_window", model="order")
    assert "view_mode=kanban,list" in answer and "| changed by: team (view_mode)" in answer


PORTAL = """from odoo import http
class CustomerPortal(http.Controller):
    @http.route(['/my', '/my/home'], type='http', auth='user', website=True)
    def home(self): ...
"""
# The class in between is imported and has no route of its own.
PAYMENT = "from odoo.addons.portal.controllers.main import CustomerPortal\nclass PaymentPortal(CustomerPortal): pass\n"
SHOP = """from odoo.addons.payment.controllers import main as payment
from odoo.addons.shop import const
from odoo.addons.shop.tools import shop_route
from odoo.http import route
class Shop(payment.PaymentPortal):
    _done_url = '/shop/done'
    @route(['/shop', f'{const.PREFIX}/page/<int:page>'], type='http', auth='public', methods=['GET'], csrf=False)
    def shop(self, page=0): ...
    @route()
    def home(self): ...
    @route(_done_url, auth='none')
    def done(self): ...
    @shop_route('/shop/open')
    def open(self): ...
    @route([path for base in ('event', 'events') for path in [f'/{base}', f'/{base}/new']], auth='public')
    def events(self): ...
    @route(some_function())
    def unknown(self): ...
"""
WRAPPER = """from odoo import http
def shop_route(route=None, **kwargs):
    if 'auth' not in kwargs:
        kwargs['auth'] = 'none'
    def decorator(endpoint):
        return http.route(route, **kwargs)(endpoint)
    return decorator
"""
# Odoo joins all classes that extend the same controller, whichever file they import it from.
BESIDE = """from odoo.addons.portal.controllers.main import CustomerPortal
from odoo.addons.helpdesk.controllers.main import Tickets
from odoo import http
class Beside(CustomerPortal):
    @http.route(auth='public')
    def home(self): ...
class Mine(Tickets):
    @http.route(auth='public')
    def ticket(self): ...
"""


def test_an_address_leads_to_every_handler_with_the_access_that_counts(source):
    source.module("portal", ["base"], {"controllers/main.py": PORTAL})
    source.module("payment", ["portal"], {"controllers/main.py": PAYMENT})
    files = {"const.py": "PREFIX = '/shop'\n", "tools.py": WRAPPER, "controllers/main.py": SHOP}
    source.module("shop", ["payment"], files)
    source.module("z_beside", ["shop"], {"controllers/main.py": BESIDE})
    db = source.build()
    found = {(r["route_pattern"], r["method_name"]) for r in db.query_routes(limit=100) if r["source_module"] == "shop"}
    assert found == {
        *(("/shop", "shop"), ("/shop/page/<int:page>", "shop"), ("/shop/done", "done"), ("/shop/open", "open")),
        *((path, "events") for path in ("/event", "/event/new", "/events", "/events/new")),
        *(("/my", "home"), ("/my/home", "home"), ("{some_function()}", "unknown")),
    }
    shop = source.ask("odoo_artifacts", kind="route", query="/shop")
    assert "- `/shop` -> `Shop.shop(self, page=0)` (type=`http`, auth=`public`, csrf=False, methods=['GET'])" in shop
    assert "`Shop.open(self)` (type=`http`, auth=`none`" in shop
    home = source.ask("odoo_artifacts", kind="route", query="/my/home")
    assert "`CustomerPortal.home(self)` (type=`http`, auth=`user`" in home
    assert (
        "`Shop.home(self)` (type=`http`, auth=`user`, csrf=True, changes the handler of `portal.CustomerPortal`)"
        in home
    )
    assert "`Beside.home(self)` (type=`http`, auth=`public`, csrf=True, changes the handler of `shop.Shop`)" in home
    # The original is not in the index, so nothing is made up.
    ticket = source.ask("odoo_artifacts", kind="route", query="ticket")
    assert "`address inherited` -> `Mine.ticket(self)` (type inherited, auth=`public`" in ticket
