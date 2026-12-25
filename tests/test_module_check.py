"""The module check on small custom modules: what Odoo refuses must fail, what Odoo accepts must pass."""

from __future__ import annotations

from pathlib import Path

import pytest

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.v4_validator import check_custom_module
from sudoo.knowledge.playbooks import GOTCHA_RULES, changed_by
from tests.odoo_tree import make_revision_1, make_snapshot, odoo_file, page, view, write_module

HEADER = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"


@pytest.fixture(scope="module")
def odoo19(tmp_path_factory):
    db = make_snapshot(tmp_path_factory.mktemp("odoo19"))
    yield db
    db.close()


def check(db, tmp_path: Path, files: dict[str, str] | None = None, *, name: str = "my_module", **manifest):
    """Write a module that depends on sale and check it. XML files are listed in the manifest by themselves."""
    files = files or {}
    manifest = {"depends": ["sale"], "data": [rel for rel in files if rel.endswith((".xml", ".csv"))], **manifest}
    return check_custom_module(write_module(tmp_path / "addons", name, files, **manifest), db)


def found(report, severity: str = "critical") -> list[str]:
    return [f"{f.file}:{f.line}: {f.message} {f.fix}" for f in report.findings if f.severity == severity]


def model(body: str, base: str = "Model") -> str:
    lines = "\n".join(f"    {line}" for line in body.splitlines())
    return f"from odoo import api, fields, models\nclass Thing(models.{base}):\n{lines}\n"


def computed(depends: str, start: str = '_inherit = "sale.order"', base: str = "Model") -> str:
    """A model with a computed field that depends on the given names."""
    field = f'x = fields.Char(compute="_compute_x")\n@api.depends({depends})\ndef _compute_x(self): pass'
    return model(f"{start}\n{field}", base)


# ---------------------------------------------------------------------------
# Odoo's official format
# ---------------------------------------------------------------------------


def test_search_view_is_checked_with_the_official_format(odoo19, tmp_path):
    panel = '<searchpanel><field name="partner_id" icon="group"/></searchpanel>'
    good = view("search", f'<search><field name="name"/><group><filter name="a"/></group>{panel}</search>')
    report = check(odoo19, tmp_path / "good", {"views/v.xml": odoo_file(good)})
    assert (found(report), report.rng_validated) == ([], 1)

    bad = view("search", '<search><field name="name"/><group string="Group By"><filter name="a"/></group></search>')
    [message] = found(check(odoo19, tmp_path / "bad", {"views/v.xml": odoo_file(bad)}))
    assert "official format" in message
    assert "in a bare `<group>`" in message


def test_change_that_breaks_the_official_format_of_a_standard_view(odoo19, tmp_path):
    change = '<field name="name" position="after"><group string="More"><filter name="a"/></group></field>'
    report = check(odoo19, tmp_path, {"views/v.xml": odoo_file(view("s", change, inherit="sale.view_order_search"))})
    assert ["official format" in m for m in found(report)] == [True]


def test_list_view_of_17_uses_the_schema_with_the_old_name(tmp_path):
    db = make_snapshot(tmp_path, "17.0")
    lines = '<field name="order_line"><tree><field name="tax_ids"/></tree></field>'
    good = view("l", f'<tree><field name="name"/>{lines}</tree>')
    good = check(db, tmp_path / "good", {"views/v.xml": odoo_file(good)})
    assert (found(good), good.rng_validated) == ([], 1)
    bad = view("l", '<tree wrong="1"><field name="name"/></tree>')
    assert "official format" in found(check(db, tmp_path / "bad", {"views/v.xml": odoo_file(bad)}))[0]
    new_tag = check(db, tmp_path / "new", {"views/v.xml": odoo_file(view("l", '<list><field name="name"/></list>'))})
    assert "which Odoo 17.0 does not know" in found(new_tag)[0] and "Write `<tree>`" in found(new_tag)[0]


def test_format_that_could_not_be_loaded_is_not_counted_as_checked(tmp_path):
    db = make_snapshot(tmp_path, without=("common.rng",))
    report = check(db, tmp_path, {"views/v.xml": odoo_file(view("s", '<search><field name="name"/></search>'))})
    assert report.rng_validated == 0
    assert "was not checked" in found(report, "warning")[0]


# ---------------------------------------------------------------------------
# The places a change points at
# ---------------------------------------------------------------------------


def order_form(*changes: str, xml_id: str = "form") -> str:
    return view(xml_id, "".join(changes), inherit="sale.view_order_form")


def test_short_form_of_a_change_is_tested(odoo19, tmp_path):
    good = order_form('<field name="partner_id" position="after"><field name="name"/></field>')
    assert found(check(odoo19, tmp_path / "good", {"views/v.xml": odoo_file(good)})) == []
    bad = order_form('<field name="partner_ref" position="after"><field name="name"/></field>')
    [message] = found(check(odoo19, tmp_path / "bad", {"views/v.xml": odoo_file(bad)}))
    assert '<field name="partner_ref" position="after">' in message
    assert "does not exist in Odoo 19.0" in message


def test_element_to_move_is_tested(odoo19, tmp_path):
    change = '<field name="partner_id" position="after"><field name="{}" position="move"/></field>'
    assert found(check(odoo19, tmp_path / "ok", {"views/v.xml": odoo_file(order_form(change.format("name")))})) == []
    [message] = found(check(odoo19, tmp_path / "bad", {"views/v.xml": odoo_file(order_form(change.format("gone")))}))
    assert '`<field name="gone" position="move">` finds nothing' in message


def test_copy_without_changes_is_a_screen(odoo19, tmp_path):
    copy = (
        '<record id="copy" model="ir.ui.view"><field name="name">copy</field><field name="model">sale.order</field>'
        '<field name="inherit_id" ref="sale.view_order_form"/><field name="mode">primary</field></record>'
    )
    change = '<field name="{}" position="after"><field name="name"/></field>'
    good = odoo_file(copy, view("change", change.format("partner_id"), inherit="copy"))
    assert check(odoo19, tmp_path / "good", {"views/v.xml": good}).findings == []
    bad = odoo_file(copy, view("change", change.format("gone"), inherit="copy"))
    assert "finds nothing in `sale.view_order_form`" in found(check(odoo19, tmp_path / "bad", {"views/v.xml": bad}))[0]


def test_template_change_is_tested(odoo19, tmp_path):
    template = (
        '<template id="doc" inherit_id="sale.report_order"><xpath expr="{}" position="after"><p/></xpath></template>'
    )
    good = check(odoo19, tmp_path / "good", {"views/v.xml": odoo_file(template.format("//div[hasclass('page')]"))})
    assert (found(good), good.anchors_verified) == ([], 1)
    bad = check(odoo19, tmp_path / "bad", {"views/v.xml": odoo_file(template.format("//h1"))})
    assert "finds nothing in `sale.report_order`" in found(bad)[0]


