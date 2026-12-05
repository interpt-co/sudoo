"""Odoo operation commands."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.config import get_config
from sudoo.services import database as db_service
from sudoo.services import git as git_service
from sudoo.services import odoo_bin
from sudoo.utils.terminal import error, info, success
from sudoo.utils.version import validate_version


def run(
    database: Annotated[str, typer.Argument(help="Database name")],
    version: Annotated[
        str | None, typer.Option("--version", "-V", help="Odoo version (auto-detected if not specified)")
    ] = None,
    port: Annotated[int | None, typer.Option("--port", "-p", help="HTTP port")] = None,
    addons: Annotated[list[str] | None, typer.Option("--addons", "-a", help="Additional addons paths")] = None,
    dev: Annotated[str | None, typer.Option("--dev", help="Development mode options")] = None,
    update: Annotated[str | None, typer.Option("--update", "-u", help="Modules to update")] = None,
) -> None:
    """Start Odoo server for a database."""
    # Auto-detect version if not specified
    if version is None:
        version = db_service.get_database_version(database)
        if version is None:
            error("Could not detect Odoo version. Please specify with --version")
            raise typer.Exit(1)
        info(f"Detected Odoo version: {version}")

    try:
        validate_version(version)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)

    extra_args = []
    if dev:
        extra_args.extend(["--dev", dev])
    if update:
        extra_args.extend(["--update", update])

    addon_paths = [Path(p) for p in addons] if addons else None

    try:
        result = odoo_bin.run_server(
            version=version,
            database=database,
            port=port,
            addons=addon_paths,
            extra_args=extra_args if extra_args else None,
        )
        raise typer.Exit(result.returncode)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def shell(
    database: Annotated[str, typer.Argument(help="Database name")],
    version: Annotated[str | None, typer.Option("--version", "-V", help="Odoo version")] = None,
    addons: Annotated[list[str] | None, typer.Option("--addons", "-a", help="Additional addons paths")] = None,
) -> None:
    """Open Odoo shell for a database."""
    # Auto-detect version if not specified
    if version is None:
        version = db_service.get_database_version(database)
        if version is None:
            error("Could not detect Odoo version. Please specify with --version")
            raise typer.Exit(1)
        info(f"Detected Odoo version: {version}")

    try:
        validate_version(version)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)

    addon_paths = [Path(p) for p in addons] if addons else None

    try:
        result = odoo_bin.run_shell(
            version=version,
            database=database,
            addons=addon_paths,
        )
        raise typer.Exit(result.returncode)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def test(
    database: Annotated[str, typer.Argument(help="Database name")],
    version: Annotated[str | None, typer.Option("--version", "-V", help="Odoo version")] = None,
    modules: Annotated[list[str] | None, typer.Option("--modules", "-m", help="Modules to test")] = None,
    tags: Annotated[list[str] | None, typer.Option("--tags", "-t", help="Test tags")] = None,
    addons: Annotated[list[str] | None, typer.Option("--addons", "-a", help="Additional addons paths")] = None,
) -> None:
    """Run Odoo tests."""
    # Auto-detect version if not specified
    if version is None:
        version = db_service.get_database_version(database)
        if version is None:
            error("Could not detect Odoo version. Please specify with --version")
            raise typer.Exit(1)
        info(f"Detected Odoo version: {version}")

    try:
        validate_version(version)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)

    addon_paths = [Path(p) for p in addons] if addons else None

    try:
        result = odoo_bin.run_tests(
            version=version,
            database=database,
            modules=modules,
            tags=tags,
            addons=addon_paths,
        )
        raise typer.Exit(result.returncode)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def pull(
    version: Annotated[str, typer.Argument(help="Odoo version to pull (e.g., 16.0, 17.0)")],
    repos: Annotated[list[str] | None, typer.Option("--repo", "-r", help="Specific repos to pull")] = None,
) -> None:
    """Pull/clone Odoo repositories for a version."""
    try:
        validate_version(version)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)

    config = get_config()
    info(f"Pulling Odoo {version} repositories to {config.repos_path}")

    try:
        git_service.pull_odoo_repos(version, repos)
        success(f"Odoo {version} repositories updated")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def clone(
    repo_url: Annotated[str, typer.Argument(help="Repository URL to clone")],
    name: Annotated[str | None, typer.Option("--name", "-n", help="Local directory name")] = None,
    branch: Annotated[str | None, typer.Option("--branch", "-b", help="Branch to checkout")] = None,
) -> None:
    """Clone a customer repository."""
    config = get_config()

    try:
        info(f"Cloning repository to {config.dev_path}")
        dest_path = git_service.clone_customer_repo(repo_url, name, branch)
        success(f"Repository cloned to {dest_path}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)
