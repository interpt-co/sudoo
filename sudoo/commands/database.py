"""Database management commands."""

from typing import Annotated

import typer

from sudoo.services import database as db_service
from sudoo.services import odoo_database
from sudoo.utils.terminal import confirm, console, create_table, error, info, success, warning
from sudoo.utils.version import validate_version


def list_databases() -> None:
    """List all local Odoo databases."""
    databases = db_service.list_databases()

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
    if template:
        # Create from template (just copy the database)
        info(f"Creating database '{name}' from template '{template}'")
        db_service.create_database(name, template=template)
        success(f"Database '{name}' created from template '{template}'")
    else:
        validate_version(version)
        info(f"Creating database '{name}' with Odoo {version}")
        module_list = [m.strip() for m in modules.split(",") if m.strip()]
        odoo_database.create_odoo_database(name, version, module_list, demo=not no_demo, language=language)
        success(f"Database '{name}' created and initialized with Odoo {version}")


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

    info(f"Removing database '{name}'")
    db_service.drop_database(name, remove_filestore=not keep_filestore)
    success(f"Database '{name}' removed")


def rename_database(
    old_name: Annotated[str, typer.Argument(help="Current database name")],
    new_name: Annotated[str, typer.Argument(help="New database name")],
    keep_filestore: Annotated[bool, typer.Option("--keep-filestore", help="Don't rename filestore")] = False,
) -> None:
    """Rename a database and its filestore."""
    info(f"Renaming database '{old_name}' to '{new_name}'")
    db_service.rename_database(old_name, new_name, rename_filestore=not keep_filestore)
    success(f"Database renamed from '{old_name}' to '{new_name}'")


def _warn_of_missing_code(name: str, modules: list[str]) -> None:
    """Say which modules of a copy Odoo could not make safe, because their code is not on this computer."""
    if modules:
        more = f" and {len(modules) - 10} more" if len(modules) > 10 else ""
        warning(
            f"The code of these modules is not on this computer, so what they are connected to could not be switched "
            f"off: {', '.join(modules[:10])}{more}. Before you use the copy with their code, run 'sudoo db clean "
            f"{name}' in a folder that contains it."
        )


def restore_database(
    name: Annotated[str, typer.Argument(help="Name for the restored database")],
    dump_path: Annotated[str, typer.Argument(help="Path to the backup (.zip, .dump, .sql, .sql.gz)")],
    no_neutralize: Annotated[bool, typer.Option("--no-neutralize", help="Skip neutralization after restore")] = False,
    production: Annotated[
        bool, typer.Option("--production", help="Production mode: skip neutralization, keep database as-is")
    ] = False,
    replace: Annotated[
        bool, typer.Option("--replace", help="Put the backup in the place of an existing database")
    ] = False,
    force: Annotated[bool, typer.Option("--force", "-f", help="Skip confirmation of --replace")] = False,
) -> None:
    """Restore a database from a backup and neutralize it for development.

    Takes the zip of Odoo's database manager or of Odoo.sh (dump.sql and filestore), a PostgreSQL custom format file
    (.dump) and plain SQL (.sql, .sql.gz). For a database on Odoo.sh, download a backup on the Backups tab of the
    branch and restore that file.

    A name that exists already is refused, unless you add --replace. When something fails, nothing is changed.
    """
    neutralize = not (no_neutralize or production)
    if replace and not force and db_service.database_exists(name):
        if not confirm(f"Database '{name}' exists. Delete it and put the backup in its place?"):
            console.print("[dim]Cancelled[/dim]")
            raise typer.Exit(0)

    info(f"Restoring database '{name}' from {dump_path}")
    unknown = odoo_database.restore_database(name, dump_path, neutralize=neutralize, replace=replace)
    if neutralize:
        success(f"Database '{name}' restored and neutralized. Sign in with admin / admin.")
        _warn_of_missing_code(name, unknown)
    else:
        success(f"Database '{name}' restored. Mail, payments and scheduled actions in it are live.")


def clean_database(
    name: Annotated[str, typer.Argument(help="Name of the database to clean")],
    force: Annotated[bool, typer.Option("--force", "-f", help="Skip confirmation")] = False,
) -> None:
    """
    Clean/neutralize a database for local development.

    This will:
    - Switch off mail, payment providers, deliveries, scheduled actions and other connections (Odoo's own neutralize)
    - Reset admin password to 'admin'
    - Reset first 50 user passwords to 'odoo'
    - Remove mail servers and add local MailHog server
    - Set web.base.url to localhost:8069
    - Extend database expiration to 2050
    - Uninstall saas modules
    """
    if not db_service.database_exists(name):
        error(f"Database '{name}' does not exist")
        raise typer.Exit(1)

    if not force:
        console.print("[yellow]This will modify the database for local development.[/yellow]")
        console.print("Changes include: reset passwords, switch off payments and crons, remove mail servers, etc.")
        if not confirm(f"Clean database '{name}'?"):
            console.print("[dim]Cancelled[/dim]")
            raise typer.Exit(0)

    info(f"Cleaning database '{name}'")
    unknown = odoo_database.clean_database(name)
    success(f"Database '{name}' cleaned")

    console.print("\n[dim]Changes made:[/dim]")
    console.print("  - Mail, payment providers, deliveries, crons and other connections switched off by Odoo")
    console.print("  - Admin login: admin / admin")
    console.print("  - First 50 users: <email> / odoo")
    console.print("  - Mail servers removed, MailHog added (localhost:1025)")
    console.print("  - web.base.url set to http://localhost:8069")
    console.print("  - Database expiration extended to 2050")
    _warn_of_missing_code(name, unknown)