def test_change_can_build_on_an_earlier_change_of_the_module(odoo19, tmp_path):
    first = order_form(
        '<group position="after"><notebook/></group>',
        '<xpath expr="//notebook" position="inside"><page name="mine"/></xpath>',
        '<xpath expr="//page[@name=\'mine\']" position="inside"><field name="message_ids"/></xpath>',
    )
    second = order_form('<page name="mine" position="inside"><field name="name"/></page>', xml_id="second")
    third = view("third", '<field name="message_ids" position="replace"/>', inherit="form")
    assert found(check(odoo19, tmp_path / "ok", {"views/v.xml": odoo_file(first, second, third)})) == []
    [message] = found(check(odoo19, tmp_path / "wrong_order", {"views/v.xml": odoo_file(second, first)}))
    assert "finds nothing" in message


def test_change_to_a_view_that_is_switched_off(odoo19, tmp_path):
    change = '<template id="t" inherit_id="website.option"><b id="{}" position="after"><i/></b></template>'
    good = check(odoo19, tmp_path / "good", {"views/v.xml": odoo_file(change.format("extra"))}, depends=["website"])
    assert (good.findings, good.anchors_verified) == ([], 1)
    bad = check(odoo19, tmp_path / "bad", {"views/v.xml": odoo_file(change.format("gone"))}, depends=["website"])
    assert found(bad) == []
    assert "when the option `website.option`, which is off by default, is switched on" in found(bad, "warning")[0]


def test_view_that_odoo_creates_for_a_web_page(odoo19, tmp_path):
    change = '<template id="{0}_change" inherit_id="{0}_ir_ui_view"><xpath expr="//{1}" position="after"/></template>'
    files = {
        "views/v.xml": odoo_file(
            change.format("website.thanks", "p"),
            page("mine", "<t><h1>Mine</h1></t>"),
            change.format("mine", "h1"),
        )
    }
    report = check(odoo19, tmp_path / "good", files, depends=["website"])
    assert (report.findings, report.anchors_verified) == ([], 2)
    files["views/v.xml"] = odoo_file(change.format("website.thanks", "h1"), change.format("website.home_page", "p"))
    messages = found(check(odoo19, tmp_path / "bad", files, depends=["website"]))
    assert "finds nothing in `website.thanks_ir_ui_view`" in messages[0]
    assert "`website.home_page_ir_ui_view`, but it does not exist" in messages[1]


@pytest.mark.parametrize(
    ("version", "change", "refused"),
    [
        ("19.0", '<page string="Other Info" position="inside"><field name="name"/></page>', "string"),
        ("19.0", '<xpath expr="//page[@string=\'Other Info\']" position="inside"/>', "string"),
        ("16.0", '<xpath expr="//page[@title=\'Other Info\']" position="inside"/>', "title"),
        ("18.0", '<xpath expr="//page[@value=\'1\']" position="inside"/>', "value"),
        ("19.0", '<xpath expr="//page[@value=\'1\']" position="inside"/>', ""),
        ("19.0", '<page name="info" position="attributes"><attribute name="string">Info</attribute></page>', ""),
    ],
)
def test_translated_text_cannot_say_where_a_change_goes(tmp_path, version, change, refused):
    form = view("form", '<form><page name="info" string="Other Info" value="1"/></form>')
    files = {"views/v.xml": odoo_file(form, view("change", change, inherit="form"))}
    messages = found(check(make_snapshot(tmp_path, version), tmp_path, files))
    assert [f"looks for the text of `{refused}`" in m for m in messages] == ([True] if refused else [])
    if refused == "string":
        assert "Use the name of the element: `//page[@name='info']`" in messages[0]


def test_record_that_sets_values_of_a_view_of_another_module(odoo19, tmp_path):
    record = (
        '<record id="{}" model="ir.ui.view"><field name="arch" type="xml">'
        '<form><field name="partner_id"/></form></field></record>'
    )
    good = {"views/v.xml": odoo_file(record.format("sale.view_order_form"))}
    assert check(odoo19, tmp_path / "good", good).findings == []
    missing = {"views/v.xml": odoo_file(record.format("sale_crm.order_form_crm"), record.format("sale.no_such_form"))}
    [other, unknown] = found(check(odoo19, tmp_path / "missing", missing))
    assert "`sale_crm.order_form_crm`: it is changed here, but it comes from the Odoo module `sale_crm`" in other
    assert "`sale.no_such_form`: it is changed here, but it does not exist in Odoo 19.0" in unknown


def test_change_names_the_model_of_the_screen(odoo19, tmp_path):
    change = '<field name="partner_id" position="after"><field name="nonsense"/></field>'
    other = view("change", change, model="sale.order.line", inherit="sale.view_order_form")
    report = check(odoo19, tmp_path / "other", {"views/v.xml": odoo_file(other)})
    [message] = found(report)
    assert "names the model `sale.order.line`, so Odoo leaves the change out" in message
    assert '<field name="model">sale.order</field>' in message
    assert report.anchors_verified == 0

    without = other.replace('<field name="model">sale.order.line</field>', "")
    [message] = found(check(odoo19, tmp_path / "without", {"views/v.xml": odoo_file(without)}))
    assert "names no model, so Odoo refuses it" in message
    # Only Odoo can work out this one.
    computed_model = other.replace('model">sale.order.line<', 'model" eval="obj().model_id.model"><')
    computed_model = computed_model.replace("nonsense", "name")
    assert check(odoo19, tmp_path / "computed", {"views/v.xml": odoo_file(computed_model)}).findings == []
    # A separate copy of a screen can show another model.
    fields = '<xpath expr="//field[@name=\'order_line\']" position="replace"/>'
    copy = view(
        "copy", fields, model="crm.lead", inherit="sale.view_order_form", extra='<field name="mode">primary</field>'
    )
    assert found(check(odoo19, tmp_path / "copy", {"views/v.xml": odoo_file(copy)}, depends=["sale_crm"])) == []

    # Odoo shows it all the same when something opens it by its id, in Python or in the browser.
    opened = view("lead_form", fields, model="crm.lead", inherit="sale.view_order_form")
    code = "class Order(models.Model):\n    _inherit = 'sale.order'\n    def go(self): return self.env.ref('my_module.lead_form')\n"
    files = {"views/v.xml": odoo_file(opened), "models/a.py": f"from odoo import models\n{code}"}
    report = check(odoo19, tmp_path / "opened", files, depends=["sale_crm"])
    assert (report.findings, report.anchors_verified) == ([], 1)
    script = {"views/v.xml": odoo_file(opened), "static/src/a.js": "openView('my_module.lead_form');"}
    assert check(odoo19, tmp_path / "script", script, depends=["sale_crm"]).findings == []
    files["views/v.xml"] = odoo_file(
        opened.replace('position="replace"/>', "position=\"replace\"><field name='gone'/></xpath>")
    )
    assert "`gone` of `crm.lead`" in found(check(odoo19, tmp_path / "wrong", files, depends=["sale_crm"]))[0]


