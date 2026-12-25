"""Knowledge base management commands."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.exceptions import KnowledgeError
from sudoo.utils.terminal import console, error, success


def update(
    file: Annotated[Path, typer.Option("--file", "-f", help="Path to a YAML change list")],
) -> None:
    """Add your own change list, next to the ones that come with sudoo."""
    from sudoo.knowledge.loader import KnowledgeLoader

    try:
        old, new = KnowledgeLoader().import_file(file)
    except (OSError, KnowledgeError) as e:
        error(str(e))
        raise typer.Exit(1)
    success(f"Upgrades from {old} to {new} now also use {file.name}")


def show(
    from_version: Annotated[str, typer.Option("--from", help="Source Odoo version")] = "",
    to_version: Annotated[str, typer.Option("--to", help="Target Odoo version")] = "",
) -> None:
    """Show known changes between Odoo versions."""
    from sudoo.knowledge.loader import KnowledgeLoader

    if not from_version or not to_version:
        error("Both --from and --to versions are required")
        raise typer.Exit(1)

    try:
        loader = KnowledgeLoader()
        changes = loader.load(from_version, to_version)
        changes.print_summary(console)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def list_versions() -> None:
    """List available version transitions in the knowledge base."""
    from sudoo.knowledge.loader import KnowledgeLoader

    try:
        loader = KnowledgeLoader()
        transitions = loader.list_transitions()

        if not transitions:
            console.print("[dim]No version transitions available in the knowledge base[/dim]")
            return

        console.print("[bold]Available version transitions:[/bold]")
        for from_v, to_v in transitions:
            console.print(f"  {from_v} -> {to_v}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)
