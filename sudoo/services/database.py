"""PostgreSQL database operations service."""

import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

from sudoo.config import get_config
from sudoo.exceptions import DatabaseError, DatabaseExists, DatabaseNotFound, InvalidDatabaseName
from sudoo.utils.paths import get_filestore_path

log = logging.getLogger(__name__)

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
        if old_filestore.exists():
            old_filestore.rename(new_filestore)


def get_database_version(name: str) -> str | None:
    """Get the Odoo version of a database from ir_module_module."""
    if not database_exists(name):
        raise DatabaseNotFound(f"Database '{name}' does not exist")

    try:
        with get_connection(database=name) as conn, conn.cursor() as cur:
            cur.execute("""
                    SELECT latest_version FROM ir_module_module
                    WHERE name = 'base' AND state = 'installed'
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


# Neutralization queries for cleaning databases
CLEAN_QUERIES = [
    # Find admin user and reset its login and password to 'admin'
    """
    WITH admin_candidates AS (
        SELECT id, 1 as prio, active FROM res_users
         WHERE id IN (SELECT res_id FROM ir_model_data
                       WHERE model = 'res.users' AND (module, name) = ('base', 'user_admin'))
         UNION
        SELECT id, 2 as prio, active FROM res_users
         WHERE login = 'admin'
         UNION
        SELECT id, 3 as prio, active FROM res_users
         WHERE id IN (SELECT uid FROM res_groups_users_rel
                       WHERE gid IN (SELECT res_id FROM ir_model_data
                                      WHERE model = 'res.groups' AND (module, name) = ('base', 'group_system')))
         UNION
        SELECT id, 99 as prio, active FROM res_users
    )
    UPDATE res_users SET login='admin', password='admin'
     WHERE id IN (SELECT id FROM admin_candidates
                   WHERE active = TRUE ORDER BY prio ASC, id ASC LIMIT 1)
    """,
    # Reset password for first 50 users to 'odoo'
    """
    UPDATE res_users SET password='odoo'
    WHERE login != 'admin' AND password IS NOT NULL AND id IN (
        SELECT id FROM res_users WHERE active='True' ORDER BY id ASC LIMIT 50
    )
    """,
    # Clear TOTP secrets
    """
    DO $$ BEGIN IF (EXISTS (
        SELECT * FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'res_users' AND column_name='totp_secret'
        ))
        THEN UPDATE res_users SET totp_secret = NULL WHERE id IN (
            SELECT id FROM res_users WHERE active='True' ORDER BY id ASC LIMIT 51
        );
    END IF; END; $$
    """,
    # Remove enterprise code and extend expiration
    "DELETE FROM ir_config_parameter where key ='database.enterprise_code'",
    "UPDATE ir_config_parameter SET value='2050-12-12 00:00:00' WHERE key='database.expiration_date'",
    # Set URLs for local development
    "DELETE FROM ir_config_parameter WHERE key='report.url'",
    "DELETE FROM ir_config_parameter WHERE key='auth_totp.policy'",
    "UPDATE ir_config_parameter SET value='http://localhost:8069' WHERE key='web.base.url'",
    # Disable automated actions
    "UPDATE ir_cron SET active='False'",
    # Remove mail servers
    """DO $$ BEGIN IF (EXISTS (SELECT * FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'fetchmail_server'))
    THEN DELETE FROM fetchmail_server; END IF; END; $$""",
    "DELETE FROM ir_mail_server",
    # Disable OAuth providers
    """DO $$ BEGIN IF (EXISTS (SELECT * FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'auth_oauth_provider'))
    THEN UPDATE auth_oauth_provider SET enabled = false; END IF; END; $$""",
    # Remove OCN/push notification settings
    "DELETE FROM ir_config_parameter WHERE key IN ('ocn.ocn_push_notification','odoo_ocn.project_id', 'ocn.uuid')",
    # Uninstall saas modules
    "UPDATE ir_module_module SET state='uninstalled' WHERE name ilike '%saas%'",
    "DELETE FROM ir_ui_view WHERE name ilike '%saas%'",
    # Clear website domains
    """DO $$ BEGIN IF (EXISTS (
        SELECT * FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'website' AND column_name='domain'
        ))
        THEN UPDATE website SET domain = NULL;
    END IF; END; $$
    """,
    # Mark as neutralized
    """
    INSERT INTO ir_config_parameter (key, value)
    VALUES ('database.is_neutralized', true)
        ON CONFLICT (key) DO UPDATE SET value = 'true';
    """,
    # Add MailHog mail server
    """
    INSERT INTO ir_mail_server (name, smtp_host, smtp_port, smtp_encryption, active, smtp_authentication)
    VALUES ('MailHog', 'localhost', 1025, 'none', 't', 'login')
    """,
]


def _pg_env() -> dict[str, str]:
    """Build environment dict with PostgreSQL connection info for subprocess calls."""
    config = get_config()
    env = os.environ.copy()
    if config.pg_password:
        env["PGPASSWORD"] = config.pg_password
    return env


def _pg_args() -> list[str]:
    """Build common PostgreSQL connection arguments."""
    config = get_config()
    args = ["-h", config.pg_host, "-p", str(config.pg_port)]
    if config.pg_user:
        args.extend(["-U", config.pg_user])
    return args


def restore_database(name: str, dump_path: str | Path, neutralize: bool = True) -> None:
    """Restore a database from a dump file.

    Handles three dump formats:
    - Odoo zip dumps (zip containing dump.sql + optional filestore/)
    - PostgreSQL custom format dumps (pg_restore)
    - Plain SQL dumps (psql)

    After restore, optionally neutralizes the database for local development.

    Args:
        name: Database name to create and restore into.
        dump_path: Path to the dump file.
        neutralize: If True, run clean_database() after restore.
    """
    dump_path = Path(dump_path)
    if not dump_path.exists():
        raise DatabaseError(f"Dump file not found: {dump_path}")

    validate_database_name(name)

    # Create the database if it doesn't exist
    if not database_exists(name):
        create_database(name)

    env = _pg_env()
    pg = _pg_args()

    if zipfile.is_zipfile(dump_path):
        log.info("Detected zip dump format")
        with tempfile.TemporaryDirectory() as tmp:
            try:
                with zipfile.ZipFile(dump_path) as zf:
                    zf.extractall(tmp)
            except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as e:  # damaged, cut off or with a password
                raise DatabaseError(f"{dump_path} cannot be unpacked: {e}") from e

            # Find dump.sql
            sql_file = None
            for root, _dirs, files in os.walk(tmp):
                for f in files:
                    if f == "dump.sql":
                        sql_file = os.path.join(root, f)
                        break
                if sql_file:
                    break

            if sql_file:
                subprocess.run(
                    ["psql", *pg, "-d", name, "-f", sql_file, "-q"],
                    env=env,
                    check=False,
                    capture_output=True,
                )
            else:
                raise DatabaseError("No dump.sql found in zip archive")

            # Copy filestore if present
            for root, dirs, _files in os.walk(tmp):
                if "filestore" in dirs:
                    fs_src = os.path.join(root, "filestore")
                    fs_dst = get_filestore_path(name)
                    fs_dst.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(fs_src, fs_dst, dirs_exist_ok=True)
                    break
    else:
        # Try pg_restore (custom format) first, fall back to plain SQL
        result = subprocess.run(
            ["pg_restore", *pg, "-d", name, "--no-owner", "--no-privileges", str(dump_path)],
            env=env,
            capture_output=True,
        )
        if result.returncode != 0:
            log.info("pg_restore failed, trying plain SQL restore")
            subprocess.run(
                ["psql", *pg, "-d", name, "-f", str(dump_path), "-q"],
                env=env,
                check=False,
                capture_output=True,
            )

    log.info("Database '%s' restored from %s", name, dump_path)

    if neutralize:
        log.info("Neutralizing database '%s'", name)
        clean_database(name)


def clean_database(name: str) -> None:
    """Clean/neutralize a database for local development."""
    run_queries(name, CLEAN_QUERIES)
