"""Tests for the module compiler."""

import pytest

from sudoo.intelligence.compiler import ModuleCompiler
from sudoo.intelligence.module_parser import FieldDef, ViewDef
from sudoo.intelligence.snapshot import ModelSnapshot, ModuleManifest, VersionSnapshot
from sudoo.intelligence.view_resolver import ViewResolver


@pytest.fixture
def compiler_snapshot():
    """Build a VersionSnapshot for compiler testing."""
    snap = VersionSnapshot(version="18.0")

    snap.models["sale.order"] = ModelSnapshot(
        name="sale.order",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
            "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
            "discount": FieldDef(name="discount", field_type="Float"),
        },
        source_modules=["sale"],
    )

    snap.models["res.partner"] = ModelSnapshot(
        name="res.partner",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
        },
        source_modules=["base"],
    )

    snap.models["product.product"] = ModelSnapshot(
        name="product.product",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
        },
        source_modules=["product"],
    )

    snap.modules["sale"] = ModuleManifest(name="Sales", version="18.0.1.0.0", depends=["base", "product"])
    snap.modules["base"] = ModuleManifest(name="Base", version="18.0.1.0.0", depends=[])
    snap.modules["product"] = ModuleManifest(name="Product", version="18.0.1.0.0", depends=["base"])

    snap.views["sale.view_order_form"] = ViewDef(
        xml_id="sale.view_order_form",
        model="sale.order",
        view_type="form",
        arch='<form><field name="name"/><field name="partner_id"/></form>',
    )

    snap.view_resolver = ViewResolver(list(snap.views.values()))

    return snap


class TestComodelValidation:
    def test_valid_comodel(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "module_name": "test_mod",
            "depends": ["sale"],
            "models": [
                {
                    "name": "sale.order",
                    "inherit": True,
                    "fields": [
                        {"name": "custom_partner_id", "type": "Many2one", "comodel_name": "res.partner"},
                    ],
                }
            ],
        }
        compiler._validate_comodels(spec)
        errors = [w for w in compiler.warnings if w.severity == "error"]
        assert len(errors) == 0

    def test_invalid_comodel(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "models": [
                {
                    "name": "test",
                    "fields": [
                        {"name": "bad_ref", "type": "Many2one", "comodel_name": "nonexistent.model"},
                    ],
                }
            ],
        }
        compiler._validate_comodels(spec)
        errors = [w for w in compiler.warnings if w.severity == "error" and w.category == "comodel"]
        assert len(errors) == 1

    def test_typo_auto_correct(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "models": [
                {
                    "name": "test",
                    "fields": [
                        {"name": "partner_ref", "type": "Many2one", "comodel_name": "res.partners"},
                    ],
                }
            ],
        }
        compiler._validate_comodels(spec)
        # Should auto-correct "res.partners" -> "res.partner"
        assert spec["models"][0]["fields"][0]["comodel_name"] == "res.partner"
        assert len(compiler.corrections) == 1


class TestNamingValidation:
    def test_many2one_suffix(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "models": [
                {
                    "name": "test",
                    "fields": [
                        {"name": "partner", "type": "Many2one"},
                    ],
                }
            ],
        }
        compiler._validate_naming(spec)
        warnings = [w for w in compiler.warnings if w.category == "naming"]
        assert any("_id" in w.message for w in warnings)

    def test_o2m_suffix(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "models": [
                {
                    "name": "test",
                    "fields": [
                        {"name": "order_line", "type": "One2many"},
                    ],
                }
            ],
        }
        compiler._validate_naming(spec)
        warnings = [w for w in compiler.warnings if w.category == "naming"]
        assert any("_ids" in w.message for w in warnings)

    def test_boolean_prefix(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "models": [
                {
                    "name": "test",
                    "fields": [
                        {"name": "active", "type": "Boolean"},
                    ],
                }
            ],
        }
        compiler._validate_naming(spec)
        warnings = [w for w in compiler.warnings if w.category == "naming"]
        assert any("is_" in w.message or "has_" in w.message for w in warnings)

    def test_correct_naming_no_warning(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "models": [
                {
                    "name": "test",
                    "fields": [
                        {"name": "partner_id", "type": "Many2one"},
                        {"name": "line_ids", "type": "One2many"},
                        {"name": "is_done", "type": "Boolean"},
                    ],
                }
            ],
        }
        compiler._validate_naming(spec)
        assert len(compiler.warnings) == 0


