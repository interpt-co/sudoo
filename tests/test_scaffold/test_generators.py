"""Tests for module scaffolder."""

import pytest

from sudoo.scaffold.generator import ModuleGenerator
from sudoo.scaffold.model_generator import ModelGenerator
from sudoo.scaffold.security_generator import SecurityGenerator
from sudoo.scaffold.view_generator import ViewGenerator


@pytest.fixture
def simple_spec():
    """A simple module specification."""
    return {
        "module_name": "equipment_maintenance",
        "display_name": "Equipment Maintenance",
        "summary": "Track equipment maintenance schedules",
        "depends": ["base", "mail"],
        "models": [
            {
                "name": "equipment.equipment",
                "description": "Equipment",
                "fields": [
                    {"name": "name", "type": "char", "string": "Name", "required": True},
                    {"name": "code", "type": "char", "string": "Code"},
                    {"name": "description", "type": "text", "string": "Description"},
                    {"name": "active", "type": "boolean", "default": True},
                    {
                        "name": "state",
                        "type": "selection",
                        "selection": [
                            ("operational", "Operational"),
                            ("maintenance", "In Maintenance"),
                            ("retired", "Retired"),
                        ],
                        "default": "operational",
                    },
                    {
                        "name": "responsible_id",
                        "type": "many2one",
                        "comodel_name": "res.users",
                        "string": "Responsible",
                    },
                ],
            },
        ],
        "views": {
            "equipment.equipment": ["form", "list", "search"],
        },
        "security_groups": [],
        "access_rules": [],
    }


class TestModuleGenerator:
    def test_create_from_spec(self, temp_dir, simple_spec):
        gen = ModuleGenerator(version="19.0")
        module_path = gen.create_from_spec(simple_spec, temp_dir)

        assert module_path.is_dir()
        assert (module_path / "__manifest__.py").is_file()
        assert (module_path / "__init__.py").is_file()
        assert (module_path / "models" / "__init__.py").is_file()
        assert (module_path / "models" / "equipment_equipment.py").is_file()
        assert (module_path / "views" / "equipment_equipment_views.xml").is_file()
        assert (module_path / "security" / "ir.model.access.csv").is_file()

    def test_manifest_content(self, temp_dir, simple_spec):
        gen = ModuleGenerator(version="19.0")
        module_path = gen.create_from_spec(simple_spec, temp_dir)

        manifest = (module_path / "__manifest__.py").read_text()
        assert '"Equipment Maintenance"' in manifest
        assert '"19.0.' in manifest
        assert '"base"' in manifest
        assert '"mail"' in manifest
        assert "installable" in manifest

    def test_duplicate_module_raises(self, temp_dir, simple_spec):
        gen = ModuleGenerator(version="19.0")
        gen.create_from_spec(simple_spec, temp_dir)

        from sudoo.exceptions import ScaffoldError

        with pytest.raises(ScaffoldError, match="already exists"):
            gen.create_from_spec(simple_spec, temp_dir)

    def test_render_manifest(self, simple_spec):
        gen = ModuleGenerator(version="18.0")
        content = gen._render_manifest(simple_spec)
        assert '"18.0.' in content
        assert '"Equipment Maintenance"' in content

    def test_fallback_spec(self):
        gen = ModuleGenerator(version="19.0")
        spec = gen._fallback_spec("track equipment maintenance")
        assert spec["module_name"] == "track_equipment_maintenance"
        assert "base" in spec["depends"]