def test_short_parent_id_means_a_view_of_the_module_itself(odoo19, tmp_path):
    own = view("view_order_form", '<form><field name="crew"/></form>', model="my.crew")
    change = view("change", '<field name="crew" position="after"/>', model="my.crew", inherit="view_order_form")
    code = model('_name = "my.crew"\ncrew = fields.Char()')
    access = HEADER + "a,a,model_my_crew,,1,1,1,1\n"
    files = {"models/crew.py": code, "security/ir.model.access.csv": access, "views/v.xml": odoo_file(own, change)}
    assert found(check(odoo19, tmp_path / "ok", files)) == []

    files["views/v.xml"] = odoo_file(change)
    assert "this module has no such view" in found(check(odoo19, tmp_path / "missing", files))[0]
    files = {**files, "views/a.xml": odoo_file(change), "views/v.xml": odoo_file(own)}
    late = check(odoo19, tmp_path / "late", files, data=["security/ir.model.access.csv", "views/a.xml", "views/v.xml"])
    assert "List 'views/v.xml' before 'views/a.xml'" in found(late)[0]


# ---------------------------------------------------------------------------
# Only what `depends` brings in is there
# ---------------------------------------------------------------------------


def test_place_and_field_from_a_module_that_is_not_a_dependency(odoo19, tmp_path):
    files = {
        "models/sale.py": computed('"opportunity_id"'),
        "views/v.xml": odoo_file(
            order_form('<field name="opportunity_id" position="after"><field name="name"/></field>')
        ),
    }
    messages = found(check(odoo19, tmp_path / "without", files))
    assert len(messages) == 2
    assert all("Add 'sale_crm' to 'depends'" in m for m in messages)
    assert found(check(odoo19, tmp_path / "with", files, depends=["sale_crm"])) == []


def test_place_that_another_module_takes_away_again(odoo19, tmp_path):
    change = order_form('<button name="sign" position="after"><button name="x" type="object"/></button>')
    [message] = found(check(odoo19, tmp_path, {"views/v.xml": odoo_file(change)}))
    assert "Add 'sale_sign' to 'depends'" in message


def test_field_of_a_mixin_comes_from_the_module_that_uses_the_mixin(odoo19, tmp_path):
    files = {"models/a.py": computed('"rating_count"')}
    for name, depends in (("none", ["sale"]), ("mixin", ["sale", "rating"])):
        [message] = found(check(odoo19, tmp_path / name, files, depends=depends))
        assert "Add 'sale_rating' to 'depends'" in message
    assert found(check(odoo19, tmp_path / "right", files, depends=["sale_rating"])) == []


def test_field_of_a_module_that_installs_itself_is_a_warning(odoo19, tmp_path):
    report = check(odoo19, tmp_path, {"models/a.py": computed('"reminder"')})
    assert found(report) == []
    [message] = found(report, "warning")
    assert "`sale_reminder`, which Odoo installs by itself" in message
    # Only for companies in one country, and with a module that this one needs.
    report = check(odoo19, tmp_path / "pt", {"models/a.py": computed('"tax_code", "partner_id.vat_checked"')})
    assert found(report) == []
    [own, needed] = found(report, "warning")
    assert "`sale_pt`, which Odoo installs by itself only for a company in PT" in own
    assert "`vat`, which Odoo installs by itself only for a company in PT" in needed


def test_module_that_is_not_installed_cannot_remove_a_place(odoo19, tmp_path):
    change = {
        "views/v.xml": odoo_file(order_form('<header position="inside"><button name="x" type="object"/></header>'))
    }
    assert found(check(odoo19, tmp_path / "without", change)) == []
    assert "finds nothing" in found(check(odoo19, tmp_path / "with", change, depends=["sale_crm"]))[0]


# ---------------------------------------------------------------------------
# Field and model names
# ---------------------------------------------------------------------------


def test_field_names_in_views_are_looked_up_in_the_right_model(odoo19, tmp_path):
    lines = '<xpath expr="//field[@name=\'order_line\']/list/field" position="after">{}</xpath>'
    good = order_form(
        lines.format('<field name="description"/>'),
        '<field name="name" position="after"><field name="message_ids"/><field name="create_date"/></field>',
    )
    report = check(odoo19, tmp_path / "good", {"views/v.xml": odoo_file(good)})
    assert (found(report), report.fields_verified) == ([], 3)

    bad = order_form(
        lines.format('<field name="partner_id"/>'), '<header position="after"><field name="colour"/></header>'
    )
    messages = found(check(odoo19, tmp_path / "bad", {"views/v.xml": odoo_file(bad)}))
    assert any("`partner_id` of `sale.order.line`" in m for m in messages)
    assert any("`colour` of `sale.order`" in m for m in messages)
    assert len(messages) == 2


def test_field_that_the_module_points_to_another_model(odoo19, tmp_path):
    code = """
    from odoo import api, fields, models
    class Item(models.Model):
        _name = "my.item"
        order_id = fields.Many2one("sale.order")
        shade = fields.Char()
    class Order(models.Model):
        _inherit = "sale.order"
        order_line = fields.One2many({}"order_id")
        x = fields.Char(compute="_compute_x")
        @api.depends("order_line.{}")
        def _compute_x(self): pass
    """
    screen = '<form><field name="order_line"><list><field name="{}"/></list></field></form>'
    access = {"security/ir.model.access.csv": HEADER + "a,a,model_my_item,,1,1,1,1\n"}

    def messages(folder: str, comodel: str, name: str) -> list[str]:
        files = {"models/a.py": code.format(comodel, name), "views/v.xml": odoo_file(view("v", screen.format(name)))}
        return found(check(odoo19, tmp_path / folder, {**files, **access}))

    assert messages("own", '"my.item", ', "shade") == []
    assert ["`description` of `my.item`" in m for m in messages("gone", '"my.item", ', "description")] == [True, True]
    # Nothing in the code tells which model it is.
    assert messages("unknown", "get_model(), ", "shade") == []


