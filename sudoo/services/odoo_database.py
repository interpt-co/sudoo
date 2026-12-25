"""Whole Odoo databases: set up a new one, restore a backup, make a copy safe for tests."""

import gzip
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO, cast

import psycopg2

from sudoo.config import get_config
from sudoo.exceptions import DatabaseError, DatabaseExists, OdooError, SudooError
from sudoo.services import database as db
from sudoo.services import odoo_bin
from sudoo.utils.paths import get_filestore_path
from sudoo.utils.terminal import last_lines, warning
from sudoo.utils.version import validate_version

# What makes a copy easy to work with on this computer. Odoo itself switches off what reaches other people (see
# clean_database), so nothing of that is listed here.
_LOCAL_SETTINGS = [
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
    # Uninstall saas modules
    "UPDATE ir_module_module SET state='uninstalled' WHERE name ilike '%saas%'",
    "DELETE FROM ir_ui_view WHERE name ilike '%saas%'",
    # Mail goes to MailHog and nowhere else
    "DELETE FROM ir_mail_server",
    """
    INSERT INTO ir_mail_server (name, smtp_host, smtp_port, smtp_encryption, active, smtp_authentication)
    VALUES ('MailHog', 'localhost', 1025, 'none', 't', 'login')
    """,
]

# An error of psql with VERBOSITY=verbose: its code and its text. Notices and warnings have the classes 00 and 01.
_SQL_ERROR = re.compile(r"(?:psql:\S+ )?\w+:  (?!0[01])([0-9A-Z]{5}): (.+)")

# Errors after which the data is still complete: this server does not know the owner of the original one, a setting of
# another PostgreSQL version or an extension, or only its administrator may change an extension.
_HARMLESS_ERRORS = {"42704", "42501", "42710", "42P06", "0A000", "58P01", "42883"}


def create_odoo_database(
    name: str, version: str, modules: list[str], demo: bool = True, language: str = "en_US"
) -> None:
    """Create a database and set Odoo up in it. When that fails, the name is free for the next try."""
    db.validate_database_name(name)
    if db.database_exists(name):
        raise DatabaseExists(f"Database '{name}' already exists")
    odoo_bin.prepare_odoo(version)
    with _new_database(name):
        result = odoo_bin.init_database(version=version, database=name, modules=modules, demo=demo, language=language)
        if result.returncode != 0:
            raise OdooError(f"Odoo could not set up '{name}'. Its messages above say why. Nothing was created.")


def restore_database(name: str, dump_path: str | Path, neutralize: bool = True, replace: bool = False) -> list[str]:
    """Restore a backup under a name: a zip of Odoo or Odoo.sh, a pg_dump file, or SQL (also as .gz).

    A failure changes nothing, also when ``replace`` puts the backup in the place of an existing database.

    Returns what clean_database returns.
    """
    dump_path = Path(dump_path).expanduser()
    if not dump_path.is_file():
        raise DatabaseError(f"Dump file not found: {dump_path}")
    db.validate_database_name(name)
    if db.database_exists(name) and not replace:
        raise DatabaseExists(
            f"Database '{name}' already exists. It was not changed. Choose another name, or add --replace to put the "
            "backup in its place."
        )

    unknown: list[str] = []
    copy = f"unfinished-{secrets.token_hex(6)}"  # it takes its own name when everything in it is done
    with _new_database(copy), tempfile.TemporaryDirectory() as folder:
        dump, filestore = _unpack(dump_path, Path(folder))
        # Loading can take long, so what else can fail comes first when the backup says which Odoo it needs.
        if neutralize and dump != dump_path and (needed := _version_in_manifest(dump)):
            _prepare_odoo_for_backup(needed)
        _load(copy, dump)
        version = db.get_database_version(copy)
        if version is None:
            raise DatabaseError(f"There is no Odoo database in {dump_path}.")
        if neutralize:
            _prepare_odoo_for_backup(version)
            unknown = clean_database(copy)
        if filestore:
            shutil.copytree(filestore, get_filestore_path(copy))
        if replace and db.database_exists(name):
            _replace(name, copy)
        else:
            db.rename_database(copy, name)
    return unknown


