"""Odoo-bin wrapper service."""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from sudoo.config import SudooConfig, get_config
from sudoo.exceptions import OdooBinNotFound, OdooError
from sudoo.services.sources import ensure_sources
from sudoo.services.venv import ensure_venv, get_python_bin
from sudoo.utils.paths import get_addons_paths, get_cwd_addon_paths, get_odoo_bin_path
from sudoo.utils.terminal import info, warning
from sudoo.utils.version import parse_version

# The last line of every test run, in all versions: "0 failed, 0 error(s) of 12 tests when loading database 'demo'"
_TESTS_RUN = re.compile(rb"error\(s\) of (\d+) tests when loading database")


def get_odoo_bin(version: str) -> Path:
    """Get the path to odoo-bin, raising if not found."""
    odoo_bin = get_odoo_bin_path(version)
    if not odoo_bin.is_file():
        raise OdooBinNotFound(
            f"odoo-bin not found at {odoo_bin}. Run 'sudoo pull {version}' to clone the Odoo repositories."
        )
    return odoo_bin


def prepare_odoo(version: str) -> None:
    """Make an Odoo version ready to start: its source, its Python environment and the packages it needs."""
    if get_config().system_odoo:
        return
    ensure_sources(version)
    get_odoo_bin(version)
    ensure_venv(version)


def get_addon_folders(version: str, addons: list[Path] | None = None) -> list[Path]:
    """The folders in which Odoo finds modules: its own, the given ones, and those below the current folder."""
    config = get_config()
    if config.system_odoo:
        own = [Path(p.strip()) for p in config.system_addons_path.split(",") if p.strip()]
    else:
        own = get_addons_paths(version)
    return [*own, *(addons or []), *get_cwd_addon_paths()]


def connection_args(with_user: bool = True) -> list[str]:
    """The options that make Odoo open the same PostgreSQL server as sudoo."""
    config = get_config()
    args = []
    if config.pg_host:
        args.extend(["--db_host", config.pg_host])
    if config.pg_port:
        args.extend(["--db_port", str(config.pg_port)])
    if config.pg_user and with_user:
        args.extend(["--db_user", config.pg_user])
    if config.pg_password and with_user:
        args.extend(["--db_password", config.pg_password])
    return args


def _has_own_server(config: SudooConfig, with_user: bool) -> bool:
    """Whether the settings name a PostgreSQL server. Without one, the settings of Odoo itself (~/.odoorc) count."""
    default = SudooConfig()
    keys = ["pg_host", "pg_port", *(["pg_user", "pg_password"] if with_user else [])]
    return any(getattr(config, key) != getattr(default, key) for key in keys)


def build_command(
    version: str,
    database: str,
    subcommand: str | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
) -> list[str]:
    """Build the Odoo command line, for the installed Odoo or for the source of a version."""
    config = get_config()
    if config.system_odoo:
        cmd = ["odoo"]
    else:
        python_bin = get_python_bin(version)
        if not python_bin.is_file():
            raise OdooError(f"Python not found in virtualenv for {version}")
        cmd = [str(python_bin), str(get_odoo_bin(version))]

    if subcommand:
        cmd.append(subcommand)

    cmd.extend(["-d", database])
    # The server of Odoo stops when it is started as the PostgreSQL user postgres. Its other commands do not.
    with_user = subcommand is not None or config.pg_user != "postgres"
    if not with_user:
        warning(
            "Odoo refuses to run as the PostgreSQL user 'postgres' of sudoo.cfg, so it takes the user from its own "
            "settings (~/.odoorc). If it cannot connect, create another user with 'createuser --createdb --pwprompt "
            "odoo' and put its name and password in sudoo.cfg."
        )
    if config.system_odoo or _has_own_server(config, with_user):
        cmd.extend(connection_args(with_user))

    folders = get_addon_folders(version, addons)
    if folders:
        cmd.extend(["--addons-path", ",".join(str(p) for p in folders)])

    return [*cmd, *(extra_args or [])]


def _show(cmd: list[str]) -> None:
    """Say which command runs, without the password in it."""
    shown = ["***" if before == "--db_password" else part for before, part in zip(["", *cmd], cmd)]
    info(f"Running: {shlex.join(shown)}")


def run_odoo(
    version: str,
    database: str,
    subcommand: str | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    """
    Run odoo-bin with the specified arguments.

    This ensures the virtualenv exists and runs odoo-bin with the correct
    Python interpreter and addons paths.
    """
    prepare_odoo(version)
    cmd = build_command(version, database, subcommand, addons, extra_args)
    _show(cmd)
    return subprocess.run(cmd, check=False)


def run_server(
    version: str,
    database: str,
    port: int | None = None,
    addons: list[Path] | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess:
    """Run the Odoo server."""
    if port is None:
        port = get_config().default_port

    return run_odoo(
        version=version,
        database=database,
        addons=addons,
        extra_args=[*(extra_args or []), "--http-port", str(port)],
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
) -> subprocess.CompletedProcess:
    """Run Odoo tests. A run in which Odoo counts no test is an error, not a success."""
    args = ["--test-enable", "--stop-after-init"]
    names = [name.strip() for name in ",".join(modules or []).split(",") if name.strip()]
    if names:
        # Tests run only for modules that this run installs or updates. Since 19.0, -i leaves an installed module alone.
        args.extend(["-i", ",".join(names), "-u", ",".join(names)])
        # An update also loads the modules that build on these. Their tests are not asked for.
        tags = tags or [f"/{name}" for name in names]
    if tags:
        args.extend(["--test-tags", ",".join(tags)])

    prepare_odoo(version)
    cmd = build_command(version, database, addons=addons, extra_args=args)
    _show(cmd)

    # Odoo writes its log to stderr. It goes on to the terminal line by line, in colour as if Odoo wrote it there.
    env = {**os.environ, "ODOO_PY_COLORS": "1"} if sys.stderr.isatty() else None
    tests_run = None
    with subprocess.Popen(cmd, stderr=subprocess.PIPE, env=env) as odoo:
        assert odoo.stderr is not None
        for line in odoo.stderr:
            sys.stderr.buffer.write(line)
            sys.stderr.buffer.flush()
            if found := _TESTS_RUN.search(line):
                tests_run = int(found[1])

    if odoo.returncode == 0 and tests_run == 0:
        raise OdooError(
            f"No test ran{' for ' + ', '.join(names) if names else ''}. Check that Odoo finds the module (--addons takes "
            "the folder that contains it), that it has a tests folder, that tests/__init__.py imports its test files, "
            "and that the tags fit when you gave some."
        )
    if odoo.returncode == 0 and tests_run is None:
        warning("Odoo ended well, but its settings hide how many tests ran. Look in its log whether there were any.")
    return subprocess.CompletedProcess(cmd, odoo.returncode)


def init_database(
    version: str,
    database: str,
    modules: list[str] | None = None,
    demo: bool = True,
    language: str = "en_US",
) -> subprocess.CompletedProcess:
    """Initialize a new database with Odoo."""
    args = ["--init", ",".join(modules or ["base"]), "--stop-after-init"]

    # Until 18.0 Odoo loads demo data unless told not to, since 19.0 only when told to
    if parse_version(version).major < 19 and not demo:
        args.append("--without-demo=all")
    elif parse_version(version).major >= 19 and demo:
        args.append("--with-demo")

    args.extend(["--load-language", language])

    return run_odoo(
        version=version,
        database=database,
        extra_args=args,
    )