def test_field_that_only_changes_its_label_keeps_its_model(odoo19, tmp_path):
    code = '_inherit = "sale.order"\norder_line = fields.One2many(string="Items")\n'
    use = 'x = fields.Char(compute="_x")\n@api.depends("order_line.{}")\ndef _x(self): pass'
    assert found(check(odoo19, tmp_path / "ok", {"models/a.py": model(code + use.format("description"))})) == []
    [message] = found(check(odoo19, tmp_path / "bad", {"models/a.py": model(code + use.format("shade"))}))
    assert "`shade` of `sale.order.line`" in message


@pytest.mark.parametrize(
    ("inherit", "name", "wrong"),
    [
        ('["mail.thread"] + ["rating.mixin"]', "rating_count", 0),
        ("MIXINS", "rating_count", 0),
        ("[*MIXINS]", "rating_count", 0),
        ("('mail.thread', 'rating.mixin')", "rating_count", 0),
        ("MIXINS", "colour", 1),
        ("find_mixins()", "colour", 0),
        ('["mail.thread"] if NEW else ["no.such.mixin"]', "colour", 0),
    ],
)
def test_parents_that_are_not_written_as_a_plain_list(odoo19, tmp_path, inherit, name, wrong):
    code = "LABELS = {('a', 'b'): [1]}\nMIXINS = ['mail.thread', 'rating.mixin']\n" + computed(
        f'"{name}"', f'_name = "my.a"\n_inherit = {inherit}'
    )
    files = {"models/a.py": code, "security/ir.model.access.csv": HEADER + "a,a,model_my_a,,1,1,1,1\n"}
    report = check(odoo19, tmp_path, files, depends=["mail", "rating"])
    assert (len(found(report)), found(report, "warning")) == (wrong, [])


def test_models_that_are_made_in_a_loop(odoo19, tmp_path):
    code = """
    from odoo import fields, models
    for name in ("a", "b"):
        class Exported(models.Model):
            _name = "my." + name
    class Order(models.Model):
        _inherit = "sale.order"
        exported_id = fields.Many2one("my.b")
    """
    report = check(odoo19, tmp_path, {"models/a.py": code})
    assert found(report) == []
    assert "cannot tell which model the class `Exported` changes" in found(report, "warning")[0]


def test_class_that_does_not_say_which_model_it_changes(odoo19, tmp_path):
    files = {
        "models/a.py": model("_inherit = find_model()\ncolour = fields.Char()"),
        "models/b.py": computed('"colour"'),
    }
    report = check(odoo19, tmp_path, files)
    assert found(report) == []
    assert "cannot tell which model the class `Thing` changes" in found(report, "warning")[0]


def test_renamed_field_gets_the_new_name(odoo19, tmp_path):
    def files(name: str) -> dict[str, str]:
        related = f'taxes = fields.Many2many(related="order_line.{name}")'
        changes = order_form(
            f"<xpath expr=\"//field[@name='order_line']//field[@name='{name}']\"/>",
            f'<field name="{name}" position="after"/>',
            f"""<xpath expr="//field[@name='order_line']/*/field" position="attributes">
            <attribute name="invisible">not {name} and parent.name</attribute></xpath>""",
        )
        action = f"""<record id="lines" model="ir.actions.act_window"><field name="res_model">sale.order.line</field>
        <field name="domain">[('{name}', '=', False), ('order_id.create_uid', '=', uid)]</field></record>"""
        return {
            "models/sale.py": computed(f'"order_line.{name}"', f'_inherit = "sale.order"\n{related}'),
            "models/line.py": model(f'_inherit = "sale.order.line"\n_order = "{name}, id desc"'),
            "views/v.xml": odoo_file(changes, action),
        }

    messages = found(check(odoo19, tmp_path / "old", files("tax_id")))
    assert ["tax_ids" in m for m in messages] == [True] * 7
    assert found(check(odoo19, tmp_path / "new", files("tax_ids"))) == []


def test_fields_from_another_file_a_mixin_and_a_delegated_model_are_known(odoo19, tmp_path):
    files = {
        "models/a.py": model('_inherit = "sale.order"\ncrew: str = fields.Char()'),
        "models/b.py": computed('"crew", "message_ids.body", "partner_id.name", "partner_id.colour", "write_date"'),
        "models/base.py": model('_inherit = "base"\ncolour = fields.Char()', "AbstractModel"),
        "models/c.py": model('_inherit = "res.users"\n@api.constrains("name")\ndef _check(self): pass'),
        "models/d.py": model(
            '_name = "crew.member"\npartner_id = fields.Many2one("res.partner", delegate=True, required=True)\n'
            '@api.constrains("name")\ndef _check(self): pass'
        ),
        "data/cron.xml": odoo_file('<record id="job" model="ir.cron"><field name="name">Job</field></record>'),
    }
    assert found(check(odoo19, tmp_path, files)) == []


def test_dependency_of_a_method_that_computes_nothing_is_a_warning(odoo19, tmp_path):
    body = '_inherit = "sale.order"\n@api.depends("colour")\ndef _compute_old(self): pass'
    report = check(odoo19, tmp_path / "unused", {"models/a.py": model(body)})
    assert (len(found(report)), len(found(report, "warning"))) == (0, 1)


def test_only_the_upper_of_two_decorators_counts(odoo19, tmp_path):
    body = (
        '_inherit = "sale.order"\nx = fields.Char(compute="_x")\n@api.depends({})\n@api.depends({})\ndef _x(self): pass'
    )
    upper = check(odoo19, tmp_path / "upper", {"models/a.py": model(body.format('"colour"', '"name"'))})
    lower = check(odoo19, tmp_path / "lower", {"models/a.py": model(body.format('"name"', '"colour"'))})
    assert (len(found(upper)), found(lower)) == (1, [])


def test_value_that_create_takes_although_it_is_no_field(odoo19, tmp_path):
    values = "".join(f'<field name="{name}">1</field>' for name in ("prefix", "code", "nr"))
    record = f'<record id="a" model="sale_doc.document.type">{values}</record>'
    [message] = found(check(odoo19, tmp_path, {"data/a.xml": odoo_file(record)}))
    assert "`nr` of `sale_doc.document.type`" in message


def test_model_that_does_not_exist(odoo19, tmp_path):
    report = check(odoo19, tmp_path, {"models/a.py": model('_inherit = "sale.ordr"\nx = fields.Char()')})
    assert "`sale.ordr`: it does not exist in Odoo 19.0" in found(report)[0]