class TestModelGenerator:
    def test_generate_model(self):
        gen = ModelGenerator(version="19.0")
        spec = {
            "name": "delivery.zone",
            "description": "Delivery Zone",
            "fields": [
                {"name": "name", "type": "char", "string": "Name", "required": True},
                {"name": "code", "type": "char", "string": "Code"},
                {
                    "name": "partner_id",
                    "type": "many2one",
                    "comodel_name": "res.partner",
                    "string": "Partner",
                },
                {
                    "name": "state",
                    "type": "selection",
                    "selection": [("draft", "Draft"), ("active", "Active")],
                    "default": "draft",
                },
            ],
        }
        code = gen.generate_model(spec)
        assert "class DeliveryZone(models.Model):" in code
        assert '_name = "delivery.zone"' in code
        assert '_description = "Delivery Zone"' in code
        assert "fields.Char(" in code
        assert 'fields.Many2one("res.partner"' in code
        assert "fields.Selection(" in code

    def test_generate_model_no_name_raises(self):
        gen = ModelGenerator()
        from sudoo.exceptions import ScaffoldError

        with pytest.raises(ScaffoldError, match="missing 'name'"):
            gen.generate_model({})

    def test_rec_name_detection(self):
        gen = ModelGenerator()
        spec = {
            "name": "custom.thing",
            "fields": [
                {"name": "title", "type": "char"},
                {"name": "value", "type": "integer"},
            ],
        }
        code = gen.generate_model(spec)
        assert '_rec_name = "title"' in code

    def test_inherit_model(self):
        gen = ModelGenerator()
        spec = {
            "name": "sale.order",
            "inherit": ["sale.order"],
            "fields": [
                {"name": "custom_field", "type": "char"},
            ],
        }
        code = gen.generate_model(spec)
        assert '_inherit = "sale.order"' in code


class TestViewGenerator:
    def test_generate_form_view(self):
        gen = ViewGenerator(version="19.0")
        xml = gen.generate_views_xml(
            "test_module",
            "test.model",
            [{"name": "name", "type": "char"}, {"name": "value", "type": "integer"}],
            ["form"],
        )
        assert "<form" in xml
        assert 'name="name"' in xml
        assert 'model="ir.ui.view"' in xml

    def test_generate_list_view_uses_list_tag(self):
        gen = ViewGenerator(version="19.0")
        xml = gen.generate_views_xml(
            "test_module",
            "test.model",
            [{"name": "name", "type": "char"}],
            ["list"],
        )
        assert "<list>" in xml
        assert "</list>" in xml

    def test_generate_list_view_uses_tree_tag_for_old_version(self):
        gen = ViewGenerator(version="16.0")
        xml = gen.generate_views_xml(
            "test_module",
            "test.model",
            [{"name": "name", "type": "char"}],
            ["list"],
        )
        assert "<tree>" in xml
        assert "</tree>" in xml

    def test_generate_search_view(self):
        gen = ViewGenerator(version="19.0")
        xml = gen.generate_views_xml(
            "test_module",
            "test.model",
            [
                {"name": "name", "type": "char"},
                {"name": "partner_id", "type": "many2one"},
            ],
            ["search"],
        )
        assert "<search>" in xml
        assert "group_by" in xml

    def test_generate_action_and_menu(self):
        gen = ViewGenerator(version="19.0")
        xml = gen.generate_views_xml(
            "my_module",
            "my.model",
            [{"name": "name", "type": "char"}],
            ["form"],
        )
        assert "ir.actions.act_window" in xml
        assert "<menuitem" in xml

    def test_generate_kanban_view(self):
        gen = ViewGenerator(version="19.0")
        xml = gen.generate_views_xml(
            "test_module",
            "test.model",
            [{"name": "name", "type": "char"}],
            ["kanban"],
        )
        assert "<kanban>" in xml
        assert "t-name" in xml


class TestSecurityGenerator:
    def test_generate_default_rules(self):
        gen = SecurityGenerator()
        rules = gen.generate_default_rules("my_module", ["my.model", "my.other"])
        assert len(rules) == 4  # 2 rules per model (user + manager)

    def test_render_csv(self):
        gen = SecurityGenerator()
        rules = gen.generate_default_rules("my_module", ["my.model"])
        csv = gen.render_csv(rules)
        assert csv.startswith("id,name,model_id:id")
        assert "model_my_model" in csv
        assert "base.group_user" in csv
        assert "base.group_system" in csv

    def test_generate_group_xml(self):
        gen = SecurityGenerator()
        xml = gen.generate_group_xml(
            "my_module",
            [
                {"name": "Manager", "implied_group": "base.group_user"},
            ],
        )
        assert "<record" in xml
        assert "res.groups" in xml
        assert "Manager" in xml

    def test_generate_group_xml_empty(self):
        gen = SecurityGenerator()
        assert gen.generate_group_xml("m", []) == ""
