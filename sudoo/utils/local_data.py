"""Where sudoo keeps its data and finds the Odoo source: the same places for the server and for the commands."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from sudoo.config import get_config

_VERSION_FOLDER = re.compile(r"(saas-)?\d+\.\d+")
# What `uvx --from` and `uv tool install` get: the current version in the public repository. The README, smithery.yaml
# and every hint below name the same address.
PACKAGE = "https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip"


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


def package_with(extra: str) -> str:
    """sudoo with the packages of an extra, as an argument for uvx, uv or pip in a terminal."""
    return f'"sudoo[{extra}] @ {PACKAGE}"'


def sudoo_command() -> str:
    """How to call sudoo in a terminal. ``uvx`` starts the server without installing a ``sudoo`` command."""
    return f"uvx --from {PACKAGE} sudoo" if "archive-v0" in Path(sys.prefix).parts else "sudoo"


def data_command(action: str, version: str, folder: Path, *options: str) -> str:
    """The command that puts the data of a version into the folder that this program reads.

    It always names the folder: a terminal does not know the settings of the app that started the server.
    """
    arguments = ["snapshot", action, version, *options, "--output", str(folder)]
    text = subprocess.list2cmdline(arguments) if os.name == "nt" else shlex.join(arguments)
    return f"{sudoo_command()} {text}"