def test_model_that_is_not_installed(odoo19, tmp_path):
    files = {
        "models/a.py": model(
            '_inherit = "sale.order"\nlead_id = fields.Many2one("crm.lead")\nx = fields.Many2one("a.b")'
        ),
        "data/a.xml": odoo_file(
            '<record id="a" model="crm.lead"><field name="name">A</field><field name="gone">A</field></record>',
            '<record id="b" model="foo.bar"><field name="name">A</field></record>',
            '<function model="crm.lead" name="search"/>',
            '<record id="c" model="ir.actions.act_window"><field name="res_model">crm.lead</field></record>',
        ),
        "data/crm.lead.csv": "id,name\na,A\n",
    }
    messages = "\n".join(sorted(found(check(odoo19, tmp_path / "without", files))))
    assert messages.count("Add 'sale_crm' to 'depends'") == 4
    assert messages.count("does not exist in Odoo 19.0") == 2
    assert "The field `lead_id` points to the model `crm.lead`" in messages
    assert '`<record model="crm.lead">` (and 1 more in this file): it comes from' in messages
    assert '`<record model="foo.bar">`: it does not exist' in messages
    assert "Action `c` opens the model `crm.lead`" in messages
    assert "'data/crm.lead.csv' holds records of the model `crm.lead`" in messages
    del files["models/a.py"]
    [gone, unknown] = found(check(odoo19, tmp_path / "with", files, depends=["sale_crm"]))
    assert "`gone` of `crm.lead`" in gone + unknown and "foo.bar" in gone + unknown


# ---------------------------------------------------------------------------
# What the check cannot see
# ---------------------------------------------------------------------------

UNSURE = {
    "models/a.py": computed('"is_subscription"'),
    "models/b.py": model('_inherit = "helpdesk.ticket"\nx = fields.Char()'),
    "views/v.xml": odoo_file(
        order_form('<field name="is_subscription" position="after"><field name="recurring"/></field>'),
        view("t", '<field name="name" position="after"/>', model="helpdesk.ticket", inherit="helpdesk.ticket_form"),
        '<record id="helpdesk.ticket_form" model="ir.ui.view"><field name="priority">20</field></record>',
        '<record id="helpdesk.ticket_list" model="ir.ui.view"><field name="arch" type="xml"><list/></field></record>',
    ),
}


def test_enterprise_dependency_makes_missing_things_a_warning(tmp_path):
    db = make_snapshot(tmp_path, community_only=True)
    report = check(db, tmp_path, UNSURE, depends=["sale", "helpdesk"])
    assert found(report) == []
    assert report.unseen_modules == ["helpdesk"]
    messages = found(report, "warning")
    assert "not part of Odoo 19.0 Community" in messages[0]
    assert all("cannot see `helpdesk`" in m for m in messages[1:]), messages
    assert len(messages) == 7


def test_a_removed_field_that_enterprise_still_has(tmp_path):
    """The bar code module of Odoo Enterprise has `qty_done` on stock.move.line again, and nothing has `numbercall`."""
    db = make_snapshot(tmp_path, community_only=True)
    code = 'def a(self):\n    self.env["stock.move.line"].create({"qty_done": 1})'
    cron = '<record id="c" model="ir.cron"><field name="numbercall">-1</field></record>'
    files = {"models/a.py": model(f'_inherit = "sale.order"\n{code}'), "data/c.xml": odoo_file(cron)}
    for depends, severity in {("sale",): "critical", ("sale", "stock_barcode"): "warning"}.items():
        report = check(db, tmp_path / severity, files, depends=list(depends))
        assert {f.severity for f in report.findings if "qty_done" in f.message} == {severity}
        assert {f.severity for f in report.findings if "numbercall" in f.message} == {"critical"}


def test_community_snapshot_names_enterprise_when_no_dependency_explains_it(tmp_path):
    db = make_snapshot(tmp_path, community_only=True)
    messages = found(check(db, tmp_path, {"models/a.py": UNSURE["models/a.py"]}))
    assert "does not exist in Odoo 19.0 Community" in messages[0]
    assert "If Odoo Enterprise adds it" in messages[0]


def test_other_custom_module_in_the_same_folder_is_read(odoo19, tmp_path):
    write_module(
        tmp_path / "addons",
        "crew",
        {
            "models/a.py": model('_inherit = "sale.order"\ncrew_id = fields.Many2one("res.partner")'),
            "views/v.xml": odoo_file(order_form('<header position="after"><page name="crew"/></header>')),
            "security/g.xml": odoo_file('<record id="group_crew" model="res.groups"/>'),
        },
        depends=["sale"],
        data=["views/v.xml", "security/g.xml"],
    )
    files = {
        "models/a.py": computed('"crew_id.name"'),
        "views/v.xml": odoo_file(order_form('<page name="crew" position="inside"><field name="crew_id"/></page>')),
        "security/ir.model.access.csv": HEADER + "a,a,sale.model_sale_order,crew.group_crew,1,1,1,1\n",
    }
    report = check(odoo19, tmp_path, files, depends=["crew"])
    assert report.findings == []


def test_custom_module_beside_this_one_that_depends_forgets(odoo19, tmp_path):
    write_module(
        tmp_path / "addons",
        "crew",
        {
            "models/a.py": """
            from odoo import fields, models
            class Order(models.Model):
                _inherit = "sale.order"
                crew_id = fields.Many2one("crew.crew")
            class Crew(models.Model):
                _name = "crew.crew"
                name = fields.Char()
            """,
            "views/v.xml": odoo_file(order_form('<header position="after"><page name="crew"/></header>')),
            "security/g.xml": odoo_file('<record id="group_crew" model="res.groups"/>'),
        },
        depends=["sale"],
        data=["views/v.xml", "security/g.xml"],
    )
    files = {
        "models/a.py": computed('"crew_id.name"'),
        "models/b.py": model('_inherit = "crew.crew"\ncolour = fields.Char()'),
        "views/v.xml": odoo_file(
            order_form('<page name="crew" position="inside"><field name="name"/></page>'),
            view("more", '<page name="crew" position="after"/>', inherit="crew.form"),
        ),
        "security/ir.model.access.csv": HEADER + "a,a,sale.model_sale_order,crew.group_crew,1,1,1,1\n",
    }
    messages = found(check(odoo19, tmp_path, files))
    assert len(messages) == 5
    assert all("comes from the module `crew` in the same folder" in m for m in messages), messages
    assert all("Add 'crew' to 'depends'" in m for m in messages)


