"""Where sudoo keeps its data and finds the Odoo source: the same places for the server and for the commands."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from sudoo.config import get_config

_VERSION_FOLDER = re.compile(r"(saas-)?\d+\.\d+")


def snapshot_folder() -> Path:
    """The folder with the snapshots, ``<version>.sqlite``."""
    given = os.environ.get("SUDOO_CACHE_DIR", "").strip()
    if given:
        return Path(given).expanduser()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "sudoo" / "snapshots_v4"


def version_folders(folder: Path) -> list[str]:
    """The Odoo versions in a source folder. It has one folder per version, such as 19.0/odoo."""
    if not folder.is_dir():
        return []
    return sorted(path.name for path in folder.iterdir() if path.is_dir() and _VERSION_FOLDER.fullmatch(path.name))


def source_folder() -> Path | None:
    """The local Odoo source: ODOO_SOURCE_PATH, else the first usual place that has a version in it."""
    given = os.environ.get("ODOO_SOURCE_PATH", "").strip()
    if given and Path(given).expanduser().is_dir():
        return Path(given).expanduser()
    usual = (get_config().odoo_source_path, Path.home() / "work" / "src" / "odoo")
    return next((folder for folder in usual if version_folders(folder)), None)


def sudoo_command() -> str:
    """How to call sudoo in a terminal. ``uvx`` starts the server without installing a ``sudoo`` command."""
    return "uvx sudoo" if "archive-v0" in Path(sys.prefix).parts else "sudoo"
