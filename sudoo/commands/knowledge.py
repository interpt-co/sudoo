"""Knowledge base management commands."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.exceptions import KnowledgeError
from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges
from sudoo.utils.terminal import console, error, info, success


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
    source: Annotated[str | None, typer.Option("--source", "-s", help="Path to local Odoo source")] = None,
    git_url: Annotated[str | None, typer.Option("--git", help="Git URL to clone Odoo source")] = None,
    file: Annotated[str | None, typer.Option("--file", "-f", help="Path to a YAML knowledge file")] = None,
    from_version: Annotated[str, typer.Option("--from", help="Source Odoo version")] = "",
    to_version: Annotated[str, typer.Option("--to", help="Target Odoo version")] = "",
) -> None:
    """Update the knowledge base from Odoo source or a YAML file."""
    from sudoo.knowledge.generator import KnowledgeGenerator

    if file:
        # Load from YAML file
        file_path = Path(file).resolve()
        if not file_path.is_file():
            error(f"File not found: {file_path}")
            raise typer.Exit(1)

        info(f"Loading knowledge from {file_path}")
        try:
            loader = KnowledgeLoader()
            loader.import_file(file_path)
            success("Knowledge base updated from file")
        except Exception as e:
            error(str(e))
            raise typer.Exit(1)
        return

    if not from_version or not to_version:
        error("Both --from and --to versions are required")
        raise typer.Exit(1)

    if source:
        source_path = Path(source).resolve()
    elif git_url:
        info(f"Cloning Odoo source from {git_url}...")
        error("Git clone not yet implemented for knowledge update")
        raise typer.Exit(1)
    else:
        from sudoo.config import get_config
        from sudoo.services.sources import ensure_sources

        ensure_sources(from_version)
        ensure_sources(to_version)
        source_path = get_config().odoo_source_path

    info(f"Generating knowledge base: {from_version} -> {to_version}")
    info(f"Source: {source_path}")

    try:
        generator = KnowledgeGenerator(source_path)
        output_path = generator.generate(from_version, to_version)
        success(f"Knowledge base generated: {output_path}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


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
