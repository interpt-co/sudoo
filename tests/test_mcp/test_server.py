"""Integration tests for the sudoo MCP server."""

import tempfile
from pathlib import Path

import pytest

from sudoo.intelligence.deep_diff import (
    DeepDiffEngine,
)
from sudoo.intelligence.module_parser import FieldDef, MethodDef, ParameterDef, ViewDef
from sudoo.intelligence.snapshot import ModelSnapshot, SnapshotBuilder, SnapshotStore, VersionSnapshot
from sudoo.intelligence.view_resolver import ViewResolver
from sudoo.mcp.server import AppContext, _suggest_models, _validate_version

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_model(name, fields=None, methods=None, inherit_chain=None, source_modules=None):
    """Create a ModelSnapshot for testing."""
    src = source_modules or []
    return ModelSnapshot(
        name=name,
        fields=fields or {},
        methods=methods or {},
        inherit_chain=inherit_chain or [],
        inherits_map={},
        source_modules=src,
    )


def _make_snapshot(version, models=None, views=None):
    """Create a VersionSnapshot for testing."""
    views_list = list(views.values()) if views else []
    snap = VersionSnapshot(
        version=version,
        models=models or {},
        views=views or {},
    )
    snap.view_resolver = ViewResolver(views_list)
    return snap


@pytest.fixture
def old_snapshot():
    """Create a v18 snapshot with sale.order model."""
    return _make_snapshot(
        "18.0",
        models={
            "sale.order": _make_model(
                "sale.order",
                fields={
                    "name": FieldDef(name="name", field_type="Char", string="Order Reference", required=True),
                    "old_field": FieldDef(name="old_field", field_type="Float"),
                    "state": FieldDef(name="state", field_type="Selection", selection_keys=["draft", "sale", "done"]),
                },
                methods={
                    "action_confirm": MethodDef(
                        name="action_confirm",
                        parameters=[ParameterDef(name="self", kind="positional")],
                        calls_super=True,
                    ),
                },
                inherit_chain=["sale.order"],
                source_modules=["sale"],
            ),
        },
        views={
            "sale.view_order_form": ViewDef(
                xml_id="sale.view_order_form",
                model="sale.order",
                view_type="form",
                arch='<form string="Sale Order"><sheet><field name="name"/><field name="old_field"/></sheet></form>',
                field_references=["name", "old_field"],
            ),
        },
    )


@pytest.fixture
def new_snapshot():
    """Create a v19 snapshot with sale.order model (some changes)."""
    return _make_snapshot(
        "19.0",
        models={
            "sale.order": _make_model(
                "sale.order",
                fields={
                    "name": FieldDef(name="name", field_type="Char", string="Order Reference", required=True),
                    "new_field": FieldDef(name="new_field", field_type="Monetary"),
                    "state": FieldDef(
                        name="state",
                        field_type="Selection",
                        selection_keys=["draft", "sale", "done", "locked"],
                    ),
                },
                methods={
                    "action_confirm": MethodDef(
                        name="action_confirm",
                        parameters=[
                            ParameterDef(name="self", kind="positional"),
                            ParameterDef(name="force", kind="keyword", default="False"),
                        ],
                        calls_super=True,
                    ),
                },
                inherit_chain=["sale.order"],
                source_modules=["sale"],
            ),
            "sale.order.line": _make_model(
                "sale.order.line",
                source_modules=["sale"],
            ),
        },
        views={
            "sale.view_order_form": ViewDef(
                xml_id="sale.view_order_form",
                model="sale.order",
                view_type="form",
                arch='<form string="Sale Order"><sheet><field name="name"/><field name="new_field"/></sheet></form>',
                field_references=["name", "new_field"],
            ),
        },
    )


