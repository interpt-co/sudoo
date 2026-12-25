"""Workspace management commands."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.utils.terminal import console, info, success


def up(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
) -> None:
    """Start an existing workspace."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()
    info(f"Starting workspace at {ws_dir}")

    manager = WorkspaceManager(ws_dir)
    manager.up()
    success("Workspace started")


def down(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
) -> None:
    """Stop and remove workspace containers."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()
    info(f"Stopping workspace at {ws_dir}")

    manager = WorkspaceManager(ws_dir)
    manager.down()
    success("Workspace stopped")


def status(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
) -> None:
    """Show workspace container status and URLs."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()

    manager = WorkspaceManager(ws_dir)
    output = manager.status()
    console.print(output, markup=False)


def logs(
    directory: Annotated[str, typer.Argument(help="Workspace directory")] = ".sudoo-workspace",
    follow: Annotated[bool, typer.Option("--follow", "-f", help="Follow log output")] = False,
) -> None:
    """Show workspace container logs."""
    from sudoo.workspace.manager import WorkspaceManager

    ws_dir = Path(directory).resolve()

    manager = WorkspaceManager(ws_dir)
    manager.logs(follow=follow)
