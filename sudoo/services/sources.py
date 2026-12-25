"""Odoo source dependency resolution."""

from pathlib import Path

from sudoo.utils.paths import get_version_path
from sudoo.utils.terminal import info


def sources_exist(version: str) -> bool:
    """Check if Odoo source repos exist for a version."""
    return (get_version_path(version) / "odoo").is_dir()


def ensure_sources(version: str, repos: list[str] | None = None) -> Path:
    """Ensure Odoo sources exist, auto-pulling if missing.

    Returns the version path.
    """
    version_path = get_version_path(version)
    if sources_exist(version):
        return version_path

    info(f"Odoo {version} sources not found, pulling...")
    from sudoo.services.git import pull_odoo_repos

    pull_odoo_repos(version, repos=repos)
    return version_path