@pytest.fixture
def app_context(old_snapshot, new_snapshot):
    """Create an AppContext with pre-loaded snapshots."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = AppContext(
            snapshot_builder=SnapshotBuilder(),
            snapshot_store=SnapshotStore(),
            diff_engine=DeepDiffEngine(),
            source_path=Path(tmpdir),
            cache_dir=Path(tmpdir) / "cache",
            _snapshots={"18.0": old_snapshot, "19.0": new_snapshot},
        )
        yield ctx


# ---------------------------------------------------------------------------
# Version validation
# ---------------------------------------------------------------------------


class TestValidateVersion:
    def test_valid_version(self):
        assert _validate_version("18.0") == "18.0"
        assert _validate_version("19.0") == "19.0"

    def test_bare_major(self):
        assert _validate_version("18") == "18.0"

    def test_whitespace(self):
        assert _validate_version("  18.0  ") == "18.0"

    def test_invalid_version(self):
        with pytest.raises(ValueError, match="Unsupported"):
            _validate_version("99.0")


# ---------------------------------------------------------------------------
# Model suggestions
# ---------------------------------------------------------------------------


class TestSuggestModels:
    def test_prefix_match(self, old_snapshot):
        suggestions = _suggest_models("sale", old_snapshot)
        assert "sale.order" in suggestions

    def test_substring_match(self, new_snapshot):
        suggestions = _suggest_models("order", new_snapshot)
        assert any("order" in s for s in suggestions)

    def test_no_match(self, old_snapshot):
        suggestions = _suggest_models("zzz_nonexistent", old_snapshot)
        assert suggestions == []


# ---------------------------------------------------------------------------
# AppContext snapshot caching
# ---------------------------------------------------------------------------


class TestAppContext:
    def test_memory_cache_hit(self, app_context, old_snapshot):
        """Memory cache should return the pre-loaded snapshot."""
        result = app_context.get_snapshot("18.0")
        assert result is old_snapshot

    def test_missing_version(self, app_context):
        """Missing version source should raise FileNotFoundError."""
        with pytest.raises(FileNotFoundError, match="not found"):
            app_context.get_snapshot("14.0")

    def test_disk_cache(self, old_snapshot):
        """Disk cache should be used when memory cache misses."""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir) / "cache"
            cache_dir.mkdir()

            # Save snapshot to disk first
            store = SnapshotStore()
            store.save(old_snapshot, cache_dir / "18.0.json")

            ctx = AppContext(
                snapshot_builder=SnapshotBuilder(),
                snapshot_store=store,
                diff_engine=DeepDiffEngine(),
                source_path=Path(tmpdir),
                cache_dir=cache_dir,
            )

            result = ctx.get_snapshot("18.0")
            assert result.version == "18.0"
            assert "sale.order" in result.models


# ---------------------------------------------------------------------------
# Tool-level integration tests using AppContext directly
# ---------------------------------------------------------------------------


class TestDiffModelLogic:
    """Test the diff_model tool's core logic without running the MCP server."""

    def test_diff_model_both_exist(self, app_context):
        old = app_context.get_snapshot("18.0")
        new = app_context.get_snapshot("19.0")
        old_model = old.get_model("sale.order")
        new_model = new.get_model("sale.order")
        diff = app_context.diff_engine._diff_single_model(old_model, new_model)
        assert diff is not None
        assert diff.name == "sale.order"
        # old_field was removed, new_field was added
        assert "old_field" in diff.field_diffs.removed
        assert "new_field" in diff.field_diffs.added
        # state field was modified (selection_keys changed)
        assert "state" in diff.field_diffs.modified
        # action_confirm signature changed
        assert "action_confirm" in diff.method_diffs.modified

    def test_model_not_in_old(self, app_context):
        """sale.order.line is only in the new snapshot."""
        old = app_context.get_snapshot("18.0")
        new = app_context.get_snapshot("19.0")
        assert old.get_model("sale.order.line") is None
        assert new.get_model("sale.order.line") is not None

    def test_model_not_in_either(self, app_context):
        old = app_context.get_snapshot("18.0")
        new = app_context.get_snapshot("19.0")
        assert old.get_model("nonexistent.model") is None
        assert new.get_model("nonexistent.model") is None


class TestDiffFieldLogic:
    def test_field_attr_diff(self, app_context):
        old = app_context.get_snapshot("18.0")
        new = app_context.get_snapshot("19.0")
        old_model = old.get_model("sale.order")
        new_model = new.get_model("sale.order")
        old_field = old_model.fields["state"]
        new_field = new_model.fields["state"]
        diff = app_context.diff_engine._diff_field_attrs(old_field, new_field, old_model.methods, new_model.methods)
        assert diff is not None
        assert diff.selection_keys_changed is not None
        assert "locked" in diff.selection_keys_changed.added_keys

    def test_field_added(self, app_context):
        old = app_context.get_snapshot("18.0")
        new = app_context.get_snapshot("19.0")
        old_model = old.get_model("sale.order")
        new_model = new.get_model("sale.order")
        assert "new_field" not in old_model.fields
        assert "new_field" in new_model.fields

    def test_field_removed(self, app_context):
        old = app_context.get_snapshot("18.0")
        new = app_context.get_snapshot("19.0")
        old_model = old.get_model("sale.order")
        new_model = new.get_model("sale.order")
        assert "old_field" in old_model.fields
        assert "old_field" not in new_model.fields


