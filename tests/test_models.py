"""A model as Odoo puts it together: fields and methods of every class, mixin and delegated model, in the right order."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.view_tree import Source

HEAD = "from odoo import api, fields, models\n"


def model(name: str, body: str, inherit: str = "", kind: str = "Model") -> str:
    """One class statement. Without ``name`` it extends the model in ``inherit``."""
    lines = [f"_name = '{name}'"] if name else []
    lines += [f"_inherit = {inherit}"] if inherit else []
    code = "\n".join(f"    {line}" for line in [*lines, *body.strip("\n").split("\n")])
    return f"\nclass Some(models.{kind}):\n{code}\n"


def method(name: str) -> str:
    return f"def {name}(self):\n    return super().{name}()"


def code(*classes: str) -> dict[str, str]:
    return {"models/m.py": HEAD + "".join(classes)}


@pytest.fixture
def source(tmp_path: Path) -> Source:
    source = Source(tmp_path)
    source.module("base", [], code(model("base", method("web_save"), kind="AbstractModel")))
    thread = "message_ids = fields.One2many('mail.message', 'res_id')\n" + method("post")
    attachment = model("mail.attachment", "main_id = fields.Many2one('x')", "'mail.thread'", "AbstractModel")
    source.module("mail", ["base"], code(model("mail.thread", thread, kind="AbstractModel"), attachment))
    template = "categ_id = fields.Many2one('product.category', 'Category', required=True)"
    product = """_inherits = {'product.template': 'product_tmpl_id'}
