"""Path utilities for sudoo."""

from pathlib import Path

from sudoo.config import get_config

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
    return get_repos_path() / version


def get_odoo_bin_path(version: str) -> Path:
    """Get the path to odoo-bin for a specific version."""
    version_path = get_version_path(version)
    return version_path / "odoo" / "odoo-bin"


def get_filestore_path(database: str) -> Path:
    """Get the path to the filestore for a database."""
    return Path("~/.local/share/Odoo/filestore").expanduser() / database


def is_addon_path(path: Path) -> bool:
    """Check if a path is an Odoo addons directory."""
    if not path.is_dir():
        return False

    # Check if any subdirectory contains a manifest file
    for item in path.iterdir():
        if item.is_dir():
            for manifest_name in ODOO_MANIFEST_NAMES:
                if (item / manifest_name).is_file():
                    return True
    return False


def list_modules(path: Path) -> list[str]:
    """List Odoo modules in a directory."""
    if not path.is_dir():
        return []

    modules = []
    for item in path.iterdir():
        if item.is_dir():
            for manifest_name in ODOO_MANIFEST_NAMES:
                if (item / manifest_name).is_file():
                    modules.append(item.name)
                    break
    return modules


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

    # Check subdirectories
    for item in base_path.iterdir():
        if item.is_dir() and not item.name.startswith("."):
            addon_paths.extend(find_addon_paths_recursive(item))

    return addon_paths


def get_cwd_addon_paths() -> list[Path]:
    """Get addon paths from the current working directory."""
    cwd = Path.cwd()
    return find_addon_paths_recursive(cwd)


def resolve_path(path: str | Path) -> Path:
    """Resolve a path, expanding user and making absolute."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.resolve()