class TestDiffViewLogic:
    def test_view_diff(self, app_context):
        old = app_context.get_snapshot("18.0")
        new = app_context.get_snapshot("19.0")
        xml_id = "sale.view_order_form"
        old_view = old.views[xml_id]
        new_view = new.views[xml_id]
        diff = app_context.diff_engine._diff_single_view(xml_id, old_view, new_view)
        assert diff is not None
        assert diff.arch_changed is True
        assert "old_field" in diff.fields_removed
        assert "new_field" in diff.fields_added


class TestResolveViewLogic:
    def test_resolve_base_view(self, app_context):
        snap = app_context.get_snapshot("18.0")
        resolver = snap.view_resolver
        xml_id = "sale.view_order_form"
        arch = resolver.resolve(xml_id)
        assert arch  # non-empty
        assert "name" in arch

    def test_inheritance_chain(self, app_context):
        snap = app_context.get_snapshot("18.0")
        resolver = snap.view_resolver
        chain = resolver.get_inheritance_chain("sale.view_order_form")
        assert chain[0] == "sale.view_order_form"


class TestGetModelLogic:
    def test_get_existing_model(self, app_context):
        snap = app_context.get_snapshot("18.0")
        model = snap.get_model("sale.order")
        assert model is not None
        assert model.name == "sale.order"
        assert "name" in model.fields

    def test_get_missing_model(self, app_context):
        snap = app_context.get_snapshot("18.0")
        model = snap.get_model("nonexistent.model")
        assert model is None


class TestParseModuleLogic:
    def test_parse_module(self, tmp_path):
        """Test parsing a minimal module."""
        # Create minimal module
        module_dir = tmp_path / "test_module"
        module_dir.mkdir()
        (module_dir / "__manifest__.py").write_text(
            "{'name': 'Test Module', 'version': '18.0.1.0.0', 'depends': ['base']}"
        )
        models_dir = module_dir / "models"
        models_dir.mkdir()
        (models_dir / "__init__.py").write_text("from . import test_model")
        (models_dir / "test_model.py").write_text(
            """
from odoo import models, fields

class TestModel(models.Model):
    _name = 'test.model'
    _description = 'Test Model'

    name = fields.Char(string='Name', required=True)
    value = fields.Float(string='Value')
"""
        )

        from sudoo.intelligence.module_parser import parse_module

        info = parse_module(module_dir)
        assert info.name == "test_module"
        assert info.manifest.name == "Test Module"
        assert "test.model" in info.models
        assert "name" in info.models["test.model"].fields


# ---------------------------------------------------------------------------
# Studio analysis logic tests
# ---------------------------------------------------------------------------


