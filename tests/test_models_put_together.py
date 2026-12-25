"""A model as Odoo puts it together: fields and methods of every class, mixin and delegated model, in the right order."""

from __future__ import annotations

from pathlib import Path

import pytest

from sudoo.intelligence.field_definitions import merge_field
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


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    source = Source(tmp_path)
    source.module("base", [], {"models/base.py": HEAD + model("base", method("web_save"), kind="AbstractModel")})
    thread = model(
        "mail.thread",
        "message_ids = fields.One2many('mail.message', 'res_id')\n" + method("post"),
        kind="AbstractModel",
    )
    attachment = model(
        "mail.attachment", "main_id = fields.Many2one('ir.attachment')", "'mail.thread'", "AbstractModel"
    )
    source.module("mail", ["base"], {"models/thread.py": HEAD + thread + attachment})
    template = (
        "categ_id = fields.Many2one('product.category', 'Category', required=True)\nname = fields.Char(required=True)"
    )
    product = "_inherits = {'product.template': 'product_tmpl_id'}\nproduct_tmpl_id = fields.Many2one('product.template')\nbarcode = fields.Char()"
    source.module(
        "product",
        ["mail"],
        {
            "models/p.py": HEAD
            + model("product.template", template, "['mail.thread']")
            + model("product.product", product, "['mail.attachment']")
        },
    )
    return source


def stack(source: Source, name: str, method_name: str, installed: list[str] | None = None) -> list[str]:
    db = source.build()
    entries = db.get_method_stack(name, method_name, installed=db.expand_installed_modules(installed))
    return [f"{entry['model_name']}@{entry['source_module']}" for entry in entries]


def test_fields_from_a_mixin_of_a_mixin_and_from_the_delegated_model(source: Source):
    fields = source.build().get_model("product.product")["fields"]
    assert fields["barcode"]["inherited_from"] == ""
    assert fields["main_id"]["inherited_from"] == "mail.attachment"
    assert fields["message_ids"]["inherited_from"] == "mail.thread"
    categ = fields["categ_id"]
    assert (categ["inherited_from"], categ["through"], categ["comodel_name"]) == (
        "product.template",
        "product_tmpl_id",
        "product.category",
    )
    answer = source.ask("odoo_model", model="product.product", version="19.0", filter_text="categ_id")
    line = "- `categ_id`: **Many2one** (-> product.category, required) [product, from `product.template` through `product_tmpl_id`]"
    assert line in answer
    summary = source.ask("odoo_model", model="product.product", version="19.0")
    assert "- from `mail.thread` (1): `message_ids`" in summary
    assert "- from `product.template` through `product_tmpl_id` (2): `categ_id`, `name`" in summary


def test_fields_that_every_model_has(source: Source):
    report = "_auto = False\ntotal = fields.Float()"
    source.module("report", ["base"], {"models/r.py": HEAD + model("sale.report", report)})
    db = source.build()
    everywhere = {"id", "display_name"}
    log = {"create_uid", "create_date", "write_uid", "write_date"}
    assert everywhere | log < set(db.get_model("product.template")["fields"])
    assert everywhere < set(db.get_model("mail.thread")["fields"])
    # A database view and a mixin have no columns for who changed a record.
    assert set(db.get_model("sale.report")["fields"]) == {"total", *everywhere}
    assert not log & set(db.get_model("mail.thread")["fields"])
    assert db.get_model("product.template")["fields"]["create_uid"]["comodel_name"] == "res.users"
    answer = source.ask("odoo_model", model="sale.report", version="19.0")
    assert "- from every model (2): `display_name`, `id`" in answer
    # Before 19.0 a mixin had no id and no name.
    older = source.build("18.0")
    assert everywhere < set(older.get_model("sale.report")["fields"])
    assert not everywhere & set(older.get_model("mail.thread")["fields"])


def test_a_model_that_writes_an_automatic_field_itself(source: Source):
    """Odoo adds nothing then: the field is only what the class says, and other models can still take the rest."""
    log = model("device.log", "create_date = fields.Datetime('Seen on', index=True)")
    device = model("device", "_auto = False\nplace = fields.Char()", "'device.log'")
    source.module("device", ["base"], {"models/d.py": HEAD + log + device})
    db = source.build()
    seen = db.get_model("device.log")["fields"]["create_date"]
    assert (seen["string"], seen["readonly"], seen["source_module"], seen["changed_by"]) == (
        "Seen on",
        False,
        "device",
        [],
    )
    fields = db.get_model("device")["fields"]
    assert (fields["create_date"]["string"], fields["write_uid"]["string"]) == ("Seen on", "Last Updated by")