product_tmpl_id = fields.Many2one('product.template')
barcode = fields.Char()"""
    classes = (
        model("product.template", template, "['mail.thread']"),
        model("product.product", product, "['mail.attachment']"),
    )
    source.module("product", ["mail"], code(*classes))
    return source


def stack(source: Source, name: str, method_name: str, installed: list[str] | None = None) -> list[str]:
    db = source.build()
    entries = db.get_method_stack(name, method_name, installed=db.expand_installed_modules(installed))
    return [f"{entry['model_name']}@{entry['source_module']}" for entry in entries]


def test_a_model_has_the_fields_of_its_mixins_of_its_delegated_model_and_of_every_model(source):
    # A module that adds to a model with a class of another kind does not change what the model is.
    source.module("log", ["product"], code(model("", "log = fields.Text()", "'product.product'", "AbstractModel")))
    source.module("report", ["base"], code(model("sale.report", "_auto = False\ntotal = fields.Float()")))
    db = source.build()
    fields = db.get_model("product.product")["fields"]
    came_from = {name: fields[name]["inherited_from"] for name in ("barcode", "main_id", "message_ids", "categ_id")}
    assert came_from == {
        "barcode": "",
        "main_id": "mail.attachment",
        "message_ids": "mail.thread",
        "categ_id": "product.template",
    }
    assert {"id", "display_name", "create_uid", "write_date"} < set(fields)
    # A database view and a mixin have no columns for who changed a record, and before 19.0 a mixin had no id.
    assert set(db.get_model("sale.report")["fields"]) == {"total", "id", "display_name"}
    assert "create_uid" not in db.get_model("mail.thread")["fields"]
    assert "id" not in source.build("18.0").get_model("mail.thread")["fields"]
    answer = source.ask("odoo_model", model="product.product", filter_text="categ_id")
    place = "[product, from `product.template` through `product_tmpl_id`]"
    assert f"- `categ_id`: **Many2one** (-> product.category, required) {place}" in answer


def test_overrides_run_in_the_order_in_which_odoo_loads_them(source):
    source.module("account", ["product"], code(model("", method("post"), "'product.product'")))
    source.module("mail_more", ["mail"], code(model("", method("post"), "'mail.thread'")))
    everyone = ["mail.thread@mail", "mail.thread@mail_more", "product.product@account"]
    assert stack(source, "product.product", "post") == everyone
    assert stack(source, "product.product", "web_save") == ["base@base"]
    answer = source.ask("odoo_method", model="product.product", method="post")
    assert "mail (mail.thread) -> mail_more (mail.thread) -> account. The last one is called first." in answer

    # Delegating to a model shares its fields, not its methods.
    source.module("only", ["product"], code(model("", method("list_all"), "'product.template'")))
    source.build().close()
    answer = source.ask("odoo_method", model="product.product", method="list_all")
    assert "`product.template` has it." in answer and "call it on `record.product_tmpl_id`" in answer

    # A mixin that is named first comes on top of the original, where the module that puts it there is installed.
    source.module("rating", ["base"], code(model("rating.mixin", method("write"), kind="AbstractModel")))
    source.module("stock", ["product"], code(model("", method("write"), "'product.template'")))
    first = model("product.template", method("write"), "['rating.mixin', 'product.template']")
    source.module("website", ["stock", "rating"], code(first))
    on_top = ["product.template@stock", "rating.mixin@rating", "product.template@website"]
    assert stack(source, "product.template", "write") == on_top
    assert stack(source, "product.template", "write", ["stock", "rating"]) == on_top[:1]


def test_modules_load_by_distance_from_base_and_then_by_name(tmp_path):
    source = Source(tmp_path)
    for name, depends in {"base": [], "z_ext": ["a"], "c_ext": ["b"], "a": ["base"], "b": [], "test_a": ["a"]}.items():
        source.module(name, depends)
    for version, order in {"18.0": "base a b c_ext test_a z_ext", "19.0": "base a test_a b c_ext z_ext"}.items():
        rows = source.build(version)._conn.execute("SELECT name FROM modules ORDER BY load_rank")
        assert " ".join(row["name"] for row in rows) == order


def test_every_class_of_a_module_counts_in_the_order_of_its_imports(source):
    write = model("", method("write"), "'res.users'")
    files = {
        "__init__.py": "from . import models\n",
        "models/__init__.py": "from . import users\nfrom . import a_view\n",
        "models/users.py": HEAD + model("res.users", "def write(self, vals): ...") + write,
        "models/a_view.py": HEAD + write,
        "models/forgotten.py": HEAD + write,
    }
    source.module("users", ["base"], files)
    entries = source.build().get_method_stack("res.users", "write")
    assert [entry["file_path"].rpartition("/")[2] for entry in entries] == ["users.py", "users.py", "a_view.py"]
    assert entries[0]["line_no"] < entries[1]["line_no"]


def test_what_odoo_itself_gives_to_every_model(source, tmp_path):
    orm = source.root / "tree" / "odoo" / "odoo" / "orm" / "models.py"
    orm.parent.mkdir(parents=True)
    orm.write_text(
        "class BaseModel:\n    def search(self): ...\n    def create(self, vals_list): return 'text' in vals_list\n"
    )
    source.build().close()
    answer = source.ask("odoo_method", model="product.product", method="search")
    assert "(Odoo's own code, every model has it) - `odoo/odoo/orm/models.py:2`" in answer
    # A model can take values that are no fields in its own `create`. The one that all models share says nothing.
    custom = Source(tmp_path / "custom")
    record = '<record id="r" model="product.template"><field name="text">B</field></record>'
    custom.module("custom", ["product"], {"data.xml": record})
    path = tmp_path / "custom" / "tree" / "odoo" / "addons" / "custom"
    assert "`text`" in source.ask("odoo_check_module", module_path=str(path))


def test_a_module_that_changes_a_detail_keeps_the_rest_of_the_field(source):
    line = """method = fields.Selection([('manual', 'M'), ('analytic', 'A')], compute='_compute_qty', store=True)
status = fields.Selection([('ready', 'R'), ('done', 'D')])
kind = fields.Selection('_kinds')
sent = fields.Selection(selection_add=[('sent', 'S')])
partner_id = fields.Many2one('res.partner', required=True)
note = fields.Char(required=True, compute='_compute_note')"""
    source.module("sale", ["base"], code(model("sale.line", line)))
    more = """method = fields.Selection(selection_add=[('stock', 'S'), ('analytic',), ('time', 'T')])
status = fields.Selection(selection_add=[(s, t) for s, t in NEW.items()])
partner_id = fields.Many2one(string='Client')
note = fields.Many2one('x')"""
    source.module("stock", ["sale"], code(model("", more, "'sale.line'")))
    source.build().close()
    answer = source.ask("odoo_model", model="sale.line")
    for text in (
        "`method`: **Selection** (compute=_compute_qty, stored, readonly, selection=['manual', 'stock', 'analytic', 'time'])",
        "`partner_id`: **Many2one** (-> res.partner, required) [sale, changed by stock]",
        "`note`: **Many2one** (-> x) [sale, changed by stock]",  # a new type starts from nothing
        # Values that are not in the data are not kept quiet.
        "`status`: **Selection** (selection=['ready', 'done'] and the values of `[(s, t) for s, t in NEW.items()]`)",
        "`kind`: **Selection** (selection from `_kinds`)",
        "`sent`: **Selection** (selection=['sent'], the other values are not in this data)",
    ):
        assert text in answer, (text, answer)
    alone = source.ask("odoo_model", model="sale.line", installed_modules=["sale"])
    assert "`status`: **Selection** (selection=['ready', 'done'])" in alone


def test_values_and_links_are_found_however_they_are_written(source):
    stage = """
