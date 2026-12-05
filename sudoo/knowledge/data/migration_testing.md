# Odoo Migration Testing Guide

## Testing Phases

### Phase 1: Empty Database Test
1. Install all custom modules on a fresh database with target version code
2. Verify: All models load, views render, no Python import errors
3. This catches: Syntax errors, missing dependencies, broken imports
4. Does NOT catch: Data migration issues, runtime errors with real data

### Phase 2: Upgraded Database Test
1. Take a production dump (or recent backup)
2. Submit to upgrade.odoo.com (or use local upgrade scripts)
3. Restore upgraded dump
4. Run `-u all` with target version code + migrated custom modules
5. Verify: Module update completes, key workflows work
6. This catches: Migration script errors, broken views with real data, domain issues

### Phase 3: Dress Rehearsal
1. Use production-like data (latest backup)
2. Run complete upgrade pipeline end-to-end
3. Time the upgrade (important for downtime planning)
4. Have end users validate key workflows
5. Document issues and fixes
6. Repeat until clean

## UpgradeCase Test Framework

Odoo provides `UpgradeCase` for writing upgrade-specific tests:

```python
from odoo.upgrade.testing import UpgradeCase


class TestSaleUpgrade(UpgradeCase):
    def prepare(self, cr):
        """Set up test data BEFORE upgrade (runs on source version)."""
        cr.execute("INSERT INTO sale_order ...")

    def check(self, cr):
        """Verify data AFTER upgrade (runs on target version)."""
        cr.execute("SELECT state FROM sale_order WHERE ...")
        assert cr.fetchone()[0] == "expected_value"
```

- `prepare()`: Runs on the SOURCE version database, sets up known test data
- `check()`: Runs on the TARGET version database, verifies migration correctness
- Tests are discovered and run automatically during upgrade testing

## SH Upgrade Mode

On Odoo.sh, upgrades can be tested via:
1. **Staging branch**: Push target version code to staging
2. **Upgrade button**: Click "Upgrade" in the SH dashboard
3. **Automatic**: SH handles the dump -> upgrade -> restore cycle
4. **Logs**: Check upgrade logs for errors and warnings

## Neutralization

Before testing, neutralize the database to prevent:
- Outgoing emails to real customers
- Cron jobs running against test data
- External API calls
- Payment processing

```sql
-- Standard neutralization
UPDATE ir_config_parameter SET value = 'true'
WHERE key = 'database.is_neutralized';

-- Disable mail servers
DELETE FROM ir_mail_server;
DELETE FROM fetchmail_server;

-- Disable crons
UPDATE ir_cron SET active = false;

-- Disable OAuth
UPDATE auth_oauth_provider SET enabled = false;
```

## CLOC Checks

After upgrade, verify Custom Lines of Code (CLOC):
- Odoo.sh pricing depends on CLOC count
- Ensure no unexpected code changes
- Check that Studio customizations haven't inflated CLOC

## Runbot Databases

For systematic testing:
- Use runbot to create test databases with known configurations
- Compare upgrade results across different data scenarios
- Automate regression testing

## Common Test Scenarios

1. **Sale order workflow**: Create -> Confirm -> Invoice -> Payment
2. **Purchase workflow**: RFQ -> Confirm -> Receive -> Bill
3. **Accounting**: Journal entries, reconciliation, reports
4. **Inventory**: Transfers, scrap, adjustments
5. **Manufacturing**: BoM, MO, work orders
6. **Website**: Page rendering, e-commerce checkout
7. **Studio views**: All custom views render correctly
8. **Automations**: All automated actions trigger correctly
9. **Reports**: PDF generation works for all report types
10. **API integrations**: External API calls still work
