"""Databases of a local Odoo, against a real PostgreSQL that this file starts for itself, and a run of tests."""

import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sudoo.exceptions import DatabaseError, DatabaseExists, OdooError
from sudoo.services import database as db
from sudoo.services.odoo_bin import run_tests
from sudoo.services.odoo_database import create_odoo_database, restore_database

BACKUP = """--
-- PostgreSQL database dump
--
SET setting_of_a_newer_server = 0;
CREATE TABLE public.ir_module_module (name varchar, state varchar, latest_version varchar);
ALTER TABLE public.ir_module_module OWNER TO role_of_the_original_server;
COPY public.ir_module_module (name, state, latest_version) FROM stdin;
base	installed	19.0.1.3
\\.
--
-- PostgreSQL database dump complete
--
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    places = [str(path) for path in sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)]
    control = next(filter(None, (shutil.which("pg_ctl", path=place) for place in [*places, None])), None)
    if control is None:
        pytest.skip("the PostgreSQL server is not installed")
    folder = tmp_path_factory.mktemp("pg")
    subprocess.run([control, "init", "-s", "-D", folder / "data", "-o", "-U tester -A trust"], check=True)
    options = f"-k {folder} -c listen_addresses='' -c fsync=off"
    start = [control, "start", "-s", "-w", "-D", folder / "data", "-l", folder / "log", "-o", options]
    subprocess.run(start, check=True)
    yield str(folder)
    subprocess.run([control, "stop", "-s", "-m", "immediate", "-D", folder / "data"], check=True)


@pytest.fixture
def databases(server, config):
    """The names of all databases. One of them, shop, is in use and has a file."""
    config.pg_host, config.pg_user = server, "tester"
    for left in db.list_databases():
        db.drop_database(left.name)
    db.create_database("shop")
    db.run_queries("shop", ["CREATE TABLE precious ()"])
    file = db.get_filestore_path("shop") / "ab" / "abcd"
    file.parent.mkdir(parents=True)
    file.write_text("invoice")
    return lambda: [found.name for found in db.list_databases()]


def test_only_a_complete_backup_takes_the_place_of_a_database(databases, tmp_path):
    good, broken, cut_off = tmp_path / "good.sql", tmp_path / "broken.sql", tmp_path / "cut_off.sql"
    good.write_text(BACKUP)
    broken.write_text(BACKUP.replace("CREATE TABLE", "CREATE TABEL"))
    cut_off.write_text(BACKUP[: BACKUP.index("\\.")])
    file = db.get_filestore_path("shop") / "ab" / "abcd"

    with pytest.raises(DatabaseExists):
        restore_database("shop", good, neutralize=False)
    for backup in (broken, cut_off):
        with pytest.raises(DatabaseError):
            restore_database("shop", backup, neutralize=False, replace=True)
    db.run_queries("shop", ["SELECT * FROM precious"])
    assert (databases(), file.read_text()) == (["shop"], "invoice")

    restore_database("shop", good, neutralize=False, replace=True)
    assert (databases(), db.get_database_version("shop"), file.exists()) == (["shop"], "19.0", False)


def test_a_new_name_takes_the_files_along_and_never_the_place_of_another_database(databases):
    db.create_database("other")
    with pytest.raises(DatabaseExists):
        db.rename_database("shop", "other")
    db.rename_database("shop", "store")
    db.run_queries("store", ["SELECT * FROM precious"])
    file = db.get_filestore_path("store") / "ab" / "abcd"
    assert (sorted(databases()), file.read_text()) == (["other", "store"], "invoice")


def test_a_copy_that_odoo_could_not_make_safe_is_not_there(databases, tmp_path):
    (tmp_path / "backup.sql").write_text(BACKUP)
    with (
        patch("sudoo.services.odoo_bin.prepare_odoo"),
        patch("sudoo.services.odoo_bin.build_command", return_value=["false"]),
        pytest.raises(DatabaseError, match="NOT safe"),
    ):
        restore_database("copy", tmp_path / "backup.sql")
    assert databases() == ["shop"]


def test_a_failed_creation_leaves_the_name_free(databases):
    with patch("sudoo.services.odoo_bin.prepare_odoo"), patch("sudoo.services.odoo_bin.init_database") as init:
        for init.side_effect in (OdooError("no Python"), [MagicMock(returncode=1)]):
            with pytest.raises(OdooError):
                create_odoo_database("demo", "19.0", ["base"])
        with pytest.raises(DatabaseExists):
            create_odoo_database("shop", "19.0", ["base"])
    assert databases() == ["shop"]


def test_a_run_without_tests_is_not_a_success():
    """Since 19.0, -i alone runs no test of an installed module, and Odoo still ends with 0."""

    def odoo_ran(count):
        said = f"0 failed, 0 error(s) of {count} tests when loading database 'demo'"
        return [sys.executable, "-c", f"import sys; sys.stderr.write({said!r})"]

    with patch("sudoo.services.odoo_bin.prepare_odoo"), patch("sudoo.services.odoo_bin.build_command") as build:
        build.return_value = odoo_ran(3)
        assert run_tests("19.0", "demo", ["my_module"]).returncode == 0
        arguments = build.call_args.kwargs["extra_args"]
        assert arguments[arguments.index("-i") + 1] == arguments[arguments.index("-u") + 1] == "my_module"
        build.return_value = odoo_ran(0)
        with pytest.raises(OdooError, match="No test ran for my_module"):
            run_tests("19.0", "demo", ["my_module"])
