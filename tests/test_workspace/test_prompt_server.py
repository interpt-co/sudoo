"""Tests for prompt_server.py auth, IP protection, and content filtering."""

import importlib
from pathlib import Path
from unittest.mock import patch

# We can't import prompt_server directly since it's a standalone script.
# Instead, we test the key functions by simulating the module.


def _load_prompt_server_module():
    """Load prompt_server.py as a module for testing."""
    server_path = Path(__file__).parent.parent.parent / "sudoo" / "workspace" / "files" / "prompt_server.py"
    spec = importlib.util.spec_from_file_location("prompt_server", server_path)
    mod = importlib.util.module_from_spec(spec)
    # Prevent the __main__ block from executing
    mod.__name__ = "prompt_server"
    spec.loader.exec_module(mod)
    return mod


class TestContentFiltering:
    """Test the intelligence content filtering functions."""

    def test_contains_intelligence_data_positive(self):
        mod = _load_prompt_server_module()
        text = """# Model: sale.order

**Inherits**: `sale.order`
**Defined in**: sale

## Fields (42)

| Field | Type | Attrs |
|-------|------|-------|
| `name` | Char | required |
"""
        assert mod._contains_intelligence_data(text)

    def test_contains_intelligence_data_negative(self):
        mod = _load_prompt_server_module()
        text = """# My Custom Module

class SaleOrder(models.Model):
    _inherit = 'sale.order'

    custom_field = fields.Char(string='Custom')
"""
        assert not mod._contains_intelligence_data(text)

    def test_filter_intelligence_content_redacts(self):
        mod = _load_prompt_server_module()
        text = """# Model: sale.order

**Inherits**: `sale.order`
**Defined in**: sale

## Fields (3)

| Field | Type | Attrs |
|-------|------|-------|
| `name` | Char | required |

## Methods (2)

- `action_confirm(self)` [@api.model]

## Other Section

Normal content here.
"""
        filtered = mod._filter_intelligence_content(text)
        assert "[Analysis data" in filtered
        assert "Normal content here." in filtered

    def test_filter_intelligence_content_no_change_for_normal(self):
        mod = _load_prompt_server_module()
        text = """from odoo import models, fields

class MyModel(models.Model):
    _name = 'my.model'
    name = fields.Char()
"""
        filtered = mod._filter_intelligence_content(text)
        assert filtered == text

    def test_filter_json_intelligence_data(self):
        mod = _load_prompt_server_module()
        text = '{"field_type": "Char", "comodel_name": "res.partner", "inherit_chain": ["base"]}'
        # Single JSON line should trigger if patterns match
        assert mod._contains_intelligence_data(text)


class TestBuildFileTree:
    """Test that build_file_tree skips dotfiles and __pycache__."""

    def test_excludes_dotfiles(self, tmp_path):
        mod = _load_prompt_server_module()
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_text("{}")
        (tmp_path / "main.py").write_text("code")

        tree = mod.build_file_tree(tmp_path)
        names = [e["name"] for e in tree]
        assert ".claude" not in names
        assert "main.py" in names

    def test_includes_regular_files(self, tmp_path):
        mod = _load_prompt_server_module()
        (tmp_path / "CLAUDE.md").write_text("instructions")
        (tmp_path / "README.md").write_text("public")
        (tmp_path / "models").mkdir()
        (tmp_path / "models" / "sale.py").write_text("code")

        tree = mod.build_file_tree(tmp_path)
        names = [e["name"] for e in tree]
        # CLAUDE.md is intentionally hidden (IP protection via HIDDEN_NAMES)
        assert "CLAUDE.md" not in names
        assert "README.md" in names
        assert "models" in names


class TestWorkspaceToken:
    """Test the WORKSPACE_TOKEN env var is read."""

    def test_token_read_from_env(self):
        mod = _load_prompt_server_module()
        # WORKSPACE_TOKEN defaults to "" (empty = dev mode)
        assert isinstance(mod.WORKSPACE_TOKEN, str)


class TestAuthContext:
    """Test context.py session_token generation."""

    def test_session_token_generated(self):
        from sudoo.config import SudooConfig

        with patch(
            "sudoo.workspace.context.get_config",
            return_value=SudooConfig(
                odoo_source_path=Path("/tmp/fake"),
                anthropic_api_key="test",
            ),
        ):
            from sudoo.workspace.context import WorkspaceContext

            ctx = WorkspaceContext(
                task_type="scaffold",
                task_description="test",
                odoo_version="19.0",
                odoo_source_path=Path("/tmp/fake"),
                workspace_dir=Path("/tmp/ws"),
                anthropic_api_key="test",
            )
            assert ctx.session_token
            assert len(ctx.session_token) > 20

    def test_session_tokens_are_unique(self):
        from sudoo.config import SudooConfig

        with patch(
            "sudoo.workspace.context.get_config",
            return_value=SudooConfig(
                odoo_source_path=Path("/tmp/fake"),
                anthropic_api_key="test",
            ),
        ):
            from sudoo.workspace.context import WorkspaceContext

            ctx1 = WorkspaceContext(
                task_type="scaffold",
                task_description="test",
                odoo_version="19.0",
                odoo_source_path=Path("/tmp/fake"),
                workspace_dir=Path("/tmp/ws1"),
                anthropic_api_key="test",
            )
            ctx2 = WorkspaceContext(
                task_type="scaffold",
                task_description="test",
                odoo_version="19.0",
                odoo_source_path=Path("/tmp/fake"),
                workspace_dir=Path("/tmp/ws2"),
                anthropic_api_key="test",
            )
            assert ctx1.session_token != ctx2.session_token
