"""Tests for sources dependency resolution service."""

from unittest.mock import MagicMock, patch

import pytest
import typer


class TestSourcesExist:
    """Tests for sources_exist function."""

    def test_returns_true_when_odoo_dir_exists(self, mock_config, temp_dir):
        from sudoo.services.sources import sources_exist

        odoo_dir = temp_dir / "odoo" / "16.0" / "odoo"
        odoo_dir.mkdir(parents=True)

        assert sources_exist("16.0") is True

    def test_returns_false_when_odoo_dir_missing(self, mock_config, temp_dir):
        from sudoo.services.sources import sources_exist

        assert sources_exist("16.0") is False

    def test_returns_false_when_version_dir_exists_but_no_odoo(self, mock_config, temp_dir):
        from sudoo.services.sources import sources_exist

        version_dir = temp_dir / "odoo" / "16.0"
        version_dir.mkdir(parents=True)

        assert sources_exist("16.0") is False


class TestEnsureSources:
    """Tests for ensure_sources function."""

    def test_skips_pull_when_sources_exist(self, mock_config, temp_dir):
        from sudoo.services.sources import ensure_sources

        odoo_dir = temp_dir / "odoo" / "16.0" / "odoo"
        odoo_dir.mkdir(parents=True)

        with patch("sudoo.services.git.pull_odoo_repos") as mock_pull:
            result = ensure_sources("16.0")
            mock_pull.assert_not_called()

        assert result == temp_dir / "odoo" / "16.0"

    def test_pulls_when_sources_missing(self, mock_config, temp_dir):
        from sudoo.services.sources import ensure_sources

        with patch("sudoo.services.git.pull_odoo_repos") as mock_pull:
            result = ensure_sources("16.0")
            mock_pull.assert_called_once_with("16.0", repos=None)

        assert result == temp_dir / "odoo" / "16.0"

    def test_passes_repos_to_pull(self, mock_config, temp_dir):
        from sudoo.services.sources import ensure_sources

        with patch("sudoo.services.git.pull_odoo_repos") as mock_pull:
            ensure_sources("16.0", repos=["odoo"])
            mock_pull.assert_called_once_with("16.0", repos=["odoo"])


class TestEnsureKnowledgeBase:
    """Tests for ensure_knowledge_base function."""

    def test_skips_generation_when_kb_exists(self, mock_config, temp_dir):
        from sudoo.services.sources import ensure_knowledge_base

        kb_dir = temp_dir / "knowledge"
        kb_dir.mkdir(parents=True)
        kb_file = kb_dir / "16.0_to_17.0.yaml"
        kb_file.write_text("version: {from: '16.0', to: '17.0'}")

        with patch("sudoo.services.git.pull_odoo_repos") as mock_pull:
            result = ensure_knowledge_base("16.0", "17.0")
            mock_pull.assert_not_called()

        assert result == kb_file

    def test_generates_kb_when_missing(self, mock_config, temp_dir):
        from sudoo.services.sources import ensure_knowledge_base

        mock_generator = MagicMock()
        mock_generator_cls = MagicMock(return_value=mock_generator)
        mock_generator.generate.return_value = temp_dir / "knowledge" / "16.0_to_17.0.yaml"

        with (
            patch("sudoo.services.git.pull_odoo_repos") as mock_pull,
            patch("sudoo.knowledge.generator.KnowledgeGenerator", mock_generator_cls),
        ):
            ensure_knowledge_base("16.0", "17.0")

            # ensure_sources called for both versions (sources don't exist, so pull is called)
            assert mock_pull.call_count == 2
            mock_generator_cls.assert_called_once_with(temp_dir / "odoo_src")
            mock_generator.generate.assert_called_once_with("16.0", "17.0")

    def test_skips_pull_when_sources_already_exist(self, mock_config, temp_dir):
        from sudoo.services.sources import ensure_knowledge_base

        # Create sources for both versions
        (temp_dir / "odoo" / "16.0" / "odoo").mkdir(parents=True)
        (temp_dir / "odoo" / "17.0" / "odoo").mkdir(parents=True)

        mock_generator = MagicMock()
        mock_generator_cls = MagicMock(return_value=mock_generator)
        mock_generator.generate.return_value = temp_dir / "knowledge" / "16.0_to_17.0.yaml"

        with (
            patch("sudoo.services.git.pull_odoo_repos") as mock_pull,
            patch("sudoo.knowledge.generator.KnowledgeGenerator", mock_generator_cls),
        ):
            ensure_knowledge_base("16.0", "17.0")

            mock_pull.assert_not_called()
            mock_generator.generate.assert_called_once_with("16.0", "17.0")

    def test_uses_config_source_path(self, mock_config, temp_dir):
        from sudoo.services.sources import ensure_knowledge_base

        mock_generator = MagicMock()
        mock_generator_cls = MagicMock(return_value=mock_generator)
        mock_generator.generate.return_value = temp_dir / "knowledge" / "18.0_to_19.0.yaml"

        with (
            patch("sudoo.services.git.pull_odoo_repos"),
            patch("sudoo.knowledge.generator.KnowledgeGenerator", mock_generator_cls),
        ):
            ensure_knowledge_base("18.0", "19.0")
            mock_generator_cls.assert_called_once_with(mock_config.odoo_source_path)