def test_custom_module_beside_this_one_that_is_the_right_one_to_add(odoo19, tmp_path):
    field = '_inherit = "sale.order"\ncrew = fields.Char({})'
    addons = tmp_path / "addons"
    write_module(addons, "crew", {"models/a.py": model(field.format(""))}, depends=["sale"])
    write_module(addons, "arrival", {"models/a.py": model(field.format('string="Crew"'))}, depends=["crew"])
    files = {"models/a.py": computed('"crew"')}
    assert "Add 'crew' to 'depends'" in found(check(odoo19, tmp_path, files))[0]

    # A module that needs this one cannot be a dependency of it.
    write_module(
        addons, "extra", {"models/a.py": model('_inherit = "sale.order"\nlate = fields.Char()')}, depends=["mine"]
    )
    [message] = found(check(odoo19, tmp_path, {"models/a.py": computed('"late"')}, name="mine"))
    assert "`extra` in the same folder, which needs this one" in message


def test_what_was_made_in_the_database_is_never_an_error(odoo19, tmp_path):
    files = {
        "views/v.xml": odoo_file(
            order_form('<field name="x_studio_colour" position="after"><field name="x_studio_size"/></field>'),
            view(
                "more", '<field name="name" position="after"/>', inherit="studio_customization.odoo_studio_sale_ord_1"
            ),
        ),
        "security/ir.model.access.csv": HEADER + "a,a,sale.model_sale_order,studio_customization.group_a,1,1,1,1\n",
    }
    report = check(odoo19, tmp_path, files)
    assert found(report) == []
    messages = found(report, "warning")
    assert len(messages) == 3
    assert all("Studio" in message for message in messages)


ENCRYPTED = "from pyarmor_runtime import __pyarmor__\n__pyarmor__(__name__, __file__, b'PY0046')\n"


@pytest.mark.parametrize(
    ("file", "content"),
    [("pay.py", ENCRYPTED), ("pay.py", "class Order(models.Model:\n"), ("pay.cpython-312-x86_64-linux-gnu.so", "")],
)
def test_code_that_cannot_be_read_can_define_anything(odoo19, tmp_path, file, content):
    change = order_form('<field name="partner_id" position="after"><field name="pay_key"/></field>')
    files = {"__init__.py": "from . import models\n", "views/v.xml": odoo_file(change)}
    pay = write_module(tmp_path / "addons", "pay", files, depends=["sale"], data=["views/v.xml"])
    (pay / "models").mkdir()
    (pay / "models" / "__init__.py").write_text("from . import pay\n", encoding="utf-8")
    (pay / "models" / file).write_text(content, encoding="utf-8")
    report = check_custom_module(pay, odoo19)
    assert not [message for message in found(report) if "syntax error" not in message]
    assert f"`pay_key` of `sale.order`: it was not found in Odoo 19.0. This check cannot read models/{file}" in "".join(
        found(report, "warning")
    )

    files = {
        "models/a.py": computed('"pay_key"'),
        "models/b.py": model('_inherit = "pay.token"\nx = fields.Char()'),
        "views/v.xml": odoo_file(
            view("t", '<field name="name" position="after"/>', model="pay.token", inherit="pay.token_form")
        ),
        "security/ir.model.access.csv": HEADER + "a,a,sale.model_sale_order,pay.group_pay,1,1,1,1\n",
    }
    report = check(odoo19, tmp_path, files, depends=["pay"])
    assert found(report) == []
    assert report.unreadable_files == {"pay": [f"models/{file}"]}
    assert len(found(report, "warning")) == 4


# ---------------------------------------------------------------------------
# What changed between Odoo versions
# ---------------------------------------------------------------------------

OLD_CODE = """
from odoo import models
from odoo.osv import expression
class Thing(models.Model):
    _inherit = "sale.order"
    _sql_constraints = [("name_uniq", "unique(name)", "Twice")]
"""


@pytest.mark.parametrize(
    ("version", "critical", "warnings"),
    [
        ("17.0", [], []),
        ("18.0", [], []),
        ("19.0", ["_sql_constraints"], ["osv"]),
        ("20.0", ["osv", "_sql_constraints"], []),
    ],
)
def test_osv_and_sql_constraints_follow_the_version(tmp_path, version, critical, warnings):
    report = check(make_snapshot(tmp_path, version), tmp_path, {"models/a.py": OLD_CODE})
    for words, messages in ((critical, found(report)), (warnings, found(report, "warning"))):
        assert len(words) == len(messages), messages
        assert all(word in message for word, message in zip(words, messages))
    if version == "19.0":
        assert "the constraint is not created" in found(report)[0]


# Code that one version still takes and a later one does not, by the fact in the change lists it belongs to.
OLD_FORMS = {
    "orm_osv_removed_20": {"models/a.py": "from odoo.osv import expression\n"},
    "orm_read_group_20": {"models/a.py": model("def go(self): return self.read_group([], [], ['name'])")},
    "orm_models_constraint_19": {"models/a.py": OLD_CODE},
    "ctrl_jsonrpc_19": {
        "controllers/a.py": "from odoo import http\nclass A(http.Controller):\n    @http.route('/a', type='json')\n    def a(self): pass\n"
    },
    "views_list_not_tree_18": {"views/v.xml": odoo_file(view("v", '<tree><field name="name"/></tree>'))},
    "views_inline_modifiers_17": {
        "views/v.xml": odoo_file(
            order_form('<sheet position="attributes"><attribute name="attrs">{}</attribute></sheet>')
        )
    },
    "views_kanban_card_19": {"views/v.xml": odoo_file(view("v", '<kanban><t t-name="kanban-box"/></kanban>'))},
    "sec_ir_access_20": {"security/ir.model.access.csv": "id,name,model_id/id,group_id/id\n"},
    "owl_patch_two_args": {"static/src/a.js": 'patch(Form.prototype, "my_module.form", {});'},
    "owl_field_registry_descriptor": {"static/src/a.js": 'registry.category("fields").add("x", MyField);'},
    "owl_version_3_20": {"static/src/a.js": 'import { useState } from "@odoo/owl";'},
    "owl_rpc_user_18": {"static/src/a.js": 'this.rpc = useService("rpc");'},
    "orm_api_returns_19": {"models/a.py": model('_inherit = "sale.order"\n@api.returns("self")\ndef a(self): pass')},
    "orm_removed_methods_20": {"models/a.py": model('_inherit = "sale.order"\ndef a(self): self.toggle_active()')},
}


@pytest.mark.parametrize("version", ["16.0", "17.0", "18.0", "19.0", "20.0"])
def test_old_forms_are_reported_from_the_version_and_with_the_words_of_the_guide(tmp_path, version):
    db = make_snapshot(tmp_path, version)
    for fact, files in OLD_FORMS.items():
        [advice] = [rule.do for rule in GOTCHA_RULES if rule.id == fact]
        told = [f for f in check(db, tmp_path / fact, files).findings if advice in f.fix]
        assert len(told) == (changed_by(fact, float(version)) is not None), fact


