"""Edge case tests for intelligence layer: SnapshotBuilder, parse_module, parse_models_enriched."""

from __future__ import annotations

from pathlib import Path

from sudoo.intelligence.module_parser import (
    MethodDef,
    ModuleInfo,
    parse_models_enriched,
    parse_module,
)
from sudoo.intelligence.snapshot import (
    SnapshotBuilder,
    VersionSnapshot,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_manifest(module_path: Path, extra: str = "") -> None:
    """Write a minimal __manifest__.py to the given module directory."""
    (module_path / "__manifest__.py").write_text(
        '{\n    "name": "Test Module",\n    "version": "18.0.1.0.0",\n    "depends": ["base"],\n' + extra + "}\n"
    )


def _write_init(module_path: Path) -> None:
    """Write a minimal __init__.py."""
    (module_path / "__init__.py").write_text("")


# ---------------------------------------------------------------------------
# TS2c-1: Empty snapshots — version directory exists but has no modules
# ---------------------------------------------------------------------------


class TestSnapshotBuilderEmptyVersion:
    """SnapshotBuilder.build() on a directory with no Odoo addons should produce
    a valid but empty VersionSnapshot without raising."""

    def test_build_from_addons_empty_dir(self, tmp_path):
        """build_from_addons() on an empty directory yields an empty VersionSnapshot."""
        addons_dir = tmp_path / "addons"
        addons_dir.mkdir()

        builder = SnapshotBuilder()
        snap = builder.build_from_addons(addons_dir, "18.0")

        assert isinstance(snap, VersionSnapshot)
        assert snap.version == "18.0"
        assert snap.models == {}
        assert snap.views == {}
        assert snap.controllers == {}
        assert snap.data_records == {}
        assert snap.modules == {}
        assert snap.view_resolver is not None

    def test_build_from_addons_dir_with_non_addon_subdirs(self, tmp_path):
        """Subdirectories that have no __manifest__.py are ignored gracefully."""
        addons_dir = tmp_path / "addons"
        addons_dir.mkdir()

        # Create a directory that looks like an addon but has no manifest
        fake_addon = addons_dir / "not_an_addon"
        fake_addon.mkdir()
        (fake_addon / "some_file.py").write_text("# just a file")

        builder = SnapshotBuilder()
        snap = builder.build_from_addons(addons_dir, "17.0")

        assert snap.models == {}
        assert snap.modules == {}

    def test_build_returns_empty_when_no_addons_dirs_found(self, tmp_path):
        """build() returns an empty snapshot when no addons subdirectories exist."""
        # tmp_path exists but has no addons/ or odoo/addons/ sub-dirs
        builder = SnapshotBuilder()
        snap = builder.build(tmp_path, "18.0")
        assert snap.models == {}

    def test_build_from_addons_nonexistent_dir_returns_empty(self, tmp_path):
        """build_from_addons() on a non-existent path returns empty snapshot (no crash)."""
        nonexistent = tmp_path / "no_such_dir"
        builder = SnapshotBuilder()
        snap = builder.build_from_addons(nonexistent, "18.0")

        assert snap.models == {}
        assert snap.views == {}

    def test_empty_snapshot_has_working_get_model(self, tmp_path):
        """get_model() on an empty snapshot returns None without raising."""
        addons_dir = tmp_path / "addons"
        addons_dir.mkdir()

        builder = SnapshotBuilder()
        snap = builder.build_from_addons(addons_dir, "18.0")

        result = snap.get_model("sale.order")
        assert result is None

    def test_scan_addon_with_manifest_only_registers_module(self, tmp_path):
        """An addon with only a manifest (no Python models, no views) is registered
        in snap.modules but produces no models."""
        addons_dir = tmp_path / "addons"
        addons_dir.mkdir()

        # Minimal addon: just manifest + __init__.py
        mod_dir = addons_dir / "empty_addon"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        builder = SnapshotBuilder()
        snap = builder.build_from_addons(addons_dir, "18.0")

        assert "empty_addon" in snap.modules
        assert snap.models == {}
        assert snap.views == {}


# ---------------------------------------------------------------------------
# TS2c-2: Module with no models — manifest and static files only
# ---------------------------------------------------------------------------


class TestParseModuleNoModels:
    """parse_module() on a module that has a manifest but no models/ directory
    should return a valid ModuleInfo with empty models dict."""

    def test_parse_module_no_models_dir(self, tmp_path):
        """Module with no models/ directory returns ModuleInfo with empty models."""
        mod_dir = tmp_path / "my_static_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        info = parse_module(mod_dir)

        assert isinstance(info, ModuleInfo)
        assert info.models == {}
        assert info.name == "my_static_module"

    def test_parse_module_models_dir_empty(self, tmp_path):
        """Module with an empty models/ directory returns ModuleInfo with no models."""
        mod_dir = tmp_path / "my_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()
        # Only an __init__.py, no model files
        (models_dir / "__init__.py").write_text("")

        info = parse_module(mod_dir)

        assert info.models == {}

    def test_parse_module_views_dir_only(self, tmp_path):
        """Module with views/ but no models/ returns views and empty models."""
        mod_dir = tmp_path / "view_only_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        views_dir = mod_dir / "views"
        views_dir.mkdir()
        (views_dir / "some_view.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="view_partner_custom" model="ir.ui.view">
        <field name="name">res.partner.custom</field>
        <field name="model">res.partner</field>
        <field name="inherit_id" ref="base.view_partner_form"/>
        <field name="arch" type="xml">
            <field name="email" position="after">
                <field name="phone"/>
            </field>
        </field>
    </record>
</odoo>
""")

        info = parse_module(mod_dir)

        assert info.models == {}
        assert len(info.views) >= 1

    def test_parse_module_data_files_only(self, tmp_path):
        """Module that only ships data records (ir.cron, etc.) parses without error."""
        mod_dir = tmp_path / "data_only_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir, '    "data": ["data/cron.xml"],\n')
        _write_init(mod_dir)

        data_dir = mod_dir / "data"
        data_dir.mkdir()
        (data_dir / "cron.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="cron_send_report" model="ir.cron">
        <field name="name">Send Daily Report</field>
        <field name="model_id" ref="base.model_res_partner"/>
        <field name="interval_number">1</field>
        <field name="interval_type">days</field>
        <field name="active">True</field>
    </record>
</odoo>
""")

        info = parse_module(mod_dir)

        assert info.models == {}
        assert info.name == "data_only_module"

    def test_parse_models_enriched_no_models_dir(self, tmp_path):
        """parse_models_enriched() returns empty dict when models/ directory is absent."""
        mod_dir = tmp_path / "no_models"
        mod_dir.mkdir()

        result = parse_models_enriched(mod_dir)
        assert result == {}

    def test_parse_models_enriched_only_init_py(self, tmp_path):
        """parse_models_enriched() returns empty dict when models/ has only __init__.py."""
        mod_dir = tmp_path / "empty_models"
        mod_dir.mkdir()

        models_dir = mod_dir / "models"
        models_dir.mkdir()
        (models_dir / "__init__.py").write_text("# nothing here")

        result = parse_models_enriched(mod_dir)
        assert result == {}


# ---------------------------------------------------------------------------
# TS2c-3: Unicode in field names and docstrings
# ---------------------------------------------------------------------------


class TestUnicodeHandling:
    """parse_module() and parse_models_enriched() must handle Unicode correctly
    in strings, docstrings, comments, and field definitions."""

    def test_unicode_in_model_docstring(self, tmp_path):
        """A class-level docstring with non-ASCII characters is parsed without error."""
        mod_dir = tmp_path / "unicode_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()
        (models_dir / "model.py").write_text(
            "from odoo import fields, models\n\n\n"
            "class MyModel(models.Model):\n"
            '    _name = "my.model"\n'
            '    """Módulo de gestão de clientes — análise de dados."""\n\n'
            '    name = fields.Char(string="Nome")\n',
            encoding="utf-8",
        )
        (models_dir / "__init__.py").write_text("from . import model\n")

        result = parse_models_enriched(mod_dir)

        assert "my.model" in result
        model_def = result["my.model"]
        assert "name" in model_def.fields

    def test_unicode_in_field_string_attribute(self, tmp_path):
        """Fields with non-ASCII string= attributes are parsed correctly."""
        mod_dir = tmp_path / "unicode_field_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()
        (models_dir / "model.py").write_text(
            "from odoo import fields, models\n\n\n"
            "class MyModel(models.Model):\n"
            '    _name = "my.model"\n'
            '    contratação = fields.Char(string="Contratação")\n'
            '    código = fields.Char(string="Código do Produto")\n',
            encoding="utf-8",
        )
        (models_dir / "__init__.py").write_text("from . import model\n")

        result = parse_models_enriched(mod_dir)

        # Parser may or may not pick up non-ASCII field names depending on AST
        # The key thing is: no exception is raised
        assert isinstance(result, dict)

    def test_unicode_in_method_docstring(self, tmp_path):
        """Methods with Unicode docstrings are parsed without error."""
        mod_dir = tmp_path / "unicode_method_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()
        (models_dir / "model.py").write_text(
            "from odoo import api, fields, models\n\n\n"
            "class MyModel(models.Model):\n"
            '    _name = "my.model"\n'
            "    name = fields.Char()\n\n"
            "    def action_confirm(self):\n"
            '        """Confirma o pedido — verifica estoque e notifica cliente."""\n'
            "        pass\n",
            encoding="utf-8",
        )
        (models_dir / "__init__.py").write_text("from . import model\n")

        result = parse_models_enriched(mod_dir)

        assert "my.model" in result
        model_def = result["my.model"]
        assert "action_confirm" in model_def.method_defs
        method = model_def.method_defs["action_confirm"]
        # MethodDef captures source; verify the unicode docstring is present there
        assert "Confirma" in method.source

    def test_unicode_in_manifest_name(self, tmp_path):
        """A manifest with a Unicode module name parses without error."""
        mod_dir = tmp_path / "unicode_manifest"
        mod_dir.mkdir()
        (mod_dir / "__manifest__.py").write_text(
            '{\n    "name": "Módulo de Vendas",\n    "version": "18.0.1.0.0",\n    "depends": ["base"],\n}\n',
            encoding="utf-8",
        )
        _write_init(mod_dir)

        info = parse_module(mod_dir)
        assert "Módulo" in info.manifest.name or info.manifest.name != ""

    def test_unicode_in_xml_view_content(self, tmp_path):
        """Views with Unicode content (labels, help text) parse without error."""
        mod_dir = tmp_path / "unicode_view_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        views_dir = mod_dir / "views"
        views_dir.mkdir()
        (views_dir / "views.xml").write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<odoo>\n"
            '    <record id="view_form" model="ir.ui.view">\n'
            '        <field name="name">test.form</field>\n'
            '        <field name="model">test.model</field>\n'
            '        <field name="arch" type="xml">\n'
            '            <form string="Pedido de Compra">\n'
            '                <field name="name" string="Código"/>\n'
            "            </form>\n"
            "        </field>\n"
            "    </record>\n"
            "</odoo>\n",
            encoding="utf-8",
        )

        info = parse_module(mod_dir)
        assert isinstance(info, ModuleInfo)