class TestResolveVersions:
    """Tests for _resolve_versions helper in migrate commands."""

    def test_detects_version_from_manifest(self, tmp_path):
        from sudoo.commands.migrate import _resolve_versions

        manifest = tmp_path / "__manifest__.py"
        manifest.write_text("{'name': 'Test', 'version': '16.0.1.0.0'}")

        from_v, to_v = _resolve_versions(tmp_path, "", "")
        assert from_v == "16.0"
        assert to_v == "17.0"

    def test_preserves_explicit_versions(self, tmp_path):
        from sudoo.commands.migrate import _resolve_versions

        manifest = tmp_path / "__manifest__.py"
        manifest.write_text("{'name': 'Test', 'version': '16.0.1.0.0'}")

        from_v, to_v = _resolve_versions(tmp_path, "14.0", "16.0")
        assert from_v == "14.0"
        assert to_v == "16.0"

    def test_auto_detects_from_and_defaults_to(self, tmp_path):
        from sudoo.commands.migrate import _resolve_versions

        manifest = tmp_path / "__manifest__.py"
        manifest.write_text("{'name': 'Test', 'version': '18.0.2.0.1'}")

        from_v, to_v = _resolve_versions(tmp_path, "", "")
        assert from_v == "18.0"
        assert to_v == "19.0"

    def test_exits_when_no_manifest_and_no_versions(self, tmp_path):
        from sudoo.commands.migrate import _resolve_versions

        with pytest.raises(typer.Exit):
            _resolve_versions(tmp_path, "", "")

    def test_uses_openerp_manifest(self, tmp_path):
        from sudoo.commands.migrate import _resolve_versions

        manifest = tmp_path / "__openerp__.py"
        manifest.write_text("{'name': 'Legacy', 'version': '8.0.1.0.0'}")

        from_v, to_v = _resolve_versions(tmp_path, "", "")
        assert from_v == "8.0"
        assert to_v == "9.0"

    def test_explicit_to_version_preserved(self, tmp_path):
        from sudoo.commands.migrate import _resolve_versions

        manifest = tmp_path / "__manifest__.py"
        manifest.write_text("{'name': 'Test', 'version': '16.0.1.0.0'}")

        from_v, to_v = _resolve_versions(tmp_path, "", "18.0")
        assert from_v == "16.0"
        assert to_v == "18.0"


class TestReadManifest:
    """Tests for _read_manifest helper."""

    def test_reads_manifest(self, tmp_path):
        from sudoo.commands.migrate import _read_manifest

        manifest = tmp_path / "__manifest__.py"
        manifest.write_text("{'name': 'Test Module', 'version': '16.0.1.0.0', 'depends': ['base']}")

        result = _read_manifest(tmp_path)
        assert result is not None
        assert result["name"] == "Test Module"
        assert result["version"] == "16.0.1.0.0"

    def test_returns_none_when_no_manifest(self, tmp_path):
        from sudoo.commands.migrate import _read_manifest

        result = _read_manifest(tmp_path)
        assert result is None

    def test_reads_openerp_manifest(self, tmp_path):
        from sudoo.commands.migrate import _read_manifest

        manifest = tmp_path / "__openerp__.py"
        manifest.write_text("{'name': 'Legacy'}")

        result = _read_manifest(tmp_path)
        assert result is not None
        assert result["name"] == "Legacy"
