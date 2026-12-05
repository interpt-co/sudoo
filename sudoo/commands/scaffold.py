"""Module scaffolder commands."""

import ast
from pathlib import Path
from typing import Annotated

import typer

from sudoo.utils.terminal import console, error, info, success


def _detect_module_version(module_path: Path) -> str | None:
    """Detect the Odoo major version from a module's __manifest__.py."""
    for name in ("__manifest__.py", "__openerp__.py"):
        manifest_file = module_path / name
        if manifest_file.is_file():
            try:
                manifest = ast.literal_eval(manifest_file.read_text())
                version = manifest.get("version", "")
                parts = version.split(".")
                if len(parts) >= 2:
                    return f"{parts[0]}.{parts[1]}"
            except (ValueError, SyntaxError):
                pass
    return None


def _summon_workspace(
    task_type: str,
    task_description: str,
    odoo_version: str,
    dump_path: str | None = None,
    from_version: str = "",
    to_version: str = "",
    module_path: Path | None = None,
    saas: bool = False,
) -> None:
    """Start a Docker workspace for autonomous development."""
    from sudoo.workspace.context import WorkspaceContext
    from sudoo.workspace.manager import WorkspaceManager

    ctx = WorkspaceContext(
        task_type=task_type,
        task_description=task_description,
        odoo_version=odoo_version,
        from_version=from_version,
        to_version=to_version,
        dump_path=Path(dump_path) if dump_path else None,
        module_path=module_path,
        saas=saas,
        use_named_volumes=saas,
    )

    errors = ctx.validate()
    if errors:
        for e in errors:
            error(e)
        raise typer.Exit(1)

    info("Starting autonomous workspace...")
    manager = WorkspaceManager(ctx.workspace_dir)

    try:
        urls = manager.summon(ctx)
        success("Workspace ready")
        console.print()
        for label, url in urls.items():
            console.print(f"  [bold]{label}:[/bold] {url}")
        console.print()
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def create(
    description: Annotated[str, typer.Argument(help="Natural language description of the module")],
    version: Annotated[str, typer.Option("--version", "-V", help="Target Odoo version")] = "19.0",
    path: Annotated[str, typer.Option("--path", "-p", help="Output directory")] = ".",
    summon: Annotated[bool, typer.Option("--summon", help="Summon autonomous Docker workspace")] = False,
    dump: Annotated[str | None, typer.Option("--dump", help="Path to DB dump to restore in workspace")] = None,
    saas: Annotated[
        bool, typer.Option("--saas", help="Target is Odoo SaaS/Online (XML-only modules, no Python)")
    ] = False,
) -> None:
    """Create a new Odoo module from a natural language description."""
    if summon:
        _summon_workspace(
            task_type="scaffold",
            task_description=description,
            odoo_version=version,
            dump_path=dump,
            saas=saas,
        )
        return

    from sudoo.scaffold.generator import ModuleGenerator

    output_path = Path(path).resolve()
    if not output_path.is_dir():
        error(f"Output path not found: {output_path}")
        raise typer.Exit(1)

    info(f"Generating module for Odoo {version}")

    try:
        generator = ModuleGenerator(version=version)
        module_path = generator.create_from_description(description, output_path)
        success(f"Module created at: {module_path}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def modify(
    module_path: Annotated[str, typer.Argument(help="Path to existing module")],
    description: Annotated[str, typer.Argument(help="Description of modifications")],
    version: Annotated[
        str | None, typer.Option("--version", "-V", help="Target Odoo version (auto-detected from manifest if omitted)")
    ] = None,
    summon: Annotated[bool, typer.Option("--summon", help="Summon autonomous Docker workspace")] = False,
    dump: Annotated[str | None, typer.Option("--dump", help="Path to DB dump to restore in workspace")] = None,
    saas: Annotated[
        bool, typer.Option("--saas", help="Target is Odoo SaaS/Online (XML-only modules, no Python)")
    ] = False,
) -> None:
    """Modify an existing Odoo module based on a natural language description."""
    module = Path(module_path).resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    if version is None:
        version = _detect_module_version(module)
        if version:
            info(f"Detected Odoo version from manifest: {version}")
        else:
            error("Could not detect Odoo version from manifest. Specify with --version")
            raise typer.Exit(1)

    if summon:
        _summon_workspace(
            task_type="scaffold",
            task_description=f"Modify module {module.name}: {description}",
            odoo_version=version,
            dump_path=dump,
            module_path=module,
            saas=saas,
        )
        return

    from sudoo.scaffold.generator import ModuleGenerator

    info(f"Modifying module: {module.name}")

    try:
        generator = ModuleGenerator()
        generator.modify_from_description(module, description)
        success(f"Module {module.name} modified")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def add_model(
    module_path: Annotated[str, typer.Argument(help="Path to existing module")],
    description: Annotated[str, typer.Argument(help="Description of the model to add")],
) -> None:
    """Add a model to an existing module from a natural language description."""
    from sudoo.scaffold.model_generator import ModelGenerator

    module = Path(module_path).resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    info(f"Adding model to {module.name}")

    try:
        generator = ModelGenerator()
        generator.add_from_description(module, description)
        success(f"Model added to {module.name}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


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

    try:
        generator = ViewGenerator()
        generator.generate_views(module, model_name, types)
        success(f"Views added for {model_name}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def add_report(
    module_path: Annotated[str, typer.Argument(help="Path to existing module")],
    description: Annotated[str, typer.Argument(help="Description of the report to generate")],
) -> None:
    """Add a report template to an existing module."""
    from sudoo.scaffold.generator import ModuleGenerator

    module = Path(module_path).resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    info(f"Adding report to {module.name}")

    try:
        generator = ModuleGenerator()
        generator.add_report(module, description)
        success(f"Report added to {module.name}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)
