"""Access rights, rules, groups, menus and web addresses that several modules write together."""

from __future__ import annotations

import json
import shutil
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
    assert (
        "- `sale.own`: model=`order.line` group=`base.group_user` perms=`RW`, **only for the records in** `[(1, '=', 1)]` | changed by: team (domain)"
        in answer
    )
    assert "(groups=[\"base.group_user\"], for `RW`): `[(1, '=', 1)]`" in answer


def test_a_record_without_a_group_is_a_limit_in_odoo_20(source: Source):
    rows = (
        "id,name,model_id,group_id/id,operation,domain\n"
        "company,Multi-company,order,,crud,\"[('company_id', 'in', company_ids)]\"\n"
        "all,All orders,order,base.group_user,crud,\n"
    )
    model = "from odoo import models\nclass Order(models.Model):\n    _name = 'order'\n"
    drafts = record(
        "draft", "ir.access", model_id="order", operation="u", group_id="eval:False", domain="[(0, '=', 1)]"
    )
    files = {"models/o.py": model, "security/ir.access.csv": rows, "security/draft.xml": drafts}
    source.module("sale", ["base"], files)
    source.build("20.0").close()
    for tool, arguments in {
        "odoo_security": {"target": "order"},
        "odoo_model": {"model": "order", "detail": "security"},
    }.items():
        answer = source.ask(tool, version="20.0", **arguments)
        assert "- `sale.all`: model=`order` group=`base.group_user` perms=`RWCU`\n" in answer
        assert "`sale.company`: model" not in answer and "group=`ALL`" not in answer
        assert "- Rule `sale.company` on `order` (GLOBAL, limits everyone, for `RWCU`): `[('company_id', " in answer
        assert "- Rule `sale.draft` on `order` (GLOBAL, limits everyone, for `W`): `[(0, '=', 1)]`" in answer
    assert "## Access Rights (`ir.access` with a group, 1)" in source.ask(
        "odoo_security", target="order", version="20.0"
    )


def test_the_module_check_wants_a_group_in_odoo_20(source: Source, tmp_path: Path):
    source.build("20.0").close()
    module = tmp_path / "custom" / "fleet_note"
    model = "from odoo import models\nclass Note(models.Model):\n    _name = 'fleet.note'\n"
    row = "id,name,model_id,group_id/id,operation,domain\nnote,Note,fleet.note,{},crud,\n"
    xml = record("note_more", "ir.access", name="Note", model_id="fleet.note", operation="r", group_id="{}")
    coded = record("note_code", "ir.access", model_id="eval:ref('model_fleet_note')", operation="r", group_id="eval:{}")
    files = {
        "__init__.py": "from . import models",
        "models/__init__.py": "from . import note",
        "models/note.py": model,
    }
    for data, group, warned in (
        ({"security/ir.access.csv": row}, "", True),
        ({"security/ir.access.csv": row}, "base.group_user", False),
        ({"security/more.xml": f"<odoo>{xml}</odoo>"}, "", True),
        ({"security/more.xml": f"<odoo>{coded}</odoo>"}, "False", True),
        ({"security/more.xml": f"<odoo>{coded}</odoo>"}, "ref('base.group_user')", False),
    ):
        shutil.rmtree(module, ignore_errors=True)
        manifest = repr({"name": "Note", "depends": ["base"], "data": list(data)})
        for path, text in {**files, **data, "__manifest__.py": manifest}.items():
            (module / path).parent.mkdir(parents=True, exist_ok=True)
            (module / path).write_text(text.replace("{}", group) if path in data else text)
        answer = source.ask("odoo_check_module", module_path=str(module), version="20.0")
        assert ("New model `fleet.note` has no access rule" in answer) == warned, (data, group)


