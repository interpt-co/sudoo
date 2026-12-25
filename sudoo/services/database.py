"""PostgreSQL database operations service."""

import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

from sudoo.config import get_config
from sudoo.exceptions import DatabaseError, DatabaseExists, DatabaseNotFound, InvalidDatabaseName
from sudoo.utils.paths import get_filestore_path

# Valid database name pattern (Odoo requirements)
RE_ODOO_DBNAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")


@dataclass
class DatabaseInfo:
    """Information about a database."""

    name: str
    size: str
    owner: str
    encoding: str


def validate_database_name(name: str) -> None:
    """Validate that the database name is valid for Odoo."""
    if not RE_ODOO_DBNAME.match(name):
        raise InvalidDatabaseName(
            f"'{name}' is not a valid database name. "
            "Only alphanumerical characters, underscore, hyphen and dot are allowed, "
            "and it must start with a letter or number."
        )


@contextmanager
def get_connection(database: str = "postgres") -> Iterator[psycopg2.extensions.connection]:
    """Get a database connection."""
    config = get_config()
    conn_params = {
        "host": config.pg_host,
        "port": config.pg_port,
        "database": database,
    }
    if config.pg_user:
        conn_params["user"] = config.pg_user
    if config.pg_password:
        conn_params["password"] = config.pg_password

    try:
        conn = psycopg2.connect(**conn_params)
        conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
        yield conn
    except psycopg2.OperationalError as e:
        raise DatabaseError(f"Failed to connect to database: {e}") from e
    finally:
        if "conn" in locals():
            conn.close()


def list_databases() -> list[DatabaseInfo]:
    """List all Odoo databases (excluding system databases)."""
    system_dbs = ("postgres", "template0", "template1")

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
                SELECT
                    datname,
                    pg_size_pretty(pg_database_size(datname)),
                    pg_catalog.pg_get_userbyid(datdba),
                    pg_encoding_to_char(encoding)
                FROM pg_database
                WHERE datistemplate = false
                ORDER BY datname
            """)
        rows = cur.fetchall()

    return [
        DatabaseInfo(name=row[0], size=row[1], owner=row[2], encoding=row[3])
        for row in rows
        if row[0] not in system_dbs
    ]


def database_exists(name: str) -> bool:
    """Check if a database exists."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
        return cur.fetchone() is not None


def create_database(name: str, template: str | None = None) -> None:
    """Create a new database."""
    validate_database_name(name)

    if database_exists(name):
        raise DatabaseExists(f"Database '{name}' already exists")

    with get_connection() as conn, conn.cursor() as cur:
        if template:
            cur.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template))
            )
        else:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def drop_database(name: str, remove_filestore: bool = True) -> None:
    """Drop a database and optionally remove its filestore."""
    if not database_exists(name):
        raise DatabaseNotFound(f"Database '{name}' does not exist")

    # Terminate all connections to the database
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
                SELECT pg_terminate_backend(pg_stat_activity.pid)
                FROM pg_stat_activity
                WHERE pg_stat_activity.datname = %s
                AND pid <> pg_backend_pid()
            """,
            (name,),
        )

        cur.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))

    # Remove filestore
    if remove_filestore:
        filestore_path = get_filestore_path(name)
        if filestore_path.exists():
            shutil.rmtree(filestore_path)


def rename_database(old_name: str, new_name: str, rename_filestore: bool = True) -> None:
    """Rename a database and optionally its filestore."""
    validate_database_name(new_name)

    if not database_exists(old_name):
        raise DatabaseNotFound(f"Database '{old_name}' does not exist")

    if database_exists(new_name):
        raise DatabaseExists(f"Database '{new_name}' already exists")

    # Terminate all connections to the database
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
                SELECT pg_terminate_backend(pg_stat_activity.pid)
                FROM pg_stat_activity
                WHERE pg_stat_activity.datname = %s
                AND pid <> pg_backend_pid()
            """,
            (old_name,),
        )

        cur.execute(
            sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(old_name), sql.Identifier(new_name))
        )

    # Rename filestore
    if rename_filestore:
        old_filestore = get_filestore_path(old_name)
        new_filestore = get_filestore_path(new_name)
        if new_filestore.exists() and old_filestore.exists():
            # Left behind by an older database of this name. Files are named after their content, so both can be joined.
            shutil.copytree(old_filestore, new_filestore, dirs_exist_ok=True)
            shutil.rmtree(old_filestore)
        elif old_filestore.exists():
            old_filestore.rename(new_filestore)


def get_database_version(name: str) -> str | None:
    """Get the Odoo version of a database from ir_module_module."""
    if not database_exists(name):
        raise DatabaseNotFound(f"Database '{name}' does not exist")

    try:
        with get_connection(database=name) as conn, conn.cursor() as cur:
            cur.execute("""
                    SELECT latest_version FROM ir_module_module
                    WHERE name = 'base'
                """)
            row = cur.fetchone()
            if row and row[0]:
                # Version format is like "16.0.1.0.0", we want "16.0"
                parts = row[0].split(".")
                if len(parts) >= 2:
                    return f"{parts[0]}.{parts[1]}"
    except psycopg2.Error:
        pass
    return None


def run_queries(name: str, queries: list[str]) -> bool:
    """Run a list of SQL queries on a database."""
    if not database_exists(name):
        raise DatabaseNotFound(f"Database '{name}' does not exist")

    try:
        with get_connection(database=name) as conn, conn.cursor() as cur:
            for query in queries:
                cur.execute(query)
        return True
    except psycopg2.Error as e:
        raise DatabaseError(f"Query execution failed: {e}") from e
