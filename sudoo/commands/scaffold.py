"""Commands that write parts of a module."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.utils.terminal import error, info, success


def add_view(
    module_path: Annotated[str, typer.Argument(help="Path to existing module")],
    model_name: Annotated[str, typer.Argument(help="Technical model name (e.g., delivery.zone)")],
    view_type: Annotated[str, typer.Option("--type", "-t", help="View types (comma-separated)")] = "form,list,search",
) -> None:
    """Add views for a model in an existing module."""
    from sudoo.scaffold.view_generator import ViewGenerator

    module = Path(module_path).resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    types = [t.strip() for t in view_type.split(",")]
    info(f"Adding {', '.join(types)} views for {model_name}")

    generator = ViewGenerator()
    generator.generate_views(module, model_name, types)
    success(f"Views added for {model_name}")
