"""Tests for the views that `sudoo scaffold add-view` writes."""

from sudoo.scaffold.view_generator import ViewGenerator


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