def test_an_access_right_that_another_module_changes(source: Source):
    columns = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
    model = "from odoo import models\nclass Job(models.Model):\n    _name = 'job'\n"
    own = f"{columns}access_job_user,job,model_job,base.group_user,1,1,1,1\n"
    source.module("hr", ["base"], {"models/j.py": model, "security/ir.model.access.csv": own})
    less = f"{columns}hr.access_job_user,job,hr.model_job,base.group_user,1,0,0,0\n"
    source.module("hr_recruitment", ["hr"], {"security/ir.model.access.csv": less})
    source.build().close()
    line = "- `hr.access_job_user`: model=`job` group=`base.group_user` perms="
    answer = source.ask("odoo_security", target="job", version="19.0")
    assert f"{line}`R` | changed by: hr_recruitment (perm_create, perm_unlink, perm_write)\n" in answer
    alone = source.ask("odoo_security", target="job", version="19.0", installed_modules=["hr"])
    assert f"{line}`RWCU`\n" in alone


def test_a_group_that_names_the_groups_that_imply_it(source: Source):
    groups = record("group_system", "res.groups", name="Administrator") + record(
        "group_no_one",
        "res.groups",
        name="Technical",
        implied_by_ids="eval:[Command.link(ref('base.group_user')), Command.link(ref('group_system'))]",
    )
    source.module("base_more", ["base"], {"security/g.xml": groups})
    more = record("base_more.group_no_one", "res.groups", implied_by_ids="eval:[(3, ref('base_more.group_system'))]")
    source.module("web", ["base_more"], {"security/g.xml": more})
    source.build().close()
    user = source.ask("odoo_security", target="base.group_user", version="19.0", installed_modules=["base_more"])
    assert "implies=['base_more.group_no_one'])" in user and "| changed by: base_more (implied_ids)" in user
    assert "implies=[])" in source.ask(
        "odoo_security", target="base.group_user", version="19.0", installed_modules=["base"]
    )
    system = source.ask("odoo_security", target="base_more.group_system", version="19.0")
    assert "**Administrator** (category=``, implies=[])" in system and "| changed by: web (implied_ids)" in system


def test_rules_in_a_csv_file(source: Source):
    rows = (
        '"id","model_id/id","name","active","perm_create","perm_unlink","perm_read","perm_write","domain_force","groups/id"\n'
        '"own_tours","model_tour","own tours","True","True","True","False","True",'
        "\"[('user_id','=', user.id)]\",\"base.group_user,group_guide\"\n"
    )
    model = "from odoo import models\nclass Tour(models.Model):\n    _name = 'tour'\n"
    files = {"models/t.py": model, "security/ir.rule-tours.csv": rows, "data/tour.csv": "id,name\na,b\n"}
    source.module("web_tour", ["base"], files)
    source.build().close()
    answer = source.ask("odoo_security", target="tour", version="19.0")
    assert (
        '- Rule `web_tour.own_tours` on `tour` (groups=["base.group_user","web_tour.group_guide"], for `WCU`): '
        "`[('user_id','=', user.id)]`" in answer
    )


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


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

PORTAL = """from odoo import http
class CustomerPortal(http.Controller):
    @http.route(['/my', '/my/home'], type='http', auth='user', website=True)
    def home(self): ...
"""
SHOP = """from odoo import http
from odoo.addons.payment.controllers import portal as payment_portal
from odoo.addons.shop import const
from odoo.http import route

class Shop(payment_portal.PaymentPortal):
    _done_url = '/shop/done'

    @route(['/shop', f'{const.PREFIX}/page/<int:page>'], type='http', auth='public', methods=['GET'], csrf=False)
    def shop(self, page=0): ...

    @route()
    def home(self): ...

    @route(_done_url, auth='none')
    def done(self): ...
"""


def test_handlers_of_a_controller_that_changes_another_one(source: Source):
    source.module("portal", ["base"], {"controllers/portal.py": PORTAL})
    # The class in between is imported and has no route of its own.
    payment = "from odoo.addons.portal.controllers.portal import CustomerPortal\nclass PaymentPortal(CustomerPortal):\n    pass\n"
    source.module("payment", ["portal"], {"controllers/portal.py": payment})
    source.module("shop", ["payment"], {"const.py": "PREFIX = '/shop'\n", "controllers/main.py": SHOP})
    source.build().close()

    answer = source.ask("odoo_artifacts", version="19.0", kind="route", query="/shop")
    first = next(line for line in answer.splitlines() if line.startswith("- "))
    assert first.startswith(
        "- `/shop` -> `Shop.shop(self, page=0)` (type=`http`, auth=`public`, csrf=False, methods=['GET'])"
    )
    assert (
        "`/shop/page/<int:page>`" in answer and "`/shop/done` -> `Shop.done(self)` (type=`http`, auth=`none`" in answer
    )
    home = source.ask("odoo_artifacts", version="19.0", kind="route", query="/my/home")
    assert "`CustomerPortal.home(self)` (type=`http`, auth=`user`" in home
    assert (
        "`Shop.home(self)` (type=`http`, auth=`user`, csrf=True, changes the handler of `portal.CustomerPortal`)"
        in home
    )


