"""Main CLI application."""

import sys
from typing import Annotated

import typer

from sudoo import __version__
from sudoo.commands import database as db_commands
from sudoo.commands import knowledge as kb_commands
from sudoo.commands import migrate as migrate_commands
from sudoo.commands import odoo as odoo_commands
from sudoo.commands import rag as rag_commands
from sudoo.commands import scaffold as scaffold_commands
from sudoo.commands import sh as sh_commands
from sudoo.commands import snapshot as snapshot_commands
from sudoo.commands import workspace as ws_commands
from sudoo.exceptions import ExitCode, SudooError
from sudoo.utils.terminal import console, error

# Create main app
app = typer.Typer(
    name="sudoo",
    help="Compound Odoo development tool - migration generator, module scaffolder, and dev tools (16.0+)",
    add_completion=True,
    no_args_is_help=True,
    pretty_exceptions_enable=True,
    pretty_exceptions_show_locals=False,
)

# Create subcommand groups
db_app = typer.Typer(
    name="db",
    help="Database operations",
    no_args_is_help=True,
)
sh_app = typer.Typer(
    name="sh",
    help="Odoo.sh operations [unstable]",
    no_args_is_help=True,
)
migrate_app = typer.Typer(
    name="migrate",
    help="Migration generator - analyze and migrate Odoo modules between versions",
    no_args_is_help=True,
)
scaffold_app = typer.Typer(
    name="scaffold",
    help="Module scaffolder - generate Odoo modules from natural language",
    no_args_is_help=True,
)
kb_app = typer.Typer(
    name="kb",
    help="Knowledge base management",
    no_args_is_help=True,
)
snapshot_app = typer.Typer(
    name="snapshot",
    help="Pre-built version snapshot management",
    no_args_is_help=True,
)
ws_app = typer.Typer(
    name="workspace",
    help="Autonomous Docker workspace management",
    no_args_is_help=True,
)
rag_app = typer.Typer(
    name="rag",
    help="RAG database for Odoo codebase knowledge",
    no_args_is_help=True,
)


def version_callback(value: bool) -> None:
    """Print version and exit."""
    if value:
        console.print(f"sudoo version {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-v",
            help="Show version and exit.",
            callback=version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Compound Odoo development tool (16.0+)."""
    pass


# Register database commands
db_app.command("list", help="List local Odoo databases")(db_commands.list_databases)
db_app.command("create", help="Create a new database")(db_commands.create_database)
db_app.command("restore", help="Restore a database from a dump file (neutralizes by default)")(
    db_commands.restore_database
)
db_app.command("remove", help="Remove a database")(db_commands.remove_database)
db_app.command("rename", help="Rename a database")(db_commands.rename_database)
db_app.command("clean", help="Clean/neutralize a database for development")(db_commands.clean_database)

# Register Odoo commands at top level
app.command("run", help="Start Odoo server")(odoo_commands.run)
app.command("shell", help="Open Odoo shell")(odoo_commands.shell)
app.command("test", help="Run Odoo tests")(odoo_commands.test)
app.command("pull", help="Pull/clone Odoo repositories")(odoo_commands.pull)
app.command("clone", help="Clone a customer repository")(odoo_commands.clone)


@app.command(
    "mcp",
    help="Start the MCP server for AI assistants (the same as sudoo-mcp, with the same options)",
    # Everything after "mcp" goes to the server, also --help.
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True, "help_option_names": []},
)
def mcp(ctx: typer.Context) -> None:
    from sudoo.mcp.server import main as serve

    serve(ctx.args)


# Register SH commands
sh_app.command("dump", help="Download database dump from Odoo.sh [unstable]")(sh_commands.dump)
sh_app.command("rebuild", help="Rebuild a branch on Odoo.sh [unstable]")(sh_commands.rebuild)

# Register migration commands
migrate_app.command("analyze", help="Analyze a module for migration")(migrate_commands.analyze)
migrate_app.command("generate", help="Generate migration scripts and update code")(migrate_commands.generate)
migrate_app.command("scripts", help="Generate only migration scripts")(migrate_commands.scripts)
migrate_app.command("breaking-changes", help="Show breaking changes between versions")(
    migrate_commands.breaking_changes
)

# Register scaffold commands
scaffold_app.command("create", help="Create a new module from description")(scaffold_commands.create)
scaffold_app.command("modify", help="Modify an existing module")(scaffold_commands.modify)
scaffold_app.command("add-model", help="Add a model to a module")(scaffold_commands.add_model)
scaffold_app.command("add-view", help="Add views for a model")(scaffold_commands.add_view)
scaffold_app.command("add-report", help="Add a report to a module")(scaffold_commands.add_report)

# Register knowledge base commands
kb_app.command("update", help="Add your own change list for an upgrade")(kb_commands.update)
kb_app.command("show", help="Show changes between versions")(kb_commands.show)
kb_app.command("list", help="List available version transitions")(kb_commands.list_versions)

# Register snapshot commands
snapshot_app.command("build", help="Build a version snapshot from Odoo source")(snapshot_commands.build)
snapshot_app.command("build-all", help="Build snapshots for all found versions")(snapshot_commands.build_all)
snapshot_app.command("build-v4", help="Build full-stack SQLite v4 snapshots with FTS5, OWL/JS, security & RNG")(
    snapshot_commands.build_v4
)
snapshot_app.command("pull", help="Download pre-built Community SQLite v4 snapshots from GitHub Releases")(
    snapshot_commands.pull
)
snapshot_app.command("info", help="Show info about a snapshot file")(snapshot_commands.info_cmd)

# Register workspace commands
ws_app.command("up", help="Start an existing workspace")(ws_commands.up)
ws_app.command("down", help="Stop and remove workspace containers")(ws_commands.down)
ws_app.command("status", help="Show workspace container status")(ws_commands.status)
ws_app.command("logs", help="Show workspace container logs")(ws_commands.logs)

# Register RAG commands
rag_app.command("index", help="Index an Odoo version into the RAG database")(rag_commands.index)
rag_app.command("query", help="Search the RAG knowledge base")(rag_commands.query)
rag_app.command("status", help="Show RAG database status")(rag_commands.status)
rag_app.command("rebuild", help="Wipe and re-index a version")(rag_commands.rebuild)

# Add subcommand groups
app.add_typer(db_app, name="db")
app.add_typer(sh_app, name="sh")
app.add_typer(migrate_app, name="migrate")
app.add_typer(scaffold_app, name="scaffold")
app.add_typer(kb_app, name="kb")
app.add_typer(snapshot_app, name="snapshot")
app.add_typer(ws_app, name="workspace")
app.add_typer(rag_app, name="rag")

# Also add database commands as shortcuts
app.command("list", help="List local Odoo databases (shortcut for 'db list')")(db_commands.list_databases)


def run_cli() -> None:
    """Run the CLI with error handling."""
    try:
        app()
    except SudooError as e:
        error(str(e))
        sys.exit(e.exit_code)
    except KeyboardInterrupt:
        console.print("\n[dim]Interrupted[/dim]")
        sys.exit(130)
    except Exception as e:
        error(f"Unexpected error: {e}")
        sys.exit(ExitCode.GENERAL_ERROR)


if __name__ == "__main__":
    run_cli()