def test_the_kind_of_a_model_comes_from_the_class_that_makes_it(source: Source):
    """A mixin on top changes nothing, and the kind can come from a class of another file."""
    mixins = model("job.mixin", "note = fields.Char()", kind="AbstractModel").replace("Some", "JobMixin")
    job = "_inherits = {'job.action': 'action_id'}\naction_id = fields.Many2one('job.action')"
    models = model("job.action", "code = fields.Text()") + model("job", job)
    source.module("job", ["base"], {"models/mixins.py": HEAD + mixins, "models/models.py": HEAD + models})
    multi = HEAD + "from odoo.addons.job.models.mixins import JobMixin\n"
    multi += model("job.multi", "sites = fields.Char()", "['job.mixin']").replace("models.Model", "JobMixin")
    source.module(
        "job_log", ["job"], {"models/j.py": multi + model("", "log = fields.Text()", "'job'", "AbstractModel")}
    )
    db = source.build()
    assert [db.get_model(name)["model_type"] for name in ("job", "job.multi")] == ["Model", "AbstractModel"]
    fields = db.get_model("job")["fields"]
    assert (fields["code"]["through"], "create_uid" in fields) == ("action_id", True)
    assert "create_uid" not in db.get_model("job.multi")["fields"]


def test_a_method_that_a_mixin_brings_along(source: Source):
    source.module("account", ["product"], {"models/a.py": HEAD + model("", method("post"), "'product.product'")})
    source.module("mail_more", ["mail"], {"models/m.py": HEAD + model("", method("post"), "'mail.thread'")})
    assert stack(source, "product.product", "post") == [
        "mail.thread@mail",
        "mail.thread@mail_more",
        "product.product@account",
    ]
    assert stack(source, "product.product", "web_save") == ["base@base"]
    answer = source.ask("odoo_method", model="product.product", method="post", version="19.0")
    assert (
        "- **Load order**: mail (mail.thread) -> mail_more (mail.thread) -> account. The last one is called first."
        in answer
    )
    # Delegating to a model shares its fields, not its methods.
    source.module("only", ["product"], {"models/o.py": HEAD + model("", method("list_all"), "'product.template'")})
    assert stack(source, "product.product", "list_all") == []
    answer = source.ask("odoo_method", model="product.product", method="list_all", version="19.0")
    assert "`product.template` has it." in answer and "call it on `record.product_tmpl_id`" in answer
    missing = source.ask("odoo_model", model="product.product", version="19.0", installed_modules=["mail"])
    assert "needs a module that is not in installed_modules" in missing


def test_a_mixin_that_is_named_first_comes_on_top_of_the_original(source: Source):
    mixin = model("rating.mixin", method("write"), kind="AbstractModel")
    source.module("rating", ["base"], {"models/r.py": HEAD + mixin})
    source.module("stock", ["product"], {"models/s.py": HEAD + model("", method("write"), "'product.template'")})
    first = model("product.template", method("write"), "['rating.mixin', 'product.template']")
    source.module("website", ["stock", "rating"], {"models/w.py": HEAD + first})
    assert stack(source, "product.template", "write") == [
        "product.template@stock",
        "rating.mixin@rating",
        "product.template@website",
    ]
    # The mixin is installed, but not the module that puts it on this model.
    assert stack(source, "product.template", "write", ["stock", "rating"]) == ["product.template@stock"]


def test_every_class_of_a_module_counts_in_the_order_of_its_imports(source: Source):
    first = model("res.users", "name = fields.Char()\ndef write(self, vals):\n    return 'the main one'")
    second = model("", "login = fields.Char()\n" + method("write"), "'res.users'")
    files = {
        "__init__.py": "from . import models\n",
        "models/__init__.py": "from . import users\nfrom . import a_view\n",
        "models/users.py": HEAD + first + second,
        "models/a_view.py": HEAD + model("", method("write"), "'res.users'"),
        "models/forgotten.py": HEAD + model("", method("write"), "'res.users'"),
    }
    source.module("users", ["base"], files)
    db = source.build()
    entries = db.get_method_stack("res.users", "write")
    assert [(e["file_path"].rpartition("/")[2], e["line_no"]) for e in entries] == [
        ("users.py", 6),
        ("users.py", 12),
        ("a_view.py", 5),
    ]
    assert "the main one" in entries[0]["source"]
    assert {"name", "login"} < set(db.get_model("res.users")["fields"])


