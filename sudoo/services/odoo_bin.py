"""Odoo-bin wrapper service."""

import shlex
import subprocess
from pathlib import Path

from sudoo.config import get_config
from sudoo.exceptions import OdooBinNotFound, OdooError
from sudoo.services.venv import ensure_venv, get_python_bin
from sudoo.utils.paths import get_addons_paths, get_cwd_addon_paths, get_odoo_bin_path
from sudoo.utils.terminal import info


def build_system_command(
    database: str,
    subcommand: str | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
    include_cwd: bool = True,
) -> list[str]:
    """Build an odoo command line using the system-installed odoo binary."""
    config = get_config()
    cmd = ["odoo"]

    if subcommand:
        cmd.append(subcommand)

    cmd.extend(["-d", database])

    # Database connection parameters from config
    if config.pg_host:
        cmd.extend(["--db_host", config.pg_host])
    if config.pg_port:
        cmd.extend(["--db_port", str(config.pg_port)])
    if config.pg_user:
        cmd.extend(["--db_user", config.pg_user])
    if config.pg_password:
        cmd.extend(["--db_password", config.pg_password])

    all_addons: list[str] = []
    if config.system_addons_path:
        all_addons.extend(p.strip() for p in config.system_addons_path.split(",") if p.strip())
    if addons:
        all_addons.extend(str(p) for p in addons)
    if include_cwd:
        all_addons.extend(str(p) for p in get_cwd_addon_paths())
    if all_addons:
        cmd.extend(["--addons-path", ",".join(all_addons)])

    if extra_args:
        cmd.extend(extra_args)

    return cmd


def get_odoo_bin(version: str) -> Path:
    """Get the path to odoo-bin, raising if not found."""
    odoo_bin = get_odoo_bin_path(version)
    if not odoo_bin.is_file():
        raise OdooBinNotFound(
            f"odoo-bin not found at {odoo_bin}. Run 'sudoo pull {version}' to clone the Odoo repositories."
        )
    return odoo_bin


def build_command(
    version: str,
    database: str,
    subcommand: str | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
    include_cwd: bool = True,
) -> list[str]:
    """Build the odoo-bin command line."""
    # Get Python binary from venv
    python_bin = get_python_bin(version)
    if not python_bin.is_file():
        raise OdooError(f"Python not found in virtualenv for {version}")

    # Get odoo-bin path
    odoo_bin = get_odoo_bin(version)

    # Build addons paths
    all_addons: list[Path] = []

    # Standard Odoo addons
    all_addons.extend(get_addons_paths(version))

    # Extra addons from arguments
    if addons:
        all_addons.extend(addons)

    # Addons from current working directory
    if include_cwd:
        all_addons.extend(get_cwd_addon_paths())

    # Build command
    cmd = [str(python_bin), str(odoo_bin)]

    if subcommand:
        cmd.append(subcommand)

    cmd.extend(["-d", database])
    cmd.extend(["--addons-path", ",".join(str(p) for p in all_addons)])

    if extra_args:
        cmd.extend(extra_args)

    return cmd


def run_odoo(
    version: str,
    database: str,
    subcommand: str | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
    capture_output: bool = False,
    print_command: bool = True,
) -> subprocess.CompletedProcess:
    """
    Run odoo-bin with the specified arguments.

    This ensures the virtualenv exists and runs odoo-bin with the correct
    Python interpreter and addons paths.
    """
    config = get_config()

    if config.system_odoo:
        cmd = build_system_command(
            database=database,
            subcommand=subcommand,
            addons=addons,
            extra_args=extra_args,
        )
    else:
        # Ensure sources exist (auto-pull if missing)
        from sudoo.services.sources import ensure_sources

        ensure_sources(version)

        # Ensure virtualenv exists
        ensure_venv(version)

        cmd = build_command(
            version=version,
            database=database,
            subcommand=subcommand,
            addons=addons,
            extra_args=extra_args,
        )

    if print_command:
        info(f"Running: {shlex.join(cmd)}")

    return subprocess.run(
        cmd,
        check=False,
        capture_output=capture_output,
    )


def run_server(
    version: str,
    database: str,
    port: int | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    """Run the Odoo server."""
    config = get_config()
    args = extra_args or []

    if port is None:
        port = config.default_port

    args.extend(["--http-port", str(port)])

    return run_odoo(
        version=version,
        database=database,
        addons=addons,
        extra_args=args,
    )


def run_shell(
    version: str,
    database: str,
    addons: list[Path] | None = None,
) -> subprocess.CompletedProcess:
    """Run the Odoo shell."""
    return run_odoo(
        version=version,
        database=database,
        subcommand="shell",
        addons=addons,
    )


def run_tests(
    version: str,
    database: str,
    modules: list[str] | None = None,
    tags: list[str] | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    """Run Odoo tests."""
    args = extra_args or []
    args.extend(["--test-enable", "--stop-after-init"])

    if modules:
        args.extend(["-i", ",".join(modules)])

    if tags:
        args.extend(["--test-tags", ",".join(tags)])

    return run_odoo(
        version=version,
        database=database,
        addons=addons,
        extra_args=args,
    )


def init_database(
    version: str,
    database: str,
    modules: list[str] | None = None,
    demo: bool = True,
    language: str = "en_US",
) -> subprocess.CompletedProcess:
    """Initialize a new database with Odoo."""
    args = ["--init", ",".join(modules or ["base"]), "--stop-after-init"]

    if not demo:
        args.append("--without-demo=all")

    args.extend(["--load-language", language])

    return run_odoo(
        version=version,
        database=database,
        extra_args=args,
    )
