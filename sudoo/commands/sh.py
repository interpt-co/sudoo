"""Odoo.sh operation commands.

WARNING: These commands use undocumented Odoo.sh APIs and may break without notice.
"""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.config import get_config
from sudoo.services.sh_connector import ShConnector, ShCredentials
from sudoo.utils.terminal import console, error, info, prompt, success, unstable_warning


def _get_credentials() -> ShCredentials:
    """Prompt for Odoo.sh credentials."""
    console.print("[dim]Enter your Odoo.sh credentials[/dim]")
    login = prompt("Odoo login (email)")
    password = prompt("Odoo password")
    github_user = prompt("GitHub username (optional)", default="")

    return ShCredentials(login=login, password=password, github_user=github_user)


def _get_connector(repo: str) -> ShConnector | None:
    """Get an authenticated ShConnector."""
    credentials = _get_credentials()
    connector = ShConnector(credentials, repo)

    if not connector.connect():
        return None

    if not connector.impersonate():
        console.print("[yellow]Could not impersonate. Some operations may fail.[/yellow]")

    return connector


def dump(
    repo: Annotated[str, typer.Argument(help="Repository name on Odoo.sh")],
    branch: Annotated[str, typer.Argument(help="Branch name")],
    output: Annotated[str | None, typer.Option("--output", "-o", help="Output file path")] = None,
    no_filestore: Annotated[bool, typer.Option("--no-filestore", help="Exclude filestore from dump")] = False,
) -> None:
    """
    Download a database dump from Odoo.sh.

    [unstable] This command uses undocumented APIs and may break without notice.
    """
    unstable_warning("dump command")

    config = get_config()

    # Determine output path
    if output:
        output_path = Path(output)
    else:
        ext = "sql" if no_filestore else "zip"
        output_path = config.dump_path / f"{repo}_{branch}.{ext}"
        output_path.parent.mkdir(parents=True, exist_ok=True)

    connector = _get_connector(repo)
    if not connector:
        error("Failed to connect to Odoo.sh")
        raise typer.Exit(1)

    info(f"Downloading dump from {repo}/{branch}...")

    try:
        if connector.download_dump(branch, str(output_path), filestore=not no_filestore):
            success(f"Dump saved to {output_path}")
        else:
            error("Failed to download dump")
            raise typer.Exit(1)
    except Exception as e:
        error(f"Dump failed: {e}")
        raise typer.Exit(1)


def rebuild(
    repo: Annotated[str, typer.Argument(help="Repository name on Odoo.sh")],
    branch: Annotated[str, typer.Argument(help="Branch name to rebuild")],
) -> None:
    """
    Trigger a rebuild of a branch on Odoo.sh.

    [unstable] This command uses undocumented APIs and may break without notice.
    """
    unstable_warning("rebuild command")

    connector = _get_connector(repo)
    if not connector:
        error("Failed to connect to Odoo.sh")
        raise typer.Exit(1)

    info(f"Triggering rebuild of {repo}/{branch}...")

    try:
        if connector.rebuild_branch(branch):
            success(f"Rebuild triggered for {repo}/{branch}")
        else:
            error("Failed to trigger rebuild")
            raise typer.Exit(1)
    except Exception as e:
        error(f"Rebuild failed: {e}")
        raise typer.Exit(1)
