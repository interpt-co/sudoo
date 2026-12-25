"""Tests for sources dependency resolution service."""

from unittest.mock import patch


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