def odoos_own_code(source: Source, code: str) -> None:
    orm = source.root / "tree" / "odoo" / "odoo" / "orm" / "models.py"
    orm.parent.mkdir(parents=True)
    orm.write_text(code)


def test_the_methods_that_odoo_gives_to_every_model(source: Source):
    odoos_own_code(
        source,
        "class Other:\n    def nothing(self): ...\n\nclass BaseModel:\n    def web_save(self): ...\n    def search(self): ...\n",
    )
    assert stack(source, "mail.thread", "web_save") == ["BaseModel@base", "base@base"]
    answer = source.ask("odoo_method", model="product.product", method="search", version="19.0")
    assert "(Odoo's own code, every model has it) - `odoo/odoo/orm/models.py:6`" in answer
    assert "nothing" not in source.ask("odoo_search", query="nothing", version="19.0").split("hits")[1]


def test_a_module_that_changes_a_detail_keeps_the_rest_of_the_field(source: Source):
    line = """
qty_method = fields.Selection(selection=[('manual', 'M'), ('analytic', 'A')], compute='_compute_qty', store=True, required=True)
partner_id = fields.Many2one('res.partner', domain=[('active', '=', True)], tracking=True)
"""
    source.module("sale", ["base"], {"models/l.py": HEAD + model("sale.line", line)})
    more = "qty_method = fields.Selection(selection_add=[('stock', 'S'), ('analytic',), ('time', 'T')])\npartner_id = fields.Many2one(string='Client')"
    source.module("sale_stock", ["sale"], {"models/l.py": HEAD + model("", more, "'sale.line'")})
    source.build()
    answer = source.ask("odoo_model", model="sale.line", version="19.0")
    assert (
        "- `qty_method`: **Selection** (compute=_compute_qty, stored, required, readonly, "
        "selection=['manual', 'stock', 'analytic', 'time']) [sale, changed by sale_stock]"
    ) in answer
    assert "- `partner_id`: **Many2one** (-> res.partner) [sale, changed by sale_stock]" in answer
    assert "Many2one(res.partner) Client" in source.ask("odoo_search", query="partner_id", version="19.0", kind="field")


def test_values_that_code_adds_are_named_next_to_the_known_ones(source: Source):
    line = "status = fields.Selection([('ready', 'R'), ('done', 'D')])\nkind = fields.Selection('_kinds')"
    source.module("peppol", ["base"], {"models/l.py": HEAD + model("answer", line)})
    more = "status = fields.Selection(selection_add=[(s, t) for s, t in NEW.items()])\nkind = fields.Selection(selection_add=[('a', 'A')])"
    source.module("pdp", ["peppol"], {"models/l.py": HEAD + model("", more, "'answer'")})
    last = "status = fields.Selection(selection_add=[('refused', 'X')])"
    source.module("pdp_more", ["pdp"], {"models/l.py": HEAD + model("", last, "'answer'")})
    source.build().close()
    answer = source.ask("odoo_model", model="answer", version="19.0")
    assert (
        "`status`: **Selection** (selection=['ready', 'done', 'refused'] and the values of "
        "`[(s, t) for s, t in NEW.items()]`) [peppol, changed by pdp, pdp_more]"
    ) in answer
    assert "`kind`: **Selection** (selection=['a'] and the values of `_kinds`)" in answer
    alone = source.ask("odoo_model", model="answer", version="19.0", installed_modules=["peppol"])
    assert "`status`: **Selection** (selection=['ready', 'done'])" in alone


def test_values_that_are_not_in_the_data_are_not_kept_quiet(source: Source):
    """The module that has the field, for example one of Odoo Enterprise, is not in the index."""
    line = "status = fields.Selection(selection_add=[('sent', 'S')])\nkind = fields.Selection(string='Kind')"
    source.module("bridge", ["base"], {"models/l.py": HEAD + model("answer", line)})
    source.build().close()
    answer = source.ask("odoo_model", model="answer", version="19.0")
    assert "`status`: **Selection** (selection=['sent'], the other values are not in this data)" in answer
    assert "`kind`: **Selection** (the values are not in this data)" in answer