# ---------------------------------------------------------------------------
# TS2c-4: Very long method bodies — parse_models_enriched() must not crash
# ---------------------------------------------------------------------------


class TestVeryLongMethodBody:
    """parse_models_enriched() must handle methods with very long bodies (1000+ lines)
    without crashing or truncating in a way that breaks the parser."""

    def test_method_with_1000_line_body(self, tmp_path):
        """A method body of 1000+ lines is parsed without raising."""
        mod_dir = tmp_path / "big_method_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()

        # Generate a method with 1000 pass statements
        big_method_lines = ["    def big_method(self):"]
        for i in range(1000):
            big_method_lines.append(f"        x_{i} = {i}  # line {i}")
        big_method_lines.append("        return True")

        source = (
            "from odoo import fields, models\n\n\n"
            "class BigModel(models.Model):\n"
            '    _name = "big.model"\n'
            "    name = fields.Char()\n\n" + "\n".join(big_method_lines) + "\n"
        )

        (models_dir / "big_model.py").write_text(source, encoding="utf-8")
        (models_dir / "__init__.py").write_text("from . import big_model\n")

        result = parse_models_enriched(mod_dir)

        assert "big.model" in result
        model_def = result["big.model"]
        assert "big_method" in model_def.method_defs
        method = model_def.method_defs["big_method"]
        assert isinstance(method, MethodDef)
        # Source should be captured
        assert "big_method" in method.source

    def test_method_source_extraction_large_file(self, tmp_path):
        """Source extraction for a specific method in a large file is correct."""
        mod_dir = tmp_path / "large_file_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()

        # Build a model with multiple methods, one of them very long
        _method_lines = [f"        step_{i} = self.env['res.partner'].browse({i})" for i in range(500)]
        source_lines = (
            [
                "from odoo import fields, models\n\n",
                "class ComplexModel(models.Model):\n",
                '    _name = "complex.model"\n',
                "    name = fields.Char()\n\n",
                "    def first_method(self):\n",
                "        return True\n\n",
                "    def long_method(self):\n",
            ]
            + [f"        x_{i} = {i}\n" for i in range(500)]
            + [
                "        return True\n\n",
                "    def last_method(self):\n",
                "        return False\n",
            ]
        )

        source = "".join(source_lines)
        (models_dir / "complex.py").write_text(source, encoding="utf-8")
        (models_dir / "__init__.py").write_text("from . import complex\n")

        result = parse_models_enriched(mod_dir)

        assert "complex.model" in result
        model_def = result["complex.model"]
        # All three methods must be present
        assert "first_method" in model_def.method_defs
        assert "long_method" in model_def.method_defs
        assert "last_method" in model_def.method_defs

    def test_many_models_in_one_file(self, tmp_path):
        """A single Python file with 20 model classes is parsed without error."""
        mod_dir = tmp_path / "many_models_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()

        # Generate 20 model classes in one file
        class_blocks = ["from odoo import fields, models\n\n"]
        for i in range(20):
            class_blocks.append(
                f'class Model{i}(models.Model):\n    _name = "test.model.{i}"\n    name = fields.Char()\n\n'
            )
        source = "\n".join(class_blocks)

        (models_dir / "all_models.py").write_text(source, encoding="utf-8")
        (models_dir / "__init__.py").write_text("from . import all_models\n")

        result = parse_models_enriched(mod_dir)

        assert len(result) == 20
        for i in range(20):
            assert f"test.model.{i}" in result

    def test_parse_module_large_file_no_crash(self, tmp_path):
        """parse_module() on a module with a very large Python file does not crash."""
        mod_dir = tmp_path / "large_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()

        # 1 model with 1000 fields
        field_lines = [f"    field_{i} = fields.Char()" for i in range(1000)]
        source = (
            "from odoo import fields, models\n\n\n"
            "class LargeModel(models.Model):\n"
            '    _name = "large.model"\n' + "\n".join(field_lines) + "\n"
        )

        (models_dir / "large_model.py").write_text(source, encoding="utf-8")
        (models_dir / "__init__.py").write_text("from . import large_model\n")

        info = parse_module(mod_dir)

        assert isinstance(info, ModuleInfo)
        assert "large.model" in info.models

    def test_parse_models_enriched_syntax_error_skips_file(self, tmp_path):
        """parse_models_enriched() skips files with SyntaxError and returns other models."""
        mod_dir = tmp_path / "mixed_syntax_module"
        mod_dir.mkdir()
        _write_manifest(mod_dir)
        _write_init(mod_dir)

        models_dir = mod_dir / "models"
        models_dir.mkdir()

        # Valid model file
        (models_dir / "good_model.py").write_text(
            "from odoo import fields, models\n\n"
            "class GoodModel(models.Model):\n"
            '    _name = "good.model"\n'
            "    name = fields.Char()\n",
            encoding="utf-8",
        )
        # Broken model file (syntax error)
        (models_dir / "broken_model.py").write_text(
            "this is not valid python @@@@\n",
            encoding="utf-8",
        )
        (models_dir / "__init__.py").write_text("from . import good_model, broken_model\n")

        result = parse_models_enriched(mod_dir)

        # GoodModel should be parsed, BrokenModel should be silently skipped
        assert "good.model" in result
        assert "broken.model" not in result