def test_a_handler_that_changes_one_of_a_class_beside_it(source: Source):
    """Odoo joins all classes that extend the same controller, whichever file they import it from."""
    source.module("portal", ["base"], {"controllers/portal.py": PORTAL})
    orders = "from odoo.addons.portal.controllers.portal import CustomerPortal\nfrom odoo.http import route\nclass Orders(CustomerPortal):\n    @route('/my/orders', auth='public')\n    def orders(self): ...\n"
    source.module("sale", ["portal"], {"controllers/portal.py": orders})
    more = "from odoo.addons.sale.controllers.portal import CustomerPortal\nfrom odoo.http import route\nclass More(CustomerPortal):\n    @route()\n    def orders(self): ...\n"
    source.module("subscription", ["sale"], {"controllers/portal.py": more})
    source.build().close()
    answer = source.ask("odoo_artifacts", version="19.0", kind="route", query="/my/orders")
    assert (
        "- `/my/orders` -> `More.orders(self)` (type=`http`, auth=`public`, csrf=True, changes the handler of `sale.Orders`)"
        in answer
    )


def test_a_handler_of_a_class_that_is_not_in_the_index(source: Source):
    code = "from odoo.addons.helpdesk.controllers.portal import Tickets\nfrom odoo.http import route\nclass Mine(Tickets):\n    @route(auth='public')\n    def ticket(self): ...\n"
    source.module("mine", ["base"], {"controller/main.py": code})
    source.build().close()
    answer = source.ask("odoo_artifacts", version="19.0", kind="route", query="ticket")
    assert (
        "- `address inherited` -> `Mine.ticket(self)` (type inherited, auth=`public`, csrf=True, changes the handler of `helpdesk.Tickets`)"
        in answer
    )


def test_handlers_behind_a_wrapper_around_route(source: Source):
    """Odoo 20.0 writes `@mail_route` for its messages, and the IoT box has `@route.iot_route`."""
    tools = """from odoo.http import route
def mail_route(*route_args, **route_kwargs):
    def decorator(func):
        return route(*route_args, **route_kwargs)(func)
    return decorator
"""
    box = """from odoo import http
def iot_route(route=None, linux_only=False, **kwargs):
    if 'auth' not in kwargs:
        kwargs['auth'] = 'none'
    http_decorator = http.route(route, **kwargs)
    def decorator(endpoint):
        return http_decorator(endpoint)
    return decorator
"""
    thread = """from odoo import http
from odoo.addons.mail.tools.discuss import mail_route
from odoo.addons.mail.tools import box
class ThreadController(http.Controller):
    @mail_route('/mail/message/post', methods=['POST'], type='jsonrpc', auth='public')
    def mail_message_post(self, thread_id): ...
    @box.iot_route('/hw/hello', type='http')
    def hello(self): ...
    @box.iot_route('/hw/open', auth='public')
    def open(self): ...
"""
    files = {"tools/__init__.py": "", "tools/discuss.py": tools, "tools/box.py": box, "controllers/thread.py": thread}
    source.module("mail", ["base"], files)
    shop = """from odoo.addons.mail.controllers.thread import ThreadController
from odoo.addons.mail.tools.discuss import mail_route
class ShopThread(ThreadController):
    @mail_route()
    def mail_message_post(self, thread_id): ...
"""
    source.module("shop", ["mail"], {"controllers/thread.py": shop})
    source.build("20.0").close()
    answer = source.ask("odoo_artifacts", version="20.0", kind="route", query="/mail/message/post")
    about = "(type=`jsonrpc`, auth=`public`, csrf=True, methods=['POST']"
    assert f"- `/mail/message/post` -> `ThreadController.mail_message_post(self, thread_id)` {about})" in answer
    assert f"`ShopThread.mail_message_post(self, thread_id)` {about}, changes the handler of `mail.Thread" in answer
    boxes = source.ask("odoo_artifacts", version="20.0", kind="route", query="/hw")
    assert "`ThreadController.hello(self)` (type=`http`, auth=`none`" in boxes
    assert "`ThreadController.open(self)` (type=`http`, auth=`public`" in boxes


