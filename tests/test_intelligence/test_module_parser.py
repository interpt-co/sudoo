"""Tests for intelligence module parser."""

import pytest


@pytest.fixture
def sample_module(temp_dir):
    """Create a sample Odoo module for testing."""
    module_path = temp_dir / "test_module"
    module_path.mkdir()

    # __manifest__.py
    (module_path / "__manifest__.py").write_text("""{
    "name": "Test Module",
    "version": "17.0.1.0.0",
    "depends": ["base", "sale"],
    "data": [
        "security/ir.model.access.csv",
        "views/test_model_views.xml",
    ],
    "installable": True,
    "license": "LGPL-3",
    "summary": "A test module",
    "author": "Sudoo",
}
""")

    # __init__.py
    (module_path / "__init__.py").write_text("from . import models\n")

    # models/
    models_dir = module_path / "models"
    models_dir.mkdir()
    (models_dir / "__init__.py").write_text("from . import test_model\n")
    (models_dir / "test_model.py").write_text("""from odoo import api, fields, models


class TestModel(models.Model):
    _name = "test.model"
    _description = "Test Model"

    name = fields.Char(string="Name", required=True)
    value = fields.Integer("Value")
    partner_id = fields.Many2one("res.partner", string="Partner")
    active = fields.Boolean(default=True)
    state = fields.Selection([
        ("draft", "Draft"),
        ("done", "Done"),
    ], default="draft")

    def action_confirm(self):
        self.write({"state": "done"})
""")

    # views/
    views_dir = module_path / "views"
    views_dir.mkdir()
    (views_dir / "test_model_views.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="view_test_model_form" model="ir.ui.view">
        <field name="name">test.model.form</field>
        <field name="model">test.model</field>
        <field name="arch" type="xml">
            <form>
                <sheet>
                    <group>
                        <field name="name"/>
                        <field name="value"/>
                        <field name="partner_id"/>
                    </group>
                </sheet>
            </form>
        </field>
    </record>

    <record id="view_test_model_tree" model="ir.ui.view">
        <field name="name">test.model.tree</field>
        <field name="model">test.model</field>
        <field name="arch" type="xml">
            <tree>
                <field name="name"/>
                <field name="value"/>
                <field name="state"/>
            </tree>
        </field>
    </record>
</odoo>
""")

    # security/
    security_dir = module_path / "security"
    security_dir.mkdir()
    (security_dir / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
        "access_test_model_user,Test Model User,model_test_model,base.group_user,1,1,1,0\n"
    )

    return module_path


class TestParseManifest:
    def test_parse_manifest(self, sample_module):
        from sudoo.intelligence.module_parser import parse_manifest

        manifest = parse_manifest(sample_module)
        assert manifest.name == "Test Module"
        assert manifest.version == "17.0.1.0.0"
        assert manifest.depends == ["base", "sale"]
        assert manifest.installable is True
        assert manifest.license == "LGPL-3"
        assert manifest.summary == "A test module"
        assert manifest.author == "Sudoo"

    def test_parse_manifest_missing(self, temp_dir):
        from sudoo.exceptions import SudooError
        from sudoo.intelligence.module_parser import parse_manifest

        empty_dir = temp_dir / "empty"
        empty_dir.mkdir()
        with pytest.raises(SudooError, match="No manifest found"):
            parse_manifest(empty_dir)


class TestParseModels:
    def test_parse_models(self, sample_module):
        from sudoo.intelligence.module_parser import parse_models

        models = parse_models(sample_module)
        assert "test.model" in models

        model = models["test.model"]
        assert model.name == "test.model"
        assert model.description == "Test Model"
        assert "name" in model.fields
        assert model.fields["name"].field_type == "Char"
        assert model.fields["name"].required is True
        assert model.fields["partner_id"].field_type == "Many2one"
        assert model.fields["partner_id"].comodel_name == "res.partner"
        assert "action_confirm" in model.methods

    def test_parse_models_no_models_dir(self, temp_dir):
        from sudoo.intelligence.module_parser import parse_models

        empty_dir = temp_dir / "no_models"
        empty_dir.mkdir()
        assert parse_models(empty_dir) == {}


class TestParseViews:
    def test_parse_views(self, sample_module):
        from sudoo.intelligence.module_parser import parse_views

        views = parse_views(sample_module)
        assert len(views) == 2

        form_view = next(v for v in views if "form" in v.xml_id)
        assert form_view.model == "test.model"
        assert form_view.view_type == "form"

        tree_view = next(v for v in views if "tree" in v.xml_id)
        assert tree_view.model == "test.model"
        assert tree_view.view_type == "tree"


class TestParseModule:
    def test_parse_module(self, sample_module):
        from sudoo.intelligence.module_parser import parse_module

        info = parse_module(sample_module)
        assert info.name == "test_module"
        assert info.manifest.name == "Test Module"
        assert "test.model" in info.models
        assert len(info.views) == 2


def test_reads_a_module_on_python_3_14(tmp_path):
    """Python 3.14 has no ast.Str any more. Python 3.12 and 3.13 only warn when it is used."""
    import warnings

    from sudoo.intelligence.v4_indexer import build_v4_snapshot
    from sudoo.intelligence.v4_store import V4SnapshotDB

    module = tmp_path / "19.0" / "odoo" / "addons" / "shop"
    (module / "models").mkdir(parents=True)
    (module / "__manifest__.py").write_text("{'name': 'Shop', 'depends': ['base'], 'auto_install': True}")
    (module / "models" / "order.py").write_text(
        "from odoo import api, fields, http, models\n"
        "class Order(models.Model):\n"
        "    _name = 'shop.order'\n"
        "    _inherits = {'res.partner': 'partner_id'}\n"
        "    state = fields.Selection([('a', 'A')], 'State', required=True)\n"
        "    partner_id = fields.Many2one('res.partner', store=False)\n"
        "    @api.depends('state')\n"
        "    def _compute(self, given='x'): ...\n"
        "class Shop(http.Controller):\n"
        "    @http.route(['/shop'], auth='public', website=True, methods=['GET'], csrf=False)\n"
        "    def shop(self): ...\n"
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        build_v4_snapshot(tmp_path / "19.0", "19.0", tmp_path / "19.0.sqlite")
    db = V4SnapshotDB(tmp_path / "19.0.sqlite")
    assert db.get_model("shop.order")["fields"]["partner_id"]["comodel_name"] == "res.partner"
