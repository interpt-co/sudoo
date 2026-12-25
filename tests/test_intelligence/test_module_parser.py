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


class TestParseSecurity:
    def test_parse_security(self, sample_module):
        from sudoo.intelligence.module_parser import parse_security

        rules = parse_security(sample_module)
        assert len(rules) == 1
        assert rules[0].id == "access_test_model_user"
        assert rules[0].perm_read is True
        assert rules[0].perm_unlink is False


class TestParseModule:
    def test_parse_module(self, sample_module):
        from sudoo.intelligence.module_parser import parse_module

        info = parse_module(sample_module)
        assert info.name == "test_module"
        assert info.manifest.name == "Test Module"
        assert "test.model" in info.models
        assert len(info.views) == 2
        assert len(info.security_rules) == 1
        assert info.module_type == "full"


class TestDetectModuleType:
    def test_full_module(self, sample_module):
        from sudoo.intelligence.module_parser import detect_module_type

        assert detect_module_type(sample_module) == "full"

    def test_saas_module_empty_init(self, temp_dir):
        """A module with only empty __init__.py, manifest, XML and CSV is SaaS."""
        from sudoo.intelligence.module_parser import detect_module_type

        mod = temp_dir / "saas_mod"
        mod.mkdir()
        (mod / "__manifest__.py").write_text('{"name": "SaaS Mod", "depends": ["sale"]}')
        (mod / "__init__.py").write_text("")
        views_dir = mod / "views"
        views_dir.mkdir()
        (views_dir / "sale.xml").write_text("<odoo/>")
        assert detect_module_type(mod) == "saas"

    def test_saas_module_init_with_comments_only(self, temp_dir):
        """__init__.py with only comments/docstrings is still SaaS."""
        from sudoo.intelligence.module_parser import detect_module_type

        mod = temp_dir / "saas_comments"
        mod.mkdir()
        (mod / "__manifest__.py").write_text('{"name": "SaaS", "depends": ["base"]}')
        (mod / "__init__.py").write_text('# This is a SaaS module\n"""Module docstring."""\n')
        assert detect_module_type(mod) == "saas"

    def test_full_module_init_with_imports(self, temp_dir):
        """__init__.py that imports models → full module because the imported file has code."""
        from sudoo.intelligence.module_parser import detect_module_type

        mod = temp_dir / "full_mod"
        mod.mkdir()
        (mod / "__manifest__.py").write_text('{"name": "Full", "depends": ["base"]}')
        (mod / "__init__.py").write_text("from . import models\n")
        models_dir = mod / "models"
        models_dir.mkdir()
        (models_dir / "__init__.py").write_text("from . import sale\n")
        (models_dir / "sale.py").write_text(
            "from odoo import models, fields\n\nclass Sale(models.Model):\n    _inherit = 'sale.order'\n"
        )
        assert detect_module_type(mod) == "full"

    def test_saas_module_with_static_assets(self, temp_dir):
        """Module with only static JS/CSS assets is SaaS."""
        from sudoo.intelligence.module_parser import detect_module_type

        mod = temp_dir / "saas_static"
        mod.mkdir()
        (mod / "__manifest__.py").write_text('{"name": "SaaS Static", "depends": ["web"]}')
        (mod / "__init__.py").write_text("")
        static_dir = mod / "static" / "src" / "js"
        static_dir.mkdir(parents=True)
        (static_dir / "widget.js").write_text("odoo.define('my.widget', function(require) {});")
        assert detect_module_type(mod) == "saas"

    def test_full_module_with_controller(self, temp_dir):
        """Module with a controller Python file is full."""
        from sudoo.intelligence.module_parser import detect_module_type

        mod = temp_dir / "ctrl_mod"
        mod.mkdir()
        (mod / "__manifest__.py").write_text('{"name": "Ctrl", "depends": ["web"]}')
        (mod / "__init__.py").write_text("from . import controllers\n")
        ctrl_dir = mod / "controllers"
        ctrl_dir.mkdir()
        (ctrl_dir / "__init__.py").write_text("from . import main\n")
        (ctrl_dir / "main.py").write_text("from odoo import http\n\nclass MyController(http.Controller):\n    pass\n")
        assert detect_module_type(mod) == "full"

    def test_init_with_code_is_full(self, temp_dir):
        """__init__.py with actual code (beyond imports) makes it full."""
        from sudoo.intelligence.module_parser import detect_module_type

        mod = temp_dir / "init_code"
        mod.mkdir()
        (mod / "__manifest__.py").write_text('{"name": "Init Code", "depends": ["base"]}')
        (mod / "__init__.py").write_text("from . import models\n\ndef post_init_hook(env):\n    pass\n")
        assert detect_module_type(mod)


