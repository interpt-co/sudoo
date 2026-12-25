"""Commands for moving a module to a newer Odoo version."""

import ast
import re
from pathlib import Path
from typing import Annotated

import typer

from sudoo.commands.knowledge import complete_changes
from sudoo.exceptions import KnowledgeError
from sudoo.knowledge.old_forms import find_old_forms, line_list, read_module
from sudoo.utils.terminal import console, error, info


def _version_of(module_path: Path) -> str:
    """The Odoo version that the manifest names, or "". A version such as 1.0 does not say it."""
    try:
        manifest = ast.literal_eval((module_path / "__manifest__.py").read_text(encoding="utf-8"))
    except (OSError, ValueError, SyntaxError):
        return ""
    version = str(manifest.get("version", "")) if isinstance(manifest, dict) else ""
    return version[:4] if re.match(r"\d\d\.0\.", version) else ""


def analyze(
    module_path: Annotated[str, typer.Argument(help="Path to the Odoo module")],
    from_version: Annotated[str, typer.Option("--from", help="Odoo version it is written for (read from it)")] = "",
    to_version: Annotated[str, typer.Option("--to", help="New Odoo version (the next one)")] = "",
) -> None:
    """Show what a newer Odoo version refuses in a module. Changes nothing."""
    from sudoo.intelligence.v4_validator import check_custom_module
    from sudoo.mcp.v2_tools import V4Registry

    module = Path(module_path).expanduser().resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    from_version = from_version or _version_of(module)
    major = from_version.partition(".")[0]
    if not to_version and major.isdigit():
        to_version = f"{int(major) + 1}.0"
    if not to_version:
        error("Which Odoo version this module is for cannot be read from its manifest. Name the new version with --to")
        raise typer.Exit(1)

    info(f"Checking {module.name} for Odoo {to_version}")
    try:
        db = V4Registry().get_db(to_version)
    except Exception as exc:
        error(str(exc))
        raise typer.Exit(1) from exc

    console.print(check_custom_module(module, db).text(db.label), markup=False, highlight=False, soft_wrap=True)
    info(
        "The check cannot see everything, such as field names in printed documents or a method that works in another way."
    )
    if not major.isdigit() or int(major) >= int(db.version.partition(".")[0]):
        return
    try:
        changes = complete_changes(from_version, to_version)
    except KnowledgeError as exc:
        info(str(exc))
        return
    for change, places in find_old_forms(read_module(module), changes.gotchas):
        for place in places:
            if not place.certain:
                where = f"{place.path}, line {line_list(place.lines)}"
                info(f"{where}: this can be old or right code, so look at it. {change.description} {change.migration}")
    info("All known changes:")
    console.print(f"  sudoo migrate breaking-changes --from {from_version} --to {to_version}", soft_wrap=True)