def test_a_renamed_module_in_depends(odoo19, tmp_path):
    report = check(odoo19, tmp_path, {}, depends=["membership", "website_jitsi"])
    assert "membership' in 'depends' is part of partnership since 19.0" in "".join(found(report))
    assert "website_jitsi' in 'depends' is gone since 19.0" in "".join(found(report, "warning"))


def test_a_method_of_the_module_and_a_comment_are_no_old_form(tmp_path):
    code = """_inherit = "sale.order"
def toggle_active(self):
    \"\"\"Instead of the check_access_rights() that Odoo had.\"\"\"
    self.message = "check_access_rights is gone"  # and so is self.name_get()
def a(self): self.toggle_active()"""
    assert found(check(make_snapshot(tmp_path, "20.0"), tmp_path, {"models/a.py": model(code)})) == []


ONE_RECORD = "def create(self, vals): return super().create({**vals, 'name': vals['name'].strip()})"
ANY_NUMBER = "def create(self, vals): return super().create(vals)"


@pytest.mark.parametrize(
    ("version", "method", "severities"),
    [
        ("16.0", ANY_NUMBER, ["critical"]),
        ("17.0", ANY_NUMBER, ["warning"]),
        ("17.0", ONE_RECORD, ["critical"]),
        ("18.0", f"@api.model\n{ONE_RECORD}", ["warning"]),
        ("19.0", f"@api.model\n{ONE_RECORD}", ["critical"]),
        ("19.0", f"@api.model\n{ANY_NUMBER}", []),
    ],
)
def test_create_without_the_right_decorator(tmp_path, version, method, severities):
    files = {"models/a.py": model(f'_inherit = "sale.order"\n{method}')}
    report = check(make_snapshot(tmp_path, version), tmp_path, files)
    assert [f.severity for f in report.findings] == severities


@pytest.mark.parametrize(("version", "severity"), [("18.0", "warning"), ("19.0", "critical")])
def test_old_kanban_template(tmp_path, version, severity):
    kanban = '<kanban><templates><t t-name="kanban-box"><field name="name"/></t></templates></kanban>'
    report = check(make_snapshot(tmp_path, version), tmp_path, {"views/v.xml": odoo_file(view("k", kanban))})
    assert [f.severity for f in report.findings] == [severity]


@pytest.mark.parametrize(("version", "severity"), [("16.0", "warning"), ("17.0", "critical")])
def test_broken_client_template(tmp_path, version, severity):
    files = {"static/src/x.xml": '<templates><t t-name="x"></templates>'}
    report = check(make_snapshot(tmp_path, version), tmp_path, files, data=[])
    assert [f.severity for f in report.findings] == [severity]


def test_old_syntax_is_found_in_every_change_of_a_view(odoo19, tmp_path):
    change = order_form(
        '<header position="after"><field name="name"/></header>',
        '<group position="inside"><field name="name" attrs="{}"/></group>',
        '<field name="name" position="attributes"><attribute name="states">draft</attribute></field>',
        '<field name="name" position="after"><field name="partner_id" states=""/></field>',
        '<header position="after"><field name="order_line"><tree><field name="tax_ids"/></tree></field></header>',
    )
    messages = found(check(odoo19, tmp_path, {"views/v.xml": odoo_file(change)}))
    assert ["`attrs` or `states`" in m or "`<tree>`" in m for m in messages] == [True, True]


def test_group_field_was_renamed_on_every_model(odoo19, tmp_path):
    records = [
        f'<record id="r{i}" model="{name}"><field name="groups_id" eval="[]"/></record>'
        for i, name in enumerate(
            ["ir.ui.menu", "ir.actions.act_window", "ir.actions.server", "ir.ui.view", "ir.actions.report"]
        )
    ]
    messages = found(check(odoo19, tmp_path, {"views/v.xml": odoo_file(*records)}))
    assert ["`group_ids`" in m for m in messages] == [True] * 5


USERS = """
from odoo import fields, models
class Doc(models.Model):
    _inherit = "sale.order"
    boss_id = fields.Many2one("res.users", domain=[("groups_id", "!=", False)])
    group_ids = fields.Many2many("res.groups", "my_doc_groups_rel", "doc_id", "groups_id")
    def users(self, someone, values):
        self.env["res.users"].sudo().search([("name", "=", "A"), ("groups_id", "in", self.group_ids.ids)])
        self.env["res.users"].create([{"name": "A", "groups_id": []}])
        self.env.user.write({"groups_id": []})
        for user in self.boss_id:
            print(user.groups_id)
        self.mapped("boss_id.groups_id")
        self.env.user.group_ids = []
        someone.write({"groups_id": []})
        return values.get("name") or values["groups_id"]
"""


def test_old_name_of_the_groups_of_a_user_in_code(odoo19, tmp_path):
    report = check(odoo19, tmp_path / "used", {"models/a.py": USERS})
    messages = found(report)
    assert [message.split(":")[1] for message in messages] == ["5", "8", "9", "10", "12", "13"]
    assert all("`groups_id` of `res.users`" in m and "Use `group_ids`" in m for m in messages)
    assert [message.split(":")[1] for message in found(report, "warning")] == ["15", "16"]

    # A model can have a field of that name itself.
    own = '_inherit = "sale.order"\ngroups_id = fields.Many2many("res.groups")\ndef a(self, doc): return doc.groups_id'
    assert check(odoo19, tmp_path / "own", {"models/a.py": model(own)}).findings == []


def test_record_sets_a_field_that_does_not_exist(odoo19, tmp_path):
    record = '<record id="p" model="res.partner"><field name="name">A</field><field name="nickname">B</field></record>'
    [message] = found(check(odoo19, tmp_path, {"data/p.xml": odoo_file(record)}))
    assert "`nickname` of `res.partner`" in message


# ---------------------------------------------------------------------------
# Manifest and access rights
# ---------------------------------------------------------------------------


def test_files_that_the_manifest_forgets(odoo19, tmp_path):
    files = {
        "models/a.py": model('_name = "my.thing"'),
        "views/v.xml": odoo_file(view("s", '<search><field name="nothing"/></search>', model="my.thing")),
        "security/ir.model.access.csv": HEADER + "a,a,model_my_thing,,1,1,1,1\n",
        "views/empty.xml": "",
        "static/src/x.xml": "<templates/>",
        "data/account/template/res.partner-xx.csv": "id,name\n",
    }
    report = check(odoo19, tmp_path, files, data=[])
    assert ["Add 'security/ir.model.access.csv' to 'data'" in m for m in found(report)] == [True]
    warnings = found(report, "warning")
    for text in ("'views/v.xml' is not listed", "`my.thing` has no access rule", "XML syntax error", "`nothing`"):
        assert text in "".join(warnings)
    assert len(warnings) == 4


