"""PostgreSQL template database bootstrap and fast per-run cloning for Odoo evals."""

from __future__ import annotations

import logging
import shutil
import subprocess
import time
from pathlib import Path

from evals.config import DEFAULT_TEMPLATE_MODULES, OdooRuntimeConfig, find_free_port, get_odoo_runtime

logger = logging.getLogger(__name__)


def _psql(sql: str, database: str = "postgres") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["psql", "-v", "ON_ERROR_STOP=1", "-d", database, "-tAc", sql],
        capture_output=True,
        text=True,
        check=False,
    )


def db_exists(db_name: str) -> bool:
    res = _psql(f"SELECT 1 FROM pg_database WHERE datname = '{db_name}';")
    return res.returncode == 0 and res.stdout.strip() == "1"


def terminate_connections(db_name: str) -> None:
    _psql(
        f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        f"WHERE datname = '{db_name}' AND pid <> pg_backend_pid();"
    )


def drop_db(db_name: str, data_dir: Path | None = None) -> None:
    """Drop an ephemeral eval database and clean up its filestore."""
    terminate_connections(db_name)
    res = _psql(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE);')
    if res.returncode != 0:
        logger.warning("Failed to drop DB %s: %s", db_name, res.stderr.strip())
    if data_dir is not None:
        fs_dir = data_dir / "filestore" / db_name
        if fs_dir.is_dir():
            shutil.rmtree(fs_dir, ignore_errors=True)


def bootstrap_template(
    version: str,
    *,
    modules: list[str] | None = None,
    force: bool = False,
) -> OdooRuntimeConfig:
    """Create and initialize a reusable PostgreSQL template DB for an Odoo version."""
    rt = get_odoo_runtime(version)
    if not rt.python_bin.is_file():
        raise FileNotFoundError(f"Odoo Python not found for {rt.version}: {rt.python_bin}")
    if not rt.odoo_bin.is_file():
        raise FileNotFoundError(f"odoo-bin not found for {rt.version}: {rt.odoo_bin}")

    if db_exists(rt.template_db):
        if not force:
            logger.info("Template DB %s already exists; skipping bootstrap.", rt.template_db)
            return rt
        drop_db(rt.template_db, rt.data_dir)

    rt.data_dir.mkdir(parents=True, exist_ok=True)
    mods = ",".join(modules or DEFAULT_TEMPLATE_MODULES)
    http_port = find_free_port()
    gevent_port = find_free_port()

    cmd = [
        str(rt.python_bin),
        str(rt.odoo_bin),
        "-d",
        rt.template_db,
        f"--data-dir={rt.data_dir}",
        f"--addons-path={rt.addons_path_arg}",
        "-i",
        mods,
        "--without-demo=all",
        "--stop-after-init",
        f"--http-port={http_port}",
        f"--gevent-port={gevent_port}",
        "--log-level=warn",
    ]
    t0 = time.monotonic()
    logger.info("Bootstrapping template DB %s (%s) with modules: %s", rt.template_db, rt.version, mods)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    elapsed = time.monotonic() - t0
    if proc.returncode != 0:
        tail = (proc.stdout + "\n" + proc.stderr)[-3000:]
        drop_db(rt.template_db, rt.data_dir)
        raise RuntimeError(
            f"Failed to bootstrap template DB {rt.template_db} (rc={proc.returncode}, {elapsed:.1f}s):\n{tail}"
        )

    logger.info("Template DB %s ready in %.1fs", rt.template_db, elapsed)
    return rt


def clone_template_db(version: str, target_db: str) -> OdooRuntimeConfig:
    """Clone the pre-initialized template DB for fast, isolated test execution (~0.3s)."""
    rt = get_odoo_runtime(version)
    if not db_exists(rt.template_db):
        raise RuntimeError(
            f"Template DB {rt.template_db} does not exist. Run: python -m evals bootstrap --versions {rt.version}"
        )

    drop_db(target_db, rt.data_dir)
    terminate_connections(rt.template_db)
    res = _psql(f'CREATE DATABASE "{target_db}" TEMPLATE "{rt.template_db}";')
    if res.returncode != 0:
        raise RuntimeError(f"Failed to clone {rt.template_db} -> {target_db}: {res.stderr.strip()}")

    # Mirror template filestore if present so attachments/assets match
    src_fs = rt.data_dir / "filestore" / rt.template_db
    dst_fs = rt.data_dir / "filestore" / target_db
    if src_fs.is_dir():
        if dst_fs.exists():
            shutil.rmtree(dst_fs, ignore_errors=True)
        shutil.copytree(src_fs, dst_fs)

    return rt
