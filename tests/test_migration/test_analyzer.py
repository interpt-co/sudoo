"""Tests for migration analyzer."""

import pytest

from sudoo.migration.analyzer import MigrationAnalyzer
from sudoo.migration.script_generator import ScriptGenerator


@pytest.fixture
def sample_module_for_migration(temp_dir):
    """Create a sample module that has migration-relevant code."""
    module_path = temp_dir / "sale_custom"
    module_path.mkdir()

    (module_path / "__manifest__.py").write_text("""{
    "name": "Sale Custom",
    "version": "17.0.1.0.0",
    "depends": ["sale"],
    "data": ["views/sale_views.xml"],
    "installable": True,
    "license": "LGPL-3",
}
""")
    (module_path / "__init__.py").write_text("from . import models\n")

    models_dir = module_path / "models"
    models_dir.mkdir()
    (models_dir / "__init__.py").write_text("from . import sale_order\n")
    (models_dir / "sale_order.py").write_text("""from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    custom_field = fields.Char("Custom")
""")

    views_dir = module_path / "views"
    views_dir.mkdir()
    (views_dir / "sale_views.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="view_sale_custom_tree" model="ir.ui.view">
        <field name="name">sale.custom.tree</field>
        <field name="model">sale.order</field>
        <field name="arch" type="xml">
            <tree>
                <field name="name"/>
                <field name="custom_field"/>
            </tree>
        </field>
    </record>
</odoo>
""")

    security_dir = module_path / "security"
    security_dir.mkdir()
    (security_dir / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
    )

    return module_path


def test_manifest_version(sample_module_for_migration):
    report = MigrationAnalyzer().analyze(sample_module_for_migration, "17.0", "18.0")
    [impact] = [i for i in report.impacts if i.category == "manifest"]
    assert "18.0" in impact.description


@pytest.mark.parametrize(
    ("old", "new", "told"),
    [
        ("16.0", "17.0", {"attrs and states are gone": 5}),
        ("17.0", "18.0", {"instead of <tree>": 5}),
        ("18.0", "19.0", {"forbids expand and string": 10}),
        ("16.0", "19.0", {"attrs and states are gone": 5, "instead of <tree>": 5, "forbids expand and string": 10}),
    ],
)
def test_a_view_is_only_asked_to_change_what_the_new_version_refuses(sample_module_for_migration, old, new, told):
    (sample_module_for_migration / "views" / "sale_views.xml").write_text("""<odoo>
    <record id="view_tree" model="ir.ui.view">
        <field name="model">sale.order</field>
        <field name="arch" type="xml">
            <tree decoration-bf="amount_total"><field name="name" attrs="{'invisible': [('state', '=', 'done')]}"/></tree>
        </field>
    </record>
    <record id="view_search" model="ir.ui.view">
        <field name="model">sale.order</field>
        <field name="arch" type="xml"><search><group expand="0" string="Group By"/></search></field>
    </record>
</odoo>""")
    impacts = MigrationAnalyzer().analyze(sample_module_for_migration, old, new).impacts
    in_the_view = [i for i in impacts if i.file == "views/sale_views.xml"]
    assert {text: i.line for text in told for i in in_the_view if text in i.description} == told
    assert len(in_the_view) == len(told)


def _module(folder, files, depends=("stock",)):
    manifest = {
        "name": "Mod",
        "version": "18.0.1.0.0",
        "depends": list(depends),
        "data": [f for f in files if "." in f],
    }
    for path, text in {"__manifest__.py": repr(manifest), "__init__.py": "from . import models\n", **files}.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    return folder


def test_the_plan_names_what_stops_a_module_in_20(tmp_path):
    files = {
        "models/__init__.py": """
from odoo import api, models, registry
class Doc(models.Model):
    _name = "doc"
    # check_access_rule is only a comment
    @api.returns("self")
    def copy(self, default=None):
        self.check_access_rights("write")
        self.env.registry.clear_cache()
""",
        "security/ir.model.access.csv": "id,name,model_id:id,group_id:id,perm_read\n",
        "static/src/doc.js": 'import publicWidget from "@web/legacy/js/public/public_widget";\n',
    }
    report = MigrationAnalyzer().analyze(_module(tmp_path, files, depends=["membership", "sale"]), "18.0", "20.0")
    found = {(i.file, i.line, i.fix_description.split("`")[1]) for i in report.impacts if i.severity == "high"}
    assert found == {
        ("__manifest__.py", 1, "partnership"),
        ("__manifest__.py", 1, "security/ir.access.csv"),
        ("models/__init__.py", 2, "Registry"),
        ("models/__init__.py", 6, "@api.returns(...)"),
        ("models/__init__.py", 8, "check_access()"),
        ("models/__init__.py", 9, "@ormcache"),
        ("static/src/doc.js", 1, "Interaction"),
    }


def test_names_that_only_look_like_a_renamed_field_are_left_alone(tmp_path):
    """stock.move lost `name` and res.partner lost `title`, and neither is what this module uses."""
    files = {
        "models/move.py": """
from odoo import fields, models
class Move(models.Model):
    _inherit = "stock.move"
    x_product_name = fields.Char(related="product_id.name")
""",
        "views/partner.xml": """<odoo><record id="v" model="ir.ui.view">
<field name="name">contact</field><field name="model">res.partner</field>
<field name="arch" type="xml">
    <xpath expr="//div[hasclass('oe_title')]" position="after"><field name="ref"/></xpath>
    <xpath expr="//field[@name='child_ids']/list" position="inside"><field name="title"/></xpath>
</field></record></odoo>""",
    }
    report = MigrationAnalyzer().analyze(_module(tmp_path, files), "18.0", "19.0")
    assert [i.category for i in report.impacts] == ["manifest"]

    renamed = files["models/move.py"].replace("product_id.name", "name")
    shown = files["views/partner.xml"].replace('"ref"', '"title"')
    module = _module(tmp_path, {"models/move.py": renamed, "views/partner.xml": shown})
    report = MigrationAnalyzer().analyze(module, "18.0", "19.0")
    assert {(i.file, i.line) for i in report.impacts if i.severity == "high"} == {
        ("models/move.py", 0),
        ("views/partner.xml", 4),
    }
    assert not any("ALTER TABLE" in text for text in ScriptGenerator().generate(report, dry_run=True).values())