def test_xml_file_in_the_static_folder(odoo19, tmp_path):
    record = '<record id="p" model="res.partner"><field name="{}">A</field></record>'
    files = {"static/shapes/a.xml": odoo_file(record.format("name"))}
    assert check(odoo19, tmp_path / "data", files).findings == []
    files = {"static/shapes/a.xml": odoo_file(record.format("nickname"))}
    assert "`nickname` of `res.partner`" in found(check(odoo19, tmp_path / "checked", files))[0]
    [message] = found(check(odoo19, tmp_path / "templates", {"static/src/a.xml": "<templates/>"}))
    assert "List it in 'assets' instead" in message


def test_only_files_that_odoo_runs_are_migration_scripts(odoo19, tmp_path):
    files = {
        "migrations/__init__.py": "",
        "migrations/19.0.1.0/__init__.py": "",
        "migrations/19.0.1.0/tools.py": "def rename(cr): pass\n",
        "migrations/19.0.1.0/pre-names.py": "def migrate(cr, version): pass\n",
        "migrations/19.0.1.0/end-clean.py": "from odoo.addons.my_module.tools import clean as migrate\n",
    }
    assert check(odoo19, tmp_path / "good", files).findings == []
    files["upgrades/19.0.1.1/post-names.py"] = "def upgrade(cr, version): pass\n"
    [message] = found(check(odoo19, tmp_path / "bad", files))
    assert "upgrades/19.0.1.1/post-names.py:1: Migration script missing" in message


def test_access_rows_of_wizards_and_names_with_an_underscore(odoo19, tmp_path):
    files = {
        "models/a.py": model('_name = "library_book.loan"'),
        "models/b.py": model('_name = "my.wizard"', "TransientModel"),
        "models/c.py": model('_name = "my.mixin"', "AbstractModel"),
        "models/d.py": 'from .c import Thing\nclass More(Thing):\n    _name = "my.other.mixin"\n',
        "security/ir.model.access.csv": HEADER + "a,a,model_library_book_loan,base.group_user,1,1,1,1\n",
    }
    report = check(odoo19, tmp_path, files)
    assert found(report) == []
    [message] = found(report, "warning")
    assert "`my.wizard` has no access rule" in message


def test_access_file_before_the_groups_it_uses(odoo19, tmp_path):
    group = '<record id="group_{0}" model="res.groups"><field name="name">{0}</field></record>'
    files = {
        "security/ir.model.access.csv": HEADER + "a,a,sale.model_sale_order,base.group_user,1,1,1,1\n",
        "security/groups.xml": odoo_file(group.format("boss")),
    }
    assert found(check(odoo19, tmp_path / "unused", files)) == []
    files["security/ir.model.access.csv"] += "b,b,sale.model_sale_order,group_boss,1,1,1,1\n"
    [message] = found(check(odoo19, tmp_path / "used", files))
    assert "`my_module.group_boss`" in message
    assert "List 'security/groups.xml' before 'security/ir.model.access.csv'" in message
    files = dict(reversed(files.items()))
    assert found(check(odoo19, tmp_path / "ordered", files)) == []

    del files["security/groups.xml"]
    files = {"security/res.groups.csv": "id,name\ngroup_boss,Boss\n", **files}
    assert found(check(odoo19, tmp_path / "csv", files)) == []


def test_access_file_that_uses_a_group_which_the_module_only_changes(odoo19, tmp_path):
    files = {
        "security/ir.model.access.csv": HEADER + "a,a,sale.model_sale_order,base.group_user,1,1,1,1\n",
        "security/groups.xml": odoo_file(
            '<record id="base.group_user" model="res.groups"><field name="name">A</field></record>'
        ),
    }
    assert check(odoo19, tmp_path, files).findings == []


def test_only_files_that_odoo_needs_must_be_imported(odoo19, tmp_path):
    files = {
        "models/sale.py": model('_inherit = "sale.order"\nx = fields.Char()'),
        "models/helper.py": "def helper(): return 1\nclass Table: pass\n",
        "models/forgotten.py": model('_inherit = "sale.order"\ny = fields.Char()'),
        "controllers/__init__.py": "",
        "controllers/shop.py": "class Shop(Portal):\n    @http.route()\n    def shop(self): pass\n",
        "scripts/fill.py": model('_inherit = "not.there"\nz = fields.Char()'),
    }
    path = write_module(tmp_path, "my_module", files, depends=["sale"])
    (path / "models" / "__init__.py").write_text("from .sale import Thing\n", encoding="utf-8")
    messages = found(check_custom_module(path, odoo19))
    assert len(messages) == 3
    assert "models/__init__.py does not import: forgotten." in messages[0] + messages[1] + messages[2]
    assert "does not import 'controllers'" in "".join(messages)
    assert "controllers/__init__.py does not import: shop." in "".join(messages)


def test_module_with_only_data_needs_no_python(odoo19, tmp_path):
    path = write_module(tmp_path, "my_module", {"data/a.xml": "<odoo/>"}, depends=["sale"], data=["data/a.xml"])
    (path / "__init__.py").unlink()
    assert check_custom_module(path, odoo19).findings == []


def test_wizard_path_ends_at_the_first_normal_model(odoo19, tmp_path):
    start = '_name = "my.wizard"\norder_id = fields.Many2one("sale.order")'
    files = {
        "models/a.py": computed('"order_id.nothing", "wrong_id"', start, "TransientModel"),
        "security/ir.model.access.csv": HEADER + "a,a,model_my_wizard,,1,1,1,1\n",
    }
    [message] = found(check(odoo19, tmp_path, files))
    assert "`wrong_id` of `my.wizard`" in message


def test_older_data_never_makes_a_missing_name_an_error(tmp_path):
    db = make_snapshot(tmp_path)
    db.close()
    make_revision_1(db.path)
    db = V4SnapshotDB(db.path)
    files = {
        "models/a.py": computed('"colour", "order_line.tax_id", "opportunity_id"'),
        "views/v.xml": odoo_file(
            order_form('<field name="colour" position="after"/>', '<field name="opportunity_id" position="after"/>'),
            '<template id="t" inherit_id="website.thanks_ir_ui_view"><p position="after"/></template>',
        ),
    }
    report = check(db, tmp_path, files, depends=["sale", "website"])
    assert ["tax_ids" in m for m in found(report)] == [True]  # known for certain, whatever the data says
    assert ["older edition" in m for m in found(report, "warning")] == [True] * 5