from . import const
from .const import LEVELS

STATES = [('draft', 'Draft')]
class Stage(models.Model):
    _name = "sale.stage"
    level = fields.Selection(LEVELS)
    side = fields.Selection(selection=[(const.LEFT, "Left"), ("right", "Right"), *const.MORE.items()])
    state = fields.Selection(STATES + [('done', 'Done')], 'Status')
    parent_id = fields.Many2one(comodel_name=_name)
    line_ids = fields.One2many('sale.line', 'order_id', 'Lines')
    total = fields.Float(compute=lambda self: self._total(), readonly=False)
    phone = fields.Char('Phone', **related_employee('phone'))
    typed: int = fields.Integer()

global_ = fields.Boolean(compute="_compute_global")
setattr(Stage, "global", global_)
class More(models.Model):
    _name = "sale.stage"
    _inherit = _name
    note = fields.Text()
"""
    const = "LEFT = 'left'\nLEVELS = [('0', 'Low'), ('1', 'High')]\nMORE = {'up': 'Up', 'down': 'Down'}\n"
    source.module("stage", ["base"], {"models/const.py": const, "models/stage.py": HEAD + stage})
    found = source.build().get_model("sale.stage")
    fields = found["fields"]
    values = {name: fields[name]["selection_json"] for name in ("level", "side", "state")}
    assert values == {"level": '["0", "1"]', "side": '["left", "right", "up", "down"]', "state": '["draft", "done"]'}
    assert (fields["line_ids"]["inverse_name"], fields["parent_id"]["comodel_name"]) == ("order_id", "sale.stage")
    assert fields["total"]["compute"].startswith("lambda") and not fields["total"]["readonly"]
    assert {"global", "note", "typed"} < set(fields) and found["inherit_chain"] == []
    answer = source.ask("odoo_model", model="sale.stage")
    assert "- `phone`: **Char** (and what `related_employee('phone')` sets) [stage]" in answer


def test_the_comparison_tells_moved_from_removed(source):
    """Odoo 19.0 took `toggle_active` from the activity mixin to `base`, with it the models that use the mixin."""
    old = Source(source.root / "old", source.cache)
    old.module("base", [], code(model("base", method("web_save"), kind="AbstractModel")))
    taken = "def toggle_active(self): ...\ndef recipients(self, reply): ...\ndef gone(self): ..."
    own = "def create(self, values): ...\nmoved = fields.Char()"
    classes = model("activity.mixin", taken, kind="AbstractModel"), model("order", own, "['activity.mixin']")
    old.module("order", ["base"], code(*classes))
    old.build("18.0").close()
    everyone = "def toggle_active(self): ...\ndef recipients(self, reply, extra): ...\ndef create(self, vals_list): ..."
    source.module("web", ["base"], code(model("", everyone, "'base'", "AbstractModel")))
    mixin = model("activity.mixin", "def later(self): ...\nmoved = fields.Char()", kind="AbstractModel")
    source.module("order", ["web"], code(mixin, model("order", "note = fields.Char()", "['activity.mixin']")))
    source.build().close()
    answer = source.ask("odoo_diff", target="order", from_version="18.0", to_version="19.0")
    lines = answer[answer.index("## Methods") :].split("\n\n")[0].splitlines()
    assert lines == [
        "## Methods (1 removed, 1 added, 2 changed)",
        "- **Removed methods in what it gets from `activity.mixin`**: `gone`",
        "- **Added methods in what it gets from `activity.mixin`**: `later`",
        "- **Still there, but only through `base` (for every model) now**: `create`",
        "- **Still there, now through `base` (for every model) instead of `activity.mixin`**: `recipients`, `toggle_active`",
        "- `create`: `(self, values)` -> `(self, vals_list)`",
        "- `recipients`: `(self, reply)` -> `(self, reply, extra)`",
    ]
    assert "- **Still there, but only through `activity.mixin` now**: `moved`" in answer