def clean_database(name: str) -> list[str]:
    """Make a copy of a database safe for tests and easy to sign in to.

    Odoo switches off everything that reaches other people: mail, payments, deliveries, bank links, scheduled actions.
    Each module brings its own part of that, so only Odoo knows all of it. It also marks the database as neutralized,
    when every part worked.

    Returns the installed modules whose code is not on this computer: Odoo could not switch off what they do.
    """
    version = db.get_database_version(name)
    if version is None:
        raise DatabaseError(f"There is no Odoo in database '{name}'.")
    validate_version(version)

    odoo_bin.prepare_odoo(version)
    # The connection is named also when it is the default one: Odoo has to change this database and no other.
    command = odoo_bin.build_command(version, name, "neutralize", extra_args=odoo_bin.connection_args())
    result = subprocess.run(command, capture_output=True)
    if result.returncode != 0:
        raise DatabaseError(
            "Odoo could not switch off mail, payments and the other connections, so the copy is NOT safe for tests. "
            f"Odoo says: {last_lines(result.stderr)}"
        )
    db.run_queries(name, _LOCAL_SETTINGS)
    return _modules_without_code(name, version)


def _modules_without_code(name: str, version: str) -> list[str]:
    folders = odoo_bin.get_addon_folders(version)
    if not any((folder / "base").is_dir() for folder in folders):
        return []  # an installed Odoo that keeps its modules in a place that only it knows
    with db.get_connection(database=name) as conn, conn.cursor() as cur:
        # What was imported from a file or made with Studio has no code. Not every database has the column for it.
        cur.execute("""
            SELECT name FROM ir_module_module m
             WHERE state IN ('installed', 'to upgrade', 'to remove')
               AND coalesce(to_jsonb(m)->>'imported', 'false') = 'false'
             ORDER BY name
        """)
        installed = [row[0] for row in cur.fetchall()]
    return [module for module in installed if not any((folder / module).is_dir() for folder in folders)]