def test_values_and_links_are_found_however_they_are_written(source: Source):
    code = "STATES = [('draft', 'Draft')]\n" + model(
        "sale.order",
        """
state = fields.Selection(STATES + [('done', 'Done')], 'Status')
kind = fields.Selection('_kinds')
line_ids = fields.One2many('sale.line', 'order_id', 'Lines')
total = fields.Float(compute=lambda self: self._total(), readonly=False)
phone = fields.Char('Phone', **related_employee('phone'))
rate = fields.Float(company_dependent=True)
self_id = fields.Many2one(comodel_name=_name)
""",
    )
    source.module("sale", ["base"], {"models/o.py": HEAD + code})
    stage = """
from . import const
from .const import LEVELS


class Stage(models.Model):
    _name = "sale.stage"
    level = fields.Selection(LEVELS)
    side = fields.Selection(selection=[(const.LEFT, "Left"), ("right", "Right"), *const.MORE.items()])
    way = fields.Selection(list(const.MORE.items()), "Way")


global_ = fields.Boolean(compute="_compute_global")
setattr(Stage, "global", global_)


class More(models.Model):
    _name = "sale.stage"
    _inherit = _name
    note = fields.Text()
"""
    const = "LEFT = 'left'\nLEVELS = [('0', 'Low'), ('1', 'High')]\nMORE = {'up': 'Up', 'down': 'Down'}\n"
    source.module("stage", ["base"], {"models/const.py": const, "models/stage.py": HEAD + stage})
    db = source.build()
    stage_fields = db.get_model("sale.stage")["fields"]
    assert stage_fields["level"]["selection_json"] == '["0", "1"]'
    assert stage_fields["side"]["selection_json"] == '["left", "right", "up", "down"]'
    assert stage_fields["way"]["selection_json"] == '["up", "down"]'
    assert stage_fields["global"]["compute"] == "_compute_global"
    assert db.get_model("sale.stage")["inherit_chain"] == [] and "note" in stage_fields and "level" in stage_fields
    fields = db.get_model("sale.order")["fields"]
    assert fields["state"]["selection_json"] == '["draft", "done"]' and fields["state"]["string"] == "Status"
    assert (fields["kind"]["selection_json"], fields["kind"]["selection_from"]) == ("[]", "_kinds")
    assert fields["line_ids"]["inverse_name"] == "order_id"
    assert fields["self_id"]["comodel_name"] == "sale.order"
    assert fields["total"]["compute"].startswith("lambda") and not fields["total"]["readonly"]
    answer = source.ask("odoo_model", model="sale.order", version="19.0")
    assert "- `phone`: **Char** (and what `related_employee('phone')` sets) [sale]" in answer
    assert "- `rate`: **Float** (a value for each company) [sale]" in answer
    # Until 17.0 these values were not in the table of the model.
    source.build("17.0").close()
    answer = source.ask("odoo_model", model="sale.order", version="17.0")
    assert "- `rate`: **Float** (not stored, a value for each company) [sale]" in answer


def _definition(field_type: str, attrs: str, module: str = "a", **columns: str) -> dict:
    empty = dict.fromkeys(("comodel_name", "inverse_name", "related", "compute", "string", "domain"), "")
    return {
        **empty,
        "field_type": field_type,
        "attrs_json": attrs,
        "selection_json": "[]",
        "source_module": module,
        **columns,
    }


def test_a_new_type_starts_from_nothing():
    text = _definition("Char", '{"required": true, "compute": "_compute_x"}')
    assert merge_field([text, _definition("Many2one", '{"comodel_name": "x"}', "b")])["compute"] == ""
    # An Image is a Binary with more to it.
    picture = merge_field([_definition("Binary", '{"required": true}'), _definition("Image", "{}", "b")])
    assert (picture["field_type"], picture["required"], picture["changed_by"]) == ("Image", True, ["b"])