class TestStudioAnalyzerLogic:
    """Test Studio analyzer core logic using hand-crafted fixtures."""

    def test_studio_analysis_detects_broken_fields(self, app_context):
        """Studio fields referencing removed fields should be detected."""
        from sudoo.intelligence.db_introspect import StudioCustomizations, StudioFieldDef
        from sudoo.intelligence.studio_analyzer import StudioAnalyzer

        studio = StudioCustomizations(
            database="test_db",
            fields=[
                StudioFieldDef(
                    name="x_studio_old_ref",
                    model="sale.order",
                    field_type="Float",
                    related="old_field",
                ),
            ],
        )

        from_snap = app_context.get_snapshot("18.0")
        to_snap = app_context.get_snapshot("19.0")
        diff = app_context.diff_engine.diff(from_snap, to_snap)

        analyzer = StudioAnalyzer()
        report = analyzer.analyze(studio, from_snap, to_snap, diff)

        # old_field doesn't exist in v19
        assert len(report.impacts) >= 1
        assert any("old_field" in i.description for i in report.impacts)

    def test_studio_analysis_no_impacts_for_valid_refs(self, app_context):
        """Studio fields referencing existing fields should produce no impacts."""
        from sudoo.intelligence.db_introspect import StudioCustomizations, StudioFieldDef
        from sudoo.intelligence.studio_analyzer import StudioAnalyzer

        studio = StudioCustomizations(
            database="test_db",
            fields=[
                StudioFieldDef(
                    name="x_studio_name_copy",
                    model="sale.order",
                    field_type="Char",
                    related="name",
                ),
            ],
        )

        from_snap = app_context.get_snapshot("18.0")
        to_snap = app_context.get_snapshot("19.0")
        diff = app_context.diff_engine.diff(from_snap, to_snap)

        analyzer = StudioAnalyzer()
        report = analyzer.analyze(studio, from_snap, to_snap, diff)
        assert len(report.impacts) == 0

    def test_studio_view_broken_xpath(self, app_context):
        """Studio view with xpath targeting removed field should be detected."""
        from sudoo.intelligence.db_introspect import StudioCustomizations, StudioViewDef
        from sudoo.intelligence.studio_analyzer import StudioAnalyzer

        studio = StudioCustomizations(
            database="test_db",
            views=[
                StudioViewDef(
                    db_id=1,
                    name="test_view",
                    model="sale.order",
                    view_type="form",
                    arch_db='<data><xpath expr="//field[@name=\'old_field\']" position="after"><field name="x_test"/></xpath></data>',
                    inherit_xml_id="sale.view_order_form",
                    xml_id="studio.test_view",
                    xpath_expressions=["//field[@name='old_field']"],
                    field_references=["x_test"],
                    position_operations=[("//field[@name='old_field']", "after")],
                ),
            ],
        )

        from_snap = app_context.get_snapshot("18.0")
        to_snap = app_context.get_snapshot("19.0")
        diff = app_context.diff_engine.diff(from_snap, to_snap)

        analyzer = StudioAnalyzer()
        report = analyzer.analyze(studio, from_snap, to_snap, diff)

        # Should detect broken xpath (old_field not in v19 view)
        xpath_impacts = [i for i in report.impacts if i.category == "broken_xpath"]
        assert len(xpath_impacts) >= 1


# ---------------------------------------------------------------------------
# Knowledge resource tests
# ---------------------------------------------------------------------------


class TestKnowledgeResources:
    def test_knowledge_data_dir_exists(self):
        """Knowledge data directory should exist."""
        from sudoo.mcp.server import _KNOWLEDGE_DATA_DIR

        assert _KNOWLEDGE_DATA_DIR.is_dir()

    def test_knowledge_files_list(self):
        """Knowledge files list should contain expected entries."""
        from sudoo.mcp.server import _KNOWLEDGE_FILES

        assert "upgrade_process" in _KNOWLEDGE_FILES
        assert "studio_migration" in _KNOWLEDGE_FILES
        assert "migration_scripts" in _KNOWLEDGE_FILES


# ---------------------------------------------------------------------------
# Summarizer integration tests
# ---------------------------------------------------------------------------


class TestSummarizerLogic:
    """Test the summarizer's integration with AppContext."""

    def test_summarizer_on_app_context(self, app_context):
        """AppContext should have a summarizer."""
        assert app_context.summarizer is not None

    def test_summarize_model_basic(self, app_context):
        """Summarize a model from the snapshot."""
        snap = app_context.get_snapshot("18.0")
        model = snap.get_model("sale.order")
        assert model is not None
        result = app_context.summarizer.summarize_model(model, version="18.0")
        assert result.target_type == "model"
        assert result.target_key == "sale.order"
        # Without LLM, should get placeholder
        assert result.goal == "(LLM not available)"

    def test_summarize_method_basic(self, app_context):
        """Summarize a method from the snapshot."""
        snap = app_context.get_snapshot("18.0")
        model = snap.get_model("sale.order")
        method = model.methods["action_confirm"]
        result = app_context.summarizer.summarize_method(method, "sale.order", model, "18.0")
        assert result.target_type == "method"
        assert result.target_key == "sale.order.action_confirm"

    def test_summarize_field_trivial(self, app_context):
        """Trivial fields should get template summaries."""
        snap = app_context.get_snapshot("18.0")
        model = snap.get_model("sale.order")
        field = model.fields["name"]
        result = app_context.summarizer.summarize_field(field, "sale.order", version="18.0")
        assert result.target_type == "field"
        assert "Char" in result.goal

    def test_summarize_view_basic(self, app_context):
        """Summarize a view from the snapshot."""
        snap = app_context.get_snapshot("18.0")
        view = snap.views["sale.view_order_form"]
        result = app_context.summarizer.summarize_view(view, version="18.0")
        assert result.target_type == "view"
        assert result.target_key == "sale.view_order_form"