def _version_in_manifest(dump: Path) -> str | None:
    """The Odoo version of a backup. Odoo writes it in a file next to the dump, other programs do not."""
    try:
        return str(json.loads((dump.parent / "manifest.json").read_text())["major_version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _prepare_odoo_for_backup(version: str) -> None:
    validate_version(version)
    try:
        odoo_bin.prepare_odoo(version)
    except SudooError as e:
        raise OdooError(
            f"The backup was not restored, because Odoo {version}, which makes the copy safe for tests, could not be "
            f"prepared on this computer. That is not a fault of the backup. {e}"
        ) from e


def _unpack(dump_path: Path, folder: Path) -> tuple[Path, Path | None]:
    """The dump and the filestore in a backup of Odoo. Every other file is the dump itself."""
    if not zipfile.is_zipfile(dump_path):
        return dump_path, None
    try:
        with zipfile.ZipFile(dump_path) as zf:
            zf.extractall(folder)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as e:  # damaged, cut off or with a password
        raise DatabaseError(f"{dump_path} cannot be unpacked: {e}") from e
    dump = next(folder.rglob("dump.sql"), None)
    if dump is None:
        raise DatabaseError(f"There is no dump.sql in {dump_path}.")
    filestore = dump.parent / "filestore"
    return dump, filestore if filestore.is_dir() else None


@contextmanager
def _as_sql(dump: Path) -> Iterator[IO[bytes]]:
    """The SQL of a dump, whatever its format is."""
    with open(dump, "rb") as file:
        start = file.read(5)
    if start == b"PGDMP":
        command = ["pg_restore", "--no-owner", "--no-privileges", "-f", "-", str(dump)]
        with tempfile.TemporaryFile() as messages:
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=messages) as converter:
                assert converter.stdout is not None
                yield converter.stdout
            if converter.returncode != 0:
                messages.seek(0)
                raise DatabaseError(f"{dump} cannot be read: {last_lines(messages.read())}")
    elif start.startswith(b"\x1f\x8b"):
        with gzip.open(dump) as unpacked:
            yield cast(IO[bytes], unpacked)
    else:
        with open(dump, "rb") as file:
            yield file


def _load(name: str, dump: Path) -> None:
    """Load a dump into a new database. psql goes on after an error, so what it says decides whether all is there."""
    config = get_config()
    command = ["psql", "-X", "-q", "-w", "-v", "VERBOSITY=verbose", "-d", name]
    for option, value in (("-h", config.pg_host), ("-p", str(config.pg_port)), ("-U", config.pg_user)):
        if value:
            command.extend([option, value])
    env = {**os.environ, "PGPASSWORD": config.pg_password} if config.pg_password else None

    start = end = b""
    with tempfile.TemporaryFile() as messages:
        # psql that cannot connect ends at once, and the pipe to it breaks. Its message says why.
        with (
            suppress(BrokenPipeError),
            _as_sql(dump) as sql,
            subprocess.Popen(
                command, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=messages
            ) as psql,
        ):
            assert psql.stdin is not None
            try:
                while part := sql.read(1 << 20):
                    if not start and re.search(rb"^\\connect ", part, re.MULTILINE):
                        raise DatabaseError(
                            f"{dump} would load itself into a database of its own choice. Make it again with pg_dump "
                            "without --create (-C)."
                        )
                    start = start or part[:1000]
                    end = (end + part)[-1000:]
                    psql.stdin.write(part)
            except (EOFError, gzip.BadGzipFile, zlib.error) as e:
                raise DatabaseError(f"{dump} cannot be unpacked: {e}") from e

        messages.seek(0)
        errors: dict[str, str] = {}
        for line in messages:
            if found := _SQL_ERROR.match(line.decode(errors="replace")):
                errors.setdefault(found[1], found[2])
        messages.seek(0)
        if psql.returncode != 0:
            raise DatabaseError(f"The backup could not be loaded: {last_lines(messages.read())}")
    if errors.keys() - _HARMLESS_ERRORS:
        raise DatabaseError("The backup could not be loaded completely: " + "; ".join(errors.values()))
    if b"PostgreSQL database dump" in start and b"PostgreSQL database dump complete" not in end:
        raise DatabaseError(f"The end of the backup is missing: {dump} was cut off. Download or copy it again.")


@contextmanager
def _new_database(name: str) -> Iterator[None]:
    """A database that is removed again when what happens to it fails or is stopped."""
    # An assistant stops a command that takes long with this signal, and then the cleaning up has to happen too.
    before = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    has_files = get_filestore_path(name).exists()  # kept from an older database of this name
    try:
        db.create_database(name)  # outside of the inner part: a database that was there already must stay
        try:
            yield
        except BaseException:
            with suppress(DatabaseError, psycopg2.Error, OSError):  # the error that led here is the one to show
                db.drop_database(name, remove_filestore=not has_files)
            raise
    finally:
        signal.signal(signal.SIGTERM, before)


def _replace(name: str, new: str) -> None:
    """Put a finished database in the place of another one, which is dropped last, when the new one is there."""
    old = new.replace("unfinished", "replaced")
    try:
        db.rename_database(name, old)
        db.rename_database(new, name)
    except BaseException:
        for now, before in ((name, new), (old, name)):  # what did not happen yet is refused, and changes nothing
            with suppress(DatabaseError, OSError):
                db.rename_database(now, before)
        raise
    try:
        db.drop_database(old)
    except (DatabaseError, psycopg2.Error, OSError) as e:
        warning(
            f"The backup is in place, but the database that was there before could not be removed completely: {e}. "
            f"Remove what is left of it: 'sudoo db remove {old}', and the folder {get_filestore_path(old)}."
        )
