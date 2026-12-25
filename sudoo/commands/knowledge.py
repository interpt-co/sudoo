"""Knowledge base management commands."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.exceptions import KnowledgeError
from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges
from sudoo.utils.terminal import console, error, success


def complete_changes(from_version: str, to_version: str) -> VersionChanges:
    """The known changes between two versions. An error when a step has no list: an empty answer looks like good news."""
    try:
        is_upgrade = float(from_version) < float(to_version)
    except ValueError as e:
        raise KnowledgeError(f"Write Odoo versions as 19.0, not as {from_version} and {to_version}.") from e
    if not is_upgrade:
        raise KnowledgeError(f"{to_version} is not newer than {from_version}, so there is no upgrade to look up.")
    changes = KnowledgeLoader().load(from_version, to_version)
    if changes.gap_note:
        raise KnowledgeError(changes.gap_note)
    return changes


def update(
    file: Annotated[Path, typer.Option("--file", "-f", help="Path to a YAML change list")],
) -> None:
    """Add your own change list, next to the ones that come with sudoo."""
    old, new = KnowledgeLoader().import_file(file)
    success(f"Upgrades from {old} to {new} now also use {file.name}")


def show(
    from_version: Annotated[str, typer.Option("--from", help="Source Odoo version")] = "",
    to_version: Annotated[str, typer.Option("--to", help="Target Odoo version")] = "",
) -> None:
    """Show known changes between Odoo versions."""
    if not from_version or not to_version:
        error("Both --from and --to versions are required")
        raise typer.Exit(1)

    complete_changes(from_version, to_version).print_summary(console)


def list_versions() -> None:
    """List available version transitions in the knowledge base."""
    transitions = KnowledgeLoader().list_transitions()

    if not transitions:
        console.print("[dim]No version transitions available in the knowledge base[/dim]")
        return

    console.print("[bold]Available version transitions:[/bold]")
    for from_v, to_v in transitions:
        console.print(f"  {from_v} -> {to_v}")