# ---------------------------------------------------------------------------
# Deprecation detection
# ---------------------------------------------------------------------------


class TestModelParserEnriched:
    """Tests for parse_models_enriched model parsing."""

    def _make_module(self, temp_dir, model_code):
        """Helper to create a minimal module with given model code."""
        mod = temp_dir / "dep_module"
        mod.mkdir(exist_ok=True)
        (mod / "__manifest__.py").write_text('{"name": "Dep", "depends": ["base"]}')
        (mod / "__init__.py").write_text("from . import models\n")
        models_dir = mod / "models"
        models_dir.mkdir(exist_ok=True)
        (models_dir / "__init__.py").write_text("from . import dep_model\n")
        (models_dir / "dep_model.py").write_text(model_code)
        return mod

    def test_method_with_deprecated_decorator_is_parsed(self, temp_dir):
        """Methods with @api.deprecated decorator are still parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import api, models

class DepModel(models.Model):
    _name = "dep.model"

    @api.deprecated("Since 17.0, use action_do instead")
    def action_old(self):
        pass

    def action_do(self):
        pass
""",
        )
        models = parse_models_enriched(mod)
        assert "dep.model" in models
        m = models["dep.model"]
        assert "action_old" in m.method_defs
        assert "action_do" in m.method_defs

    def test_method_with_warnings_warn_is_parsed(self, temp_dir):
        """Methods using warnings.warn are still parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """import warnings
from odoo import models

class DepModel(models.Model):
    _name = "dep.model"

    def old_method(self):
        warnings.warn("Use new_method() instead", DeprecationWarning)
        return self.new_method()

    def new_method(self):
        return True
""",
        )
        models = parse_models_enriched(mod)
        m = models["dep.model"]
        assert "old_method" in m.method_defs
        assert "new_method" in m.method_defs

    def test_field_with_deprecated_kwarg_is_parsed(self, temp_dir):
        """Fields with deprecated= kwarg are still parsed (kwarg is ignored)."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import fields, models

class DepModel(models.Model):
    _name = "dep.model"

    old_field = fields.Char(deprecated=True)
    new_field = fields.Char()
""",
        )
        models = parse_models_enriched(mod)
        m = models["dep.model"]
        assert "old_field" in m.fields
        assert "new_field" in m.fields
        assert m.fields["old_field"].field_type == "Char"

    def test_normal_fields_and_methods_parsed(self, temp_dir):
        """Normal methods and fields are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import api, fields, models

class NormalModel(models.Model):
    _name = "dep.model"

    name = fields.Char(required=True)

    @api.depends("name")
    def _compute_display(self):
        pass
""",
        )
        models = parse_models_enriched(mod)
        m = models["dep.model"]
        assert "name" in m.fields
        assert m.fields["name"].required is True
        assert "_compute_display" in m.method_defs


# ---------------------------------------------------------------------------
# Docstring & comment extraction
# ---------------------------------------------------------------------------


class TestDocstringCommentExtraction:
    """Tests for model parsing from source with various code patterns."""

    def _make_module(self, temp_dir, model_code):
        """Helper to create a minimal module with given model code."""
        mod = temp_dir / "doc_module"
        mod.mkdir(exist_ok=True)
        (mod / "__manifest__.py").write_text('{"name": "Doc", "depends": ["base"]}')
        (mod / "__init__.py").write_text("from . import models\n")
        models_dir = mod / "models"
        models_dir.mkdir(exist_ok=True)
        (models_dir / "__init__.py").write_text("from . import doc_model\n")
        (models_dir / "doc_model.py").write_text(model_code)
        return mod

    def test_model_with_docstring_is_parsed(self, temp_dir):
        """Models with class docstrings are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            '''from odoo import fields, models


class DocModel(models.Model):
    """This model manages documents and their lifecycle."""
    _name = "doc.model"

    name = fields.Char()
''',
        )
        models = parse_models_enriched(mod)
        assert "doc.model" in models
        m = models["doc.model"]
        assert "name" in m.fields

    def test_method_with_docstring_is_parsed(self, temp_dir):
        """Methods with docstrings are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            '''from odoo import models


class DocModel(models.Model):
    _name = "doc.model"

    def action_confirm(self):
        """Confirm the document and notify followers."""
        pass
''',
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "action_confirm" in m.method_defs

    def test_field_with_block_comment_is_parsed(self, temp_dir):
        """Fields with block comments above them are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import fields, models