def test_addresses_that_code_puts_together(source: Source):
    code = """from odoo import http
from odoo.http import route
SHOP_PATH = '/shop'
OLD = ['/old/a', '/old/b']
def _parents(depth):
    if depth < 1:
        return ''
    return f'/<category>{_parents(depth - 1)}'
def _category_routes(suffix=''):
    return [f'{SHOP_PATH}/category{_parents(depth)}/<category>{suffix}' for depth in range(5)]
class Main(http.Controller):
    @route([path for base in ('event', 'events') for path in [f'/{base}', f'/{base}/page/<int:page>']], auth='public')
    def events(self): ...
    @route([SHOP_PATH, *_category_routes(), *_category_routes('/page/<int:page>')], auth='public')
    def shop(self): ...
    @route(['/new'] + OLD)
    def old(self): ...
    @route(some_function())
    def unknown(self): ...
"""
    source.module("website", ["base"], {"controllers/main.py": code})
    db = source.build()
    found = {row["route_pattern"]: row["method_name"] for row in db.query_routes(limit=100)}
    assert found == {
        **dict.fromkeys(("/event", "/event/page/<int:page>", "/events", "/events/page/<int:page>"), "events"),
        "/shop": "shop",
        "/shop/category{_parents(depth)}/<category>": "shop",
        "/shop/category{_parents(depth)}/<category>/page/<int:page>": "shop",
        **dict.fromkeys(("/new", "/old/a", "/old/b"), "old"),
        "{some_function()}": "unknown",
    }
    category = source.ask("odoo_artifacts", version="19.0", kind="route", query="/shop/category")
    assert "there are more addresses like this one" in category
    assert "more addresses" not in source.ask("odoo_artifacts", version="19.0", kind="route", query="/events")
    assert {row["method_name"] for row in db.query_routes("/shop/category/5/page/2")} == {"shop"}
    assert db.query_routes("/other") == []


def test_a_class_beside_can_have_changed_the_same_handler_before(source: Source):
    session = "from odoo import http\nclass Session(http.Controller):\n    @http.route('/logout', auth='none')\n    def logout(self): ...\n"
    source.module("web", ["base"], {"controllers/session.py": session})
    change = "from odoo import http\nfrom odoo.addons.web.controllers.session import Session\nclass {}(Session):\n    @http.route({})\n    def logout(self): ...\n"
    source.module("http_routing", ["web"], {"controllers/main.py": change.format("SessionWebsite", "website=True")})
    source.module(
        "website", ["http_routing"], {"controllers/main.py": change.format("WebsiteSession", "auth='public'")}
    )
    db = source.build()
    [last] = [row for row in db.query_routes("/logout") if row["source_module"] == "website"]
    assert (last["auth"], last["website"], last["overrides"]) == ("public", 1, "http_routing.SessionWebsite")


def test_routes_say_when_there_are_more(source: Source):
    many = "".join(f"    @http.route('/api/{n:02}')\n    def a{n}(self): ...\n" for n in range(30))
    source.module("api", ["base"], {"controllers/a.py": f"from odoo import http\nclass Api(http.Controller):\n{many}"})
    source.build().close()
    answer = source.ask("odoo_artifacts", version="19.0", kind="route", query="/api")
    assert "## HTTP Routes (the first 20)" in answer and "there are more" in answer and answer.count("- `/api/") == 20
    assert "## HTTP Routes (30)" in source.ask("odoo_artifacts", version="19.0", kind="route", query="/api", limit=30)
