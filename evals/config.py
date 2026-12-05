"""Configuration for the Sudoo MCP effectiveness benchmark harness."""

from __future__ import annotations

import os
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

SUDOO_REPO_ROOT = Path(__file__).resolve().parent.parent
EVALS_ROOT = Path(__file__).resolve().parent
TASKS_DIR = EVALS_ROOT / "tasks"
RESULTS_DIR = EVALS_ROOT / "results"
EVAL_DATA_DIR = Path(os.environ.get("SUDOO_EVAL_DATA_DIR", "/tmp/sudoo_eval_data"))

ODOO_SOURCE_ROOT = Path(os.environ.get("ODOO_SOURCE_PATH", str(Path.home() / "work" / "src" / "odoo"))).expanduser()
UPGRADE_UTIL_PATH = Path(
    os.environ.get("ODOO_UPGRADE_UTIL_PATH", str(Path.home() / "work" / "src" / "upgrade-util" / "src"))
).expanduser()

PYENV_VERSIONS_DIR = Path.home() / ".pyenv" / "versions"
SUDOO_PYTHON = (
    PYENV_VERSIONS_DIR / "sudoo" / "bin" / "python"
    if (PYENV_VERSIONS_DIR / "sudoo" / "bin" / "python").is_file()
    else Path(sys.executable)
)
SUDOO_MCP_BIN = (
    PYENV_VERSIONS_DIR / "sudoo" / "bin" / "sudoo-mcp"
    if (PYENV_VERSIONS_DIR / "sudoo" / "bin" / "sudoo-mcp").is_file()
    else None
)

# Core Community modules pre-installed into each template DB so task installs take seconds.
DEFAULT_TEMPLATE_MODULES = [
    "base",
    "web",
    "mail",
    "sale_management",
    "stock",
    "account",
    "project",
]


@dataclass(frozen=True)
class OdooRuntimeConfig:
    """Local runtime paths and Postgres template DB for one Odoo major version."""

    version: str
    python_bin: Path
    odoo_bin: Path
    addons_paths: tuple[Path, ...]
    template_db: str
    data_dir: Path

    @property
    def addons_path_arg(self) -> str:
        return ",".join(str(p) for p in self.addons_paths if p.is_dir())


def get_odoo_runtime(version: str) -> OdooRuntimeConfig:
    """Resolve local Odoo python, odoo-bin, addons paths, and template DB for a version."""
    v = version.strip()
    if v.isdigit():
        v = f"{v}.0"

    python_bin = PYENV_VERSIONS_DIR / f"odoo_{v}" / "bin" / "python"
    version_root = ODOO_SOURCE_ROOT / v
    odoo_bin = version_root / "odoo" / "odoo-bin"

    candidate_addons = [
        version_root / "odoo" / "addons",
        version_root / "enterprise",
    ]
    addons_paths = tuple(p for p in candidate_addons if p.is_dir())

    db_slug = v.replace(".", "_")
    return OdooRuntimeConfig(
        version=v,
        python_bin=python_bin,
        odoo_bin=odoo_bin,
        addons_paths=addons_paths,
        template_db=f"sudoo_eval_tpl_{db_slug}",
        data_dir=EVAL_DATA_DIR / f"filestore_{db_slug}",
    )


def find_free_port() -> int:
    """Allocate an ephemeral local TCP port for isolated odoo-bin invocations."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


SUPPORTED_EVAL_VERSIONS = ("18.0", "19.0", "20.0")