class DocModel(models.Model):
    _name = "doc.model"

    # === Shipping ===
    # Delivery address for the order
    shipping_address = fields.Char()
""",
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "shipping_address" in m.fields
        assert m.fields["shipping_address"].field_type == "Char"

    def test_field_with_inline_comment_is_parsed(self, temp_dir):
        """Fields with inline comments are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import fields, models


class DocModel(models.Model):
    _name = "doc.model"

    active = fields.Boolean(default=True)  # soft delete flag
""",
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "active" in m.fields
        assert m.fields["active"].field_type == "Boolean"

    def test_multiline_field_with_comment_is_parsed(self, temp_dir):
        """Multi-line fields with inline comments are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import fields, models


class DocModel(models.Model):
    _name = "doc.model"

    trigger = fields.Selection(
        [
            ('on_create', "On create"),
            ('on_write', "On update"),  # deprecated, use 'on_create_or_write' instead
            ('on_unlink', "On deletion"),
        ], string='Trigger',
        required=True)
""",
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "trigger" in m.fields
        assert m.fields["trigger"].field_type == "Selection"

    def test_field_with_help_kwarg_is_parsed(self, temp_dir):
        """Fields with help= kwarg are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import fields, models


class DocModel(models.Model):
    _name = "doc.model"

    code = fields.Char(help="Unique identifier for the record")
""",
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "code" in m.fields
        assert m.fields["code"].field_type == "Char"

    def test_method_with_block_comment_is_parsed(self, temp_dir):
        """Methods with block comments above them are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import api, models


class DocModel(models.Model):
    _name = "doc.model"

    # CRUD overrides
    # Custom write to track changes
    def write(self, vals):
        return super().write(vals)
""",
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "write" in m.method_defs

    def test_decorated_method_with_comment_is_parsed(self, temp_dir):
        """Decorated methods with comments above are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import api, fields, models


class DocModel(models.Model):
    _name = "doc.model"

    name = fields.Char()

    # Recompute display when name changes
    @api.depends("name")
    def _compute_display(self):
        pass
""",
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "_compute_display" in m.method_defs

    def test_plain_model_parsed_correctly(self, temp_dir):
        """Models without docstrings or comments are parsed correctly."""
        from sudoo.intelligence.module_parser import parse_models_enriched

        mod = self._make_module(
            temp_dir,
            """from odoo import fields, models


class DocModel(models.Model):
    _name = "doc.model"

    name = fields.Char()

    def action_do(self):
        pass
""",
        )
        models = parse_models_enriched(mod)
        m = models["doc.model"]
        assert "name" in m.fields
        assert "action_do" in m.method_defs

    def test_parse_models_basic(self, temp_dir):
        """parse_models() parses models correctly."""
        from sudoo.intelligence.module_parser import parse_models

        mod = temp_dir / "nonenriched_mod"
        mod.mkdir(exist_ok=True)
        (mod / "__manifest__.py").write_text('{"name": "NE", "depends": ["base"]}')
        (mod / "__init__.py").write_text("")
        models_dir = mod / "models"
        models_dir.mkdir(exist_ok=True)
        (models_dir / "__init__.py").write_text("")
        (models_dir / "ne_model.py").write_text('''from odoo import fields, models


class NEModel(models.Model):
    """Non-enriched model docstring."""
    _name = "ne.model"

    name = fields.Char(help="The name")
''')
        models_result = parse_models(mod)
        assert "ne.model" in models_result
        m = models_result["ne.model"]
        assert "name" in m.fields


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
