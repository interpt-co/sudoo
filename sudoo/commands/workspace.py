"""Workspace management commands."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.utils.terminal import console, error, info, success


def up(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
) -> None:
    """Start an existing workspace."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()
    info(f"Starting workspace at {ws_dir}")

    try:
        manager = WorkspaceManager(ws_dir)
        manager.up()
        success("Workspace started")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def down(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
) -> None:
    """Stop and remove workspace containers."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()
    info(f"Stopping workspace at {ws_dir}")

    try:
        manager = WorkspaceManager(ws_dir)
        manager.down()
        success("Workspace stopped")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def status(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
) -> None:
    """Show workspace container status and URLs."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()

    try:
        manager = WorkspaceManager(ws_dir)
        output = manager.status()
        console.print(output)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def prompt(
    message: Annotated[str, typer.Argument(help="Message to send to Claude")],
    directory: Annotated[str, typer.Option("--dir", "-d", help="Workspace directory")] = ".sudoo-workspace",
) -> None:
    """Send a prompt/guidance message to Claude in the workspace."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()

    try:
        manager = WorkspaceManager(ws_dir)
        manager.send_prompt(message)
        success("Prompt sent to Claude")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def logs(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
    follow: Annotated[bool, typer.Option("--follow", "-f", help="Follow log output")] = False,
) -> None:
    """Show workspace container logs."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()

    try:
        manager = WorkspaceManager(ws_dir)
        manager.logs(follow=follow)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)
