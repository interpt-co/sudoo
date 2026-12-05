"""Tests for migration script generator."""

from pathlib import Path

import pytest

from sudoo.intelligence.module_parser import ManifestData, ModuleInfo
from sudoo.knowledge.loader import FieldRename, VersionChanges, ViewChange
from sudoo.migration.analyzer import MigrationImpact, MigrationReport
from sudoo.migration.script_generator import ScriptGenerator


@pytest.fixture
def sample_report():
    """Create a sample migration report."""
    module_info = ModuleInfo(
        name="test_module",
        path=Path("/tmp/test_module"),
        manifest=ManifestData(name="Test", version="17.0.1.0.0"),
    )

    knowledge = VersionChanges(
        from_version="17.0",
        to_version="18.0",
        field_renames=[FieldRename(model="sale.order", old="tax_id", new="tax_ids")],
        view_changes=[ViewChange(type="element_rename", old="<tree>", new="<list>")],
    )

    return MigrationReport(
        module_name="test_module",
        from_version="17.0",
        to_version="18.0",
        module_info=module_info,
        knowledge=knowledge,
        impacts=[
            MigrationImpact(
                category="field_rename",
                severity="high",
                description="tax_id -> tax_ids",
                auto_fixable=True,
            ),
            MigrationImpact(
                category="view_change",
                severity="medium",
                description="<tree> deprecated, uses tree tag",
                auto_fixable=True,
            ),
        ],
    )


class TestScriptGenerator:
    def test_generate_returns_scripts(self, sample_report):
        gen = ScriptGenerator()
        scripts = gen.generate(sample_report, dry_run=True)
        assert isinstance(scripts, dict)

    def test_generate_pre_migrate(self, sample_report):
        gen = ScriptGenerator()
        scripts = gen.generate(sample_report, dry_run=True)

        pre_scripts = {k: v for k, v in scripts.items() if "pre-migrate" in str(k)}
        assert len(pre_scripts) >= 1

        pre_content = list(pre_scripts.values())[0]
        assert "Pre-migration" in pre_content
        assert "sudoo" in pre_content

    def test_generate_version_bump(self, sample_report):
        gen = ScriptGenerator()
        scripts = gen.generate(sample_report, dry_run=True)

        # Check that scripts are under the correct version directory
        for path in scripts:
            if "migrations" in str(path):
                assert "18.0" in str(path)

    def test_generate_empty_report(self):
        report = MigrationReport(
            module_name="empty",
            from_version="17.0",
            to_version="18.0",
        )
        gen = ScriptGenerator()
        scripts = gen.generate(report, dry_run=True)
        assert scripts == {}

    def test_scripts_only_flag(self, sample_report):
        gen = ScriptGenerator()
        scripts = gen.generate(sample_report, scripts_only=True)
        # scripts_only should NOT include __manifest__.py
        manifest_scripts = {k: v for k, v in scripts.items() if "__manifest__" in str(k)}
        assert len(manifest_scripts) == 0

    def test_script_content_has_migrate_function(self, sample_report):
        gen = ScriptGenerator()
        scripts = gen.generate(sample_report, dry_run=True)
        for content in scripts.values():
            assert "def migrate(cr, version):" in content
