"""Database management commands."""

from typing import Annotated

import typer

from sudoo.services import database as db_service
from sudoo.services.odoo_bin import init_database
from sudoo.utils.terminal import confirm, console, create_table, error, info, success


def list_databases() -> None:
    """List all local Odoo databases."""
    try:
        databases = db_service.list_databases()
    except Exception as e:
        error(f"Failed to list databases: {e}")
        raise typer.Exit(1)

    if not databases:
        console.print("[dim]No databases found[/dim]")
        return

    table = create_table("Databases")
    table.add_column("Name", style="cyan")
    table.add_column("Size", justify="right")
    table.add_column("Owner")
    table.add_column("Encoding")

    for db in databases:
        table.add_row(db.name, db.size, db.owner, db.encoding)

    console.print(table)
    console.print(f"\n[dim]Total: {len(databases)} database(s)[/dim]")


def create_database(
    name: Annotated[str, typer.Argument(help="Name of the database to create")],
    version: Annotated[str, typer.Argument(help="Odoo version (e.g., 16.0, 17.0)")],
    modules: Annotated[
        str,
        typer.Option("--modules", "-m", help="Modules to install (comma-separated)"),
    ] = "base",
    no_demo: Annotated[bool, typer.Option("--no-demo", help="Don't load demo data")] = False,
    language: Annotated[str, typer.Option("--lang", "-l", help="Language to install")] = "en_US",
    template: Annotated[str | None, typer.Option("--template", "-t", help="Template database")] = None,
) -> None:
    """Create a new Odoo database."""
    try:
        # Validate database name
        db_service.validate_database_name(name)

        if template:
            # Create from template (just copy the database)
            info(f"Creating database '{name}' from template '{template}'")
            db_service.create_database(name, template=template)
            success(f"Database '{name}' created from template '{template}'")
        else:
            # Create empty database
            info(f"Creating database '{name}'")
            db_service.create_database(name)

            # Initialize with Odoo
            info(f"Initializing with Odoo {version}")
            module_list = [m.strip() for m in modules.split(",") if m.strip()]

            result = init_database(
                version=version,
                database=name,
                modules=module_list,
                demo=not no_demo,
                language=language,
            )

            if result.returncode != 0:
                error("Database initialization failed")
                # Clean up the empty database
                db_service.drop_database(name)
                raise typer.Exit(1)

            success(f"Database '{name}' created and initialized with Odoo {version}")

    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def remove_database(
    name: Annotated[str, typer.Argument(help="Name of the database to remove")],
    force: Annotated[bool, typer.Option("--force", "-f", help="Skip confirmation")] = False,
    keep_filestore: Annotated[bool, typer.Option("--keep-filestore", help="Don't remove filestore")] = False,
) -> None:
    """Remove a database and its filestore."""
    if not db_service.database_exists(name):
        error(f"Database '{name}' does not exist")
        raise typer.Exit(1)

    if not force:
        if not confirm(f"Are you sure you want to remove database '{name}'?"):
            console.print("[dim]Cancelled[/dim]")
            raise typer.Exit(0)

    try:
        info(f"Removing database '{name}'")
        db_service.drop_database(name, remove_filestore=not keep_filestore)
        success(f"Database '{name}' removed")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def rename_database(
    old_name: Annotated[str, typer.Argument(help="Current database name")],
    new_name: Annotated[str, typer.Argument(help="New database name")],
    keep_filestore: Annotated[bool, typer.Option("--keep-filestore", help="Don't rename filestore")] = False,
) -> None:
    """Rename a database and its filestore."""
    try:
        info(f"Renaming database '{old_name}' to '{new_name}'")
        db_service.rename_database(old_name, new_name, rename_filestore=not keep_filestore)
        success(f"Database renamed from '{old_name}' to '{new_name}'")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def restore_database(
    name: Annotated[str, typer.Argument(help="Name of the database to restore into")],
    dump_path: Annotated[str, typer.Argument(help="Path to the dump file (.sql, .dump, .zip, .gz)")],
    no_neutralize: Annotated[bool, typer.Option("--no-neutralize", help="Skip neutralization after restore")] = False,
    production: Annotated[
        bool, typer.Option("--production", help="Production mode: skip neutralization, keep database as-is")
    ] = False,
) -> None:
    """Restore a database from a dump file and neutralize it for development.

    Handles Odoo zip dumps (.zip with dump.sql + filestore), PostgreSQL custom
    format (.dump), and plain SQL (.sql, .gz) files.
    """
    skip_neutralize = no_neutralize or production
    try:
        info(f"Restoring database '{name}' from {dump_path}")
        db_service.restore_database(name, dump_path, neutralize=not skip_neutralize)
        if not skip_neutralize:
            success(f"Database '{name}' restored and neutralized")
        else:
            success(f"Database '{name}' restored")
    except Exception as e:
        error(str(e))
        raise typer.Exit(1)


def clean_database(
    name: Annotated[str, typer.Argument(help="Name of the database to clean")],
    force: Annotated[bool, typer.Option("--force", "-f", help="Skip confirmation")] = False,
) -> None:
    """
    Clean/neutralize a database for local development.

    This will:
    - Reset admin password to 'admin'
    - Reset first 50 user passwords to 'odoo'
    - Disable crons and automated actions
    - Remove mail servers and add local MailHog server
    - Set web.base.url to localhost:8069
    - Disable OAuth providers
    - Extend database expiration to 2050
    - Uninstall saas modules
    """
    if not db_service.database_exists(name):
        error(f"Database '{name}' does not exist")
        raise typer.Exit(1)

    if not force:
        console.print("[yellow]This will modify the database for local development.[/yellow]")
        console.print("Changes include: reset passwords, disable crons, remove mail servers, etc.")
        if not confirm(f"Clean database '{name}'?"):
            console.print("[dim]Cancelled[/dim]")
            raise typer.Exit(0)

    try:
        info(f"Cleaning database '{name}'")
        db_service.clean_database(name)
        success(f"Database '{name}' cleaned")

        console.print("\n[dim]Changes made:[/dim]")
        console.print("  - Admin login: admin / admin")
        console.print("  - First 50 users: <email> / odoo")
        console.print("  - Crons disabled")
        console.print("  - Mail servers removed, MailHog added (localhost:1025)")
        console.print("  - web.base.url set to http://localhost:8069")
        console.print("  - OAuth providers disabled")
        console.print("  - Database expiration extended to 2050")

    except Exception as e:
        error(str(e))
        raise typer.Exit(1)