def test_the_comparison_tells_moved_from_removed(source: Source):
    old = Source(source.root / "old")
    before = "note = fields.Char(related='x.note')\nold = fields.Char()\nmoved = fields.Char()"
    old.module("base", [], {"models/b.py": HEAD + model("order", before)})
    old.build("18.0").close()
    (source.root / "cache").mkdir(exist_ok=True)
    (old.root / "cache" / "18.0.sqlite").rename(source.root / "cache" / "18.0.sqlite")
    mixin = model("order.mixin", "moved = fields.Char()\nextra = fields.Char()", kind="AbstractModel")
    source.module(
        "order",
        ["base"],
        {
            "models/o.py": HEAD
            + mixin
            + model("order", "note = fields.Char(**related_field('note'))", "['order.mixin']")
        },
    )
    source.build().close()
    answer = source.ask("odoo_diff", target="order", from_version="18.0", to_version="19.0")
    assert "- **Removed fields**: `old`\n" in answer
    assert "- **Added fields in what it gets from `order.mixin`**: `extra`\n" in answer
    assert "- **Still there, but only through `order.mixin` now**: `moved`\n" in answer and "web_save" not in answer
    assert "- `note`: the rest is set by `none` -> `related_field('note')`\n" in answer


def test_a_method_that_every_model_has_now_is_not_removed(source: Source):
    """Odoo 19.0 took `toggle_active` from the activity mixin to `base`, with it the models that use the mixin."""
    start = method("web_save")
    own = "def create(self, values): ...\n" + method("own")
    old = Source(source.root / "old")
    old.module("base", [], {"models/base.py": HEAD + model("base", start, kind="AbstractModel")})
    taken = "def toggle_active(self): ...\ndef recipients(self, reply): ...\ndef gone(self): ..."
    mixin = model("activity.mixin", taken, kind="AbstractModel")
    old.module("order", ["base"], {"models/o.py": HEAD + mixin + model("order", own, "['activity.mixin']")})
    old.build("18.0").close()
    (source.root / "cache").mkdir(exist_ok=True)
    (old.root / "cache" / "18.0.sqlite").rename(source.root / "cache" / "18.0.sqlite")
    everyone = "def toggle_active(self): ...\ndef recipients(self, reply, extra): ...\ndef create(self, vals_list): ..."
    source.module("web", ["base"], {"models/b.py": HEAD + model("", everyone, "'base'", "AbstractModel")})
    mixin = model("activity.mixin", "def later(self): ...", kind="AbstractModel")
    code = HEAD + mixin + model("order", method("own"), "['activity.mixin']")
    source.module("order", ["web"], {"models/o.py": code})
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


def custom_module(folder: Path, python: str, data: str = "") -> str:
    """A module of somebody else on top of `product`."""
    (folder / "models").mkdir(parents=True)
    manifest = {"name": "Custom", "depends": ["product"], "data": ["data.xml"] if data else []}
    (folder / "__manifest__.py").write_text(repr(manifest))
    (folder / "__init__.py").write_text("from . import models")
    (folder / "models" / "__init__.py").write_text("from . import p")
    (folder / "models" / "p.py").write_text(HEAD + python)
    if data:
        (folder / "data.xml").write_text(f"<odoo>{data}</odoo>")
    return str(folder)


def test_the_module_check_takes_inherited_fields(source: Source, tmp_path: Path):
    source.build().close()
    depends = "@api.depends('categ_id', 'message_ids', 'create_date', 'main_id')\ndef _compute_x(self):\n    pass"
    body = f"x = fields.Char(compute='_compute_x')\n{depends}"
    path = custom_module(tmp_path / "custom", model("", body, "'product.product'"))
    answer = source.ask("odoo_check_module", module_path=path, version="19.0")
    assert "PASS (0 critical" in answer and "does not exist" not in answer


def test_the_module_check_finds_an_unknown_field_with_a_common_name(source: Source, tmp_path: Path):
    """A model can take values that are no fields in its own `create`. The one that all models share says nothing."""
    odoos_own_code(source, "class BaseModel:\n    def create(self, vals_list):\n        return 'text' in vals_list\n")
    source.build().close()
    data = '<record id="r" model="product.template"><field name="name">A</field><field name="text">B</field></record>'
    path = custom_module(tmp_path / "custom", "", data)
    answer = source.ask("odoo_check_module", module_path=path, version="19.0")
    assert "`text`" in answer and "PASS" not in answer
