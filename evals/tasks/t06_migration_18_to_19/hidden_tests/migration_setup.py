"""Pre-migration hook: seed legacy column + NULLs in cloned DB and execute agent's pre-migrate.py."""

from __future__ import annotations

import subprocess
from pathlib import Path


def run(*, db_name: str, module_root: Path, version: str, upgrade_util_path: Path) -> tuple[bool, str]:
    # 1. Seed pre-upgrade column x_legacy_code on sale_order + insert a test partner & 2 sale orders (1 NULL, 1 valued)
    seed_sql = """
    ALTER TABLE sale_order ADD COLUMN IF NOT EXISTS x_legacy_code VARCHAR;
    DO $$
    DECLARE
        p_id INTEGER;
        c_id INTEGER;
        pl_id INTEGER;
    BEGIN
        SELECT id INTO c_id FROM res_company ORDER BY id LIMIT 1;
        SELECT id INTO p_id FROM res_partner ORDER BY id LIMIT 1;
        SELECT id INTO pl_id FROM product_pricelist LIMIT 1;
        INSERT INTO sale_order (name, state, partner_id, partner_invoice_id, partner_shipping_id, company_id, date_order, picking_policy, x_legacy_code)
        VALUES
            ('SO-MIG-1', 'draft', p_id, p_id, p_id, c_id, NOW(), 'direct', 'OLD-123'),
            ('SO-MIG-2', 'draft', p_id, p_id, p_id, c_id, NOW(), 'direct', NULL);
    END $$;
    """
    res = subprocess.run(
        ["psql", "-v", "ON_ERROR_STOP=1", "-d", db_name, "-c", seed_sql], capture_output=True, text=True
    )
    if res.returncode != 0:
        return False, f"Failed seeding legacy DB state: {res.stderr.strip()}"

    # 2. Locate and run agent's pre-migrate.py via psycopg2 using Odoo 19.0 venv or python
    mig_files = sorted(module_root.glob("migrations/*/pre-migrate.py"))
    if not mig_files:
        return False, "No migrations/*/pre-migrate.py found"
    pre_mig = mig_files[0]

    runner_code = f"""
import importlib.util, sys
import psycopg2
if {str(upgrade_util_path.is_dir())}:
    sys.path.insert(0, {str(upgrade_util_path)!r})
spec = importlib.util.spec_from_file_location("pre_mig", {str(pre_mig)!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
conn = psycopg2.connect(dbname={db_name!r})
conn.autocommit = False
try:
    with conn.cursor() as cr:
        # Call twice to verify idempotency!
        mod.migrate(cr, "18.0.1.0.0")
        mod.migrate(cr, "18.0.1.0.0")
    conn.commit()
finally:
    conn.close()
"""
    py_bin = Path.home() / ".pyenv" / "versions" / "odoo_19.0" / "bin" / "python"
    proc = subprocess.run([str(py_bin), "-c", runner_code], capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"pre-migrate.py failed: {(proc.stderr or proc.stdout)[-800:]}"

    return True, "pre-migrate executed cleanly (including idempotency check)"
