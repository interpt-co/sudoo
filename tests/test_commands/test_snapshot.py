"""Tests for the snapshot CLI commands."""

import json

from sudoo.intelligence.module_parser import FieldDef
from sudoo.intelligence.snapshot import ModelSnapshot, SnapshotBuilder, SnapshotStore, VersionSnapshot


class TestSnapshotStore:
    """Test snapshot save/load round-trip."""

    def test_save_and_load(self, tmp_path):
        snapshot = VersionSnapshot(version="19.0")
        snapshot.models["test.model"] = ModelSnapshot(
            name="test.model",
            fields={"name": FieldDef(name="name", field_type="Char", required=True)},
            source_modules=["test_module"],
        )

        store = SnapshotStore()
        output_path = tmp_path / "19.0.json"
        store.save(snapshot, output_path)

        assert output_path.exists()
        assert output_path.stat().st_size > 0

        loaded = store.load(output_path)
        assert loaded.version == "19.0"
        assert "test.model" in loaded.models
        assert loaded.models["test.model"].fields["name"].field_type == "Char"
        assert loaded.models["test.model"].fields["name"].required is True

    def test_snapshot_is_valid_json(self, tmp_path):
        snapshot = VersionSnapshot(version="18.0")
        store = SnapshotStore()
        output_path = tmp_path / "18.0.json"
        store.save(snapshot, output_path)

        data = json.loads(output_path.read_text())
        assert data["version"] == "18.0"
        assert "models" in data
        assert "views" in data


class TestSnapshotBuilder:
    """Test building snapshots from a minimal addon structure."""

    def test_build_minimal_addon(self, tmp_path):
        # Create a minimal Odoo source structure
        version_dir = tmp_path / "19.0"
        addons_dir = version_dir / "addons"
        module_dir = addons_dir / "test_module"
        module_dir.mkdir(parents=True)

        (module_dir / "__manifest__.py").write_text("{'name': 'Test', 'version': '19.0.1.0.0', 'depends': ['base']}")
        (module_dir / "__init__.py").write_text("from . import models")

        models_dir = module_dir / "models"
        models_dir.mkdir()
        (models_dir / "__init__.py").write_text("from . import test_model")
        (models_dir / "test_model.py").write_text("""
from odoo import models, fields

class TestModel(models.Model):
    _name = 'test.model'
    _description = 'Test'
    name = fields.Char(required=True)
""")

        builder = SnapshotBuilder()
        snapshot = builder.build(version_dir, "19.0")

        assert snapshot.version == "19.0"
        assert "test.model" in snapshot.models
        assert "test_module" in snapshot.modules
