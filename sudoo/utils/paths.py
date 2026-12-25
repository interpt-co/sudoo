"""Path utilities for sudoo."""

import os
import sys
from pathlib import Path

from sudoo.config import get_config
from sudoo.utils.version import parse_version

# Odoo manifest file names
ODOO_MANIFEST_NAMES = ("__manifest__.py", "__openerp__.py")

# Standard Odoo addon paths relative to version directory
ODOO_ADDON_PATHS = (
    "odoo/addons",
    "odoo/odoo/addons",
    "enterprise",
    "design-themes",
)


def get_repos_path() -> Path:
    """Get the path to Odoo repositories."""
    return get_config().repos_path


def get_version_path(version: str) -> Path:
    """Get the path to a specific Odoo version directory."""
    return get_repos_path() / parse_version(version).branch


def get_odoo_bin_path(version: str) -> Path:
    """Get the path to odoo-bin for a specific version."""
    version_path = get_version_path(version)
    return version_path / "odoo" / "odoo-bin"


def get_filestore_path(database: str) -> Path:
    """The folder in which Odoo keeps the files of a database, unless its own settings name another one."""
    if sys.platform == "darwin":
        data = "~/Library/Application Support"
    else:
        data = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(data).expanduser() / "Odoo" / "filestore" / database


def _folders_in(path: Path) -> list[Path]:
    """The folders in a folder, without those that this user may not open, such as the data of a Docker volume."""
    try:
        return [item for item in path.iterdir() if os.path.isdir(item) and os.access(item, os.R_OK | os.X_OK)]
    except OSError:
        return []


def is_addon_path(path: Path) -> bool:
    """Check if a path is an Odoo addons directory: one of its folders contains a manifest."""
    return any(os.path.isfile(item / name) for item in _folders_in(path) for name in ODOO_MANIFEST_NAMES)


def get_addons_paths(version: str, extra_paths: list[Path] | None = None) -> list[Path]:
    """Get all addons paths for a specific Odoo version."""
    version_path = get_version_path(version)
    paths = []

    # Add standard Odoo addon paths
    for addon_path in ODOO_ADDON_PATHS:
        full_path = version_path / addon_path
        if full_path.is_dir():
            paths.append(full_path)

    # Add extra paths
    if extra_paths:
        for path in extra_paths:
            if path.is_dir() and is_addon_path(path):
                paths.append(path)

    return paths


def find_addon_paths_recursive(base_path: Path) -> list[Path]:
    """Find all addon paths recursively under a base path."""
    addon_paths: list[Path] = []

    if not base_path.is_dir():
        return addon_paths

    # Check if base_path itself is an addon path
    if is_addon_path(base_path):
        addon_paths.append(base_path)

    # Check subdirectories. The Odoo sources of other versions can be below the home folder and must not mix with this
    # one.
    for item in _folders_in(base_path):
        if not item.name.startswith(".") and item != get_repos_path():
            addon_paths.extend(find_addon_paths_recursive(item))

    return addon_paths


def get_cwd_addon_paths() -> list[Path]:
    """Get addon paths from the current working directory."""
    cwd = Path.cwd()
    return find_addon_paths_recursive(cwd)
