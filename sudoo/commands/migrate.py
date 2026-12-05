"""Migration generator commands."""

import ast
from pathlib import Path
from typing import Annotated

import typer

from sudoo.services.sources import ensure_knowledge_base
from sudoo.utils.terminal import console, error, info, success


def _read_manifest(module_path: Path) -> dict | None:
    """Read and parse a module's __manifest__.py."""
    for name in ("__manifest__.py", "__openerp__.py"):
        manifest_path = module_path / name
        if manifest_path.is_file():
            return ast.literal_eval(manifest_path.read_text())
    return None


def _resolve_versions(module_path: Path, from_version: str, to_version: str) -> tuple[str, str]:
    """Auto-detect migration versions from module manifest."""
    if not from_version:
        manifest = _read_manifest(module_path)
        if manifest and manifest.get("version"):
            parts = manifest["version"].split(".")
            if len(parts) >= 2:
                from_version = f"{parts[0]}.{parts[1]}"
                info(f"Detected source version from manifest: {from_version}")

    if not to_version and from_version:
        major = int(from_version.split(".")[0])
        to_version = f"{major + 1}.0"
        info(f"Defaulting target version to: {to_version}")

    if not from_version or not to_version:
        error("Could not detect versions. Please specify --from and --to")
        raise typer.Exit(1)

    return from_version, to_version


def analyze(
    module_path: Annotated[str, typer.Argument(help="Path to the Odoo module to analyze")],
    from_version: Annotated[str, typer.Option("--from", help="Source Odoo version")] = "",
    to_version: Annotated[str, typer.Option("--to", help="Target Odoo version")] = "",
) -> None:
    """Analyze a module and show what needs to change for migration."""
    from sudoo.migration.analyzer import MigrationAnalyzer

    module = Path(module_path).resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    from_version, to_version = _resolve_versions(module, from_version, to_version)
    ensure_knowledge_base(from_version, to_version)

    info(f"Analyzing {module.name} for migration from {from_version} to {to_version}")

    try:
        analyzer = MigrationAnalyzer()
        report = analyzer.analyze(module, from_version, to_version)
        report.print_report(console)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def generate(
    module_path: Annotated[str, typer.Argument(help="Path to the Odoo module")],
    from_version: Annotated[str, typer.Option("--from", help="Source Odoo version")] = "",
    to_version: Annotated[str, typer.Option("--to", help="Target Odoo version")] = "",
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Show what would be generated without writing")] = False,
    summon: Annotated[bool, typer.Option("--summon", help="Summon autonomous Docker workspace")] = False,
    dump: Annotated[str | None, typer.Option("--dump", help="Path to DB dump to restore in workspace")] = None,
    saas: Annotated[
        bool, typer.Option("--saas", help="Target is Odoo SaaS/Online (XML-only modules, no Python)")
    ] = False,
) -> None:
    """Generate migration automatically (creates migration scripts + updates code)."""
    module = Path(module_path).resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    from_version, to_version = _resolve_versions(module, from_version, to_version)

    if summon:
        from sudoo.workspace.context import WorkspaceContext
        from sudoo.workspace.manager import WorkspaceManager

        ctx = WorkspaceContext(
            task_type="migrate",
            task_description=f"Migrate module {module.name}",
            odoo_version=to_version,
            from_version=from_version,
            to_version=to_version,
            module_path=module,
            dump_path=Path(dump) if dump else None,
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
            from sudoo.utils.terminal import success as _success

            _success("Workspace ready")
            console.print()
            for label, url in urls.items():
                console.print(f"  [bold]{label}:[/bold] {url}")
            console.print()
        except Exception as e:
            error(str(e))
            raise typer.Exit(1)
        return

    ensure_knowledge_base(from_version, to_version)

    info(f"Generating migration for {module.name}: {from_version} -> {to_version}")

    try:
        from sudoo.migration.analyzer import MigrationAnalyzer
        from sudoo.migration.script_generator import ScriptGenerator

        analyzer = MigrationAnalyzer()
        report = analyzer.analyze(module, from_version, to_version)

        generator = ScriptGenerator()
        scripts = generator.generate(report, dry_run=dry_run)

        if dry_run:
            console.print("\n[bold]Dry run - files that would be generated:[/bold]")
            for path, content in scripts.items():
                console.print(f"\n[cyan]{path}[/cyan]")
                console.print(content)
        else:
            for path, content in scripts.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
                info(f"Generated: {path}")

            success(f"Migration scripts generated for {module.name}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def scripts(
    module_path: Annotated[str, typer.Argument(help="Path to the Odoo module")],
    from_version: Annotated[str, typer.Option("--from", help="Source Odoo version")] = "",
    to_version: Annotated[str, typer.Option("--to", help="Target Odoo version")] = "",
) -> None:
    """Generate only migration scripts (pre/post/end) without modifying source."""
    from sudoo.migration.analyzer import MigrationAnalyzer
    from sudoo.migration.script_generator import ScriptGenerator

    module = Path(module_path).resolve()
    if not module.is_dir():
        error(f"Module not found: {module}")
        raise typer.Exit(1)

    from_version, to_version = _resolve_versions(module, from_version, to_version)
    ensure_knowledge_base(from_version, to_version)

    info(f"Generating migration scripts for {module.name}: {from_version} -> {to_version}")

    try:
        analyzer = MigrationAnalyzer()
        report = analyzer.analyze(module, from_version, to_version)

        generator = ScriptGenerator()
        script_files = generator.generate(report, scripts_only=True)

        for path, content in script_files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            info(f"Generated: {path}")

        success(f"Migration scripts generated for {module.name}")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def breaking_changes(
    from_version: Annotated[str, typer.Option("--from", help="Source Odoo version")] = "",
    to_version: Annotated[str, typer.Option("--to", help="Target Odoo version")] = "",
) -> None:
    """Show breaking changes between Odoo versions from the knowledge base."""
    from sudoo.knowledge.loader import KnowledgeLoader

    if not from_version or not to_version:
        error("Both --from and --to versions are required")
        raise typer.Exit(1)

    ensure_knowledge_base(from_version, to_version)

    info(f"Breaking changes from {from_version} to {to_version}")

    try:
        loader = KnowledgeLoader()
        changes = loader.load(from_version, to_version)
        changes.print_summary(console)
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)