class TestAutoAddDepends:
    def test_missing_dep_added(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "module_name": "test_mod",
            "depends": [],
            "models": [
                {
                    "name": "sale.order",
                    "inherit": True,
                    "fields": [],
                }
            ],
        }
        compiler._auto_add_depends(spec)
        assert "sale" in spec["depends"]
        assert len(compiler.corrections) >= 1

    def test_comodel_dep_added(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "module_name": "test_mod",
            "depends": ["base"],
            "models": [
                {
                    "name": "my.model",
                    "fields": [
                        {"name": "product_id", "type": "Many2one", "comodel_name": "product.product"},
                    ],
                }
            ],
        }
        compiler._auto_add_depends(spec)
        assert "product" in spec["depends"]

    def test_existing_dep_not_duplicated(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "module_name": "test_mod",
            "depends": ["sale"],
            "models": [
                {
                    "name": "sale.order",
                    "inherit": True,
                    "fields": [],
                }
            ],
        }
        compiler._auto_add_depends(spec)
        assert spec["depends"].count("sale") == 1


class TestDeprecationCheck:
    def test_check_deprecations_is_noop(self, compiler_snapshot):
        """_check_deprecations is a no-op since FieldDef no longer carries deprecated metadata."""
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "models": [
                {
                    "name": "sale.order",
                    "inherit": True,
                    "fields": [
                        {"name": "discount", "type": "Float"},
                    ],
                }
            ],
        }
        compiler._check_deprecations(spec)
        deprecation_warnings = [w for w in compiler.warnings if w.category == "deprecation"]
        assert len(deprecation_warnings) == 0


class TestViewXpathValidation:
    def test_valid_xpath(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        resolved_arch = '<form><field name="name"/><field name="partner_id"/></form>'
        view_spec = {
            "xpaths": [
                {"expr": "//field[@name='name']", "position": "after", "content": '<field name="x"/>'},
            ],
        }
        compiler._validate_xpaths(view_spec, resolved_arch, "sale.view_order_form")
        xpath_warnings = [w for w in compiler.warnings if w.category == "xpath"]
        assert len(xpath_warnings) == 0

    def test_invalid_xpath_target(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        resolved_arch = '<form><field name="name"/></form>'
        view_spec = {
            "xpaths": [
                {"expr": "//field[@name='nonexistent']", "position": "after", "content": '<field name="x"/>'},
            ],
        }
        compiler._validate_xpaths(view_spec, resolved_arch, "sale.view_order_form")
        xpath_warnings = [w for w in compiler.warnings if w.category == "xpath"]
        assert len(xpath_warnings) == 1


class TestFullCompile:
    def test_end_to_end(self, compiler_snapshot, tmp_path):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "module_name": "sale_discount_ext",
            "display_name": "Sale Discount Extension",
            "summary": "Adds discount reason to sale orders",
            "depends": ["sale"],
            "models": [
                {
                    "name": "sale.order",
                    "inherit": True,
                    "fields": [
                        {"name": "discount_reason", "type": "Char", "string": "Discount Reason"},
                    ],
                },
            ],
            "views": {"sale.order": ["form"]},
        }
        result = compiler.compile(spec, tmp_path)
        assert result.module_path == str(tmp_path / "sale_discount_ext")
        assert len(result.files_created) > 0
        # Check key files exist
        file_names = [f.split("/")[-1] for f in result.files_created]
        assert "__manifest__.py" in file_names
        assert "__init__.py" in file_names

    def test_compile_with_comodel_typo(self, compiler_snapshot, tmp_path):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        spec = {
            "module_name": "test_typo",
            "depends": ["base"],
            "models": [
                {
                    "name": "my.model",
                    "fields": [
                        {"name": "partner_id", "type": "Many2one", "comodel_name": "res.partners"},
                    ],
                },
            ],
        }
        result = compiler.compile(spec, tmp_path)
        assert any("res.partners" in c and "res.partner" in c for c in result.auto_corrections)


class TestFuzzyMatch:
    def test_trailing_s(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        assert compiler._fuzzy_match_model("res.partners") == "res.partner"

    def test_no_match(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        assert compiler._fuzzy_match_model("completely.wrong.model") is None

    def test_one_char_diff(self, compiler_snapshot):
        compiler = ModuleCompiler(compiler_snapshot, "18.0")
        # "res.partnir" has one char different from "res.partner"
        result = compiler._fuzzy_match_model("res.partnir")
        assert result == "res.partner"
