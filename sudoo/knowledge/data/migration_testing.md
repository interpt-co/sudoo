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


class TestOrderUpgrade(UpgradeCase):
    def prepare(self):
        """Runs before your modules are updated."""
        order = self.env["my.order"].create({"name": "Upgrade test"})
        return order.id

    def check(self, order_id):
        """Runs after it, with what prepare() returned."""
        self.assertEqual(self.env["my.order"].browse(order_id).state, "draft")
```

- What `prepare()` returns is kept for `check()` and has to fit in JSON, so return ids and not records
- The test file is `my_module/migrations/tests/test_<name>.py`, with an `__init__.py` beside it
- `prepare()` leaves test records behind, so never run it on a database that goes to the real upgrade. `IntegrityCase` with
  one method `invariant()` only compares a value before and after

On a copy that Odoo already upgraded to the new version, with the Odoo of the new version:

```bash
odoo-bin -d <copy> --upgrade-path=/path/to/upgrade-util/src --test-tags=upgrade.test_prepare --stop-after-init
odoo-bin -d <copy> --upgrade-path=/path/to/upgrade-util/src -u my_module --stop-after-init
odoo-bin -d <copy> --upgrade-path=/path/to/upgrade-util/src --test-tags=upgrade.test_check --stop-after-init
```

## SH Upgrade Mode

On Odoo.sh, upgrades can be tested via:
1. **Staging branch**: Push target version code to staging
2. **Upgrade button**: Click "Upgrade" in the SH dashboard
3. **Automatic**: SH handles the dump -> upgrade -> restore cycle
4. **Logs**: Check upgrade logs for errors and warnings

## Neutralization

A copy of a real database still sends emails to real customers, charges cards and calls other services. Neutralize the
copy before anybody starts Odoo with it:

```bash
odoo-bin neutralize -c /path/to/odoo.conf -d <copy>
```

It has to find the same modules as the server, so use the same `addons_path`. A module that it cannot find is skipped
without a word.

Every Odoo version from 16.0 has this command. Each installed Odoo module switches off its own part: mail servers,
scheduled actions, payment providers, delivery services, invoicing portals and, from 18.0, webhooks. In 17.0, switch off
the automation rules that send a webhook by hand. Odoo then shows a banner that the database is neutralized.

- Do not write this SQL yourself. If you only delete or switch off the mail servers, Odoo uses the one from `odoo.conf` or
  the command line, and the emails go out. `neutralize` adds a mail server that does not exist to prevent that.
- Your own modules need a file `data/neutralize.sql` for every service that they call. Without it, that connection stays live.
- Work on the copy, never on the live database: switching these things on again is manual work.
- Check it before the first test: Settings > Technical > Outgoing Mail Servers shows one active server, with the host `invalid`.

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
