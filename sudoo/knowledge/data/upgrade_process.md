# Odoo Upgrade Process

## Overview

The standard Odoo upgrade follows a well-defined pipeline. Understanding this flow is critical for planning custom module migrations.

## The Upgrade Pipeline

### Step 1: Submit Database Dump
- Client sends **only the PostgreSQL dump** (no filestore, no code) to upgrade.odoo.com
- The dump must come from a clean shutdown (no active connections)
- Format: `pg_dump` with `--format=custom` or `--format=directory`

### Step 2: Odoo Runs Standard Migration Scripts
- Odoo restores the dump in a clean environment
- Runs **all standard migration scripts** for every version hop between source and target
- Scripts run per-module in dependency order
- Three script types execute in sequence for each module per version:
  - **pre-migrate** (`pre-*.py`): Runs before module update. SQL-level changes (column renames, data transformations). No ORM available.
  - **post-migrate** (`post-*.py`): Runs after module update. ORM is available. Handle record-level changes, recomputation, data migration.
  - **end-migrate** (`end-*.py`): Runs after ALL modules are updated. Cross-module cleanup, final consistency checks.
- Script naming: `{version}-{sequence}-{description}.py` (e.g., `pre-17.0.1.3-rename-field.py`)
- Special version `0.0.0`: Scripts that run for EVERY version hop (cleanup, generic fixes)

### Step 3: Client Downloads Upgraded Dump
- Client receives the upgraded PostgreSQL dump
- Standard module data is now at the target version schema

### Step 4: Client Runs Custom Module Updates
- Client restores the upgraded dump
- Starts Odoo with target version code + code-migrated custom modules
- Runs `-u <custom_modules>` or `-u all`
- Custom module migration scripts execute during this step

## Version Progression Rules

- Upgrades follow major version hops: 14.0 -> 15.0 -> 16.0 -> 17.0 -> 18.0 -> 19.0
- Each hop runs its own set of migration scripts
- Multi-version jumps (e.g., 14.0 -> 18.0) run ALL intermediate scripts sequentially
- Cannot skip versions

## What Standard Scripts Handle

| Category | Examples | How |
|---|---|---|
| Field renames | `sale.order.date_order` -> `date` | Column rename + cascading updates to views, domains, filters |
| Field removals | Unused/deprecated fields | Column drop + cleanup of references |
| Module renames | `pad` -> `note_pad` | Update `ir_module_module`, xmlid prefixes |
| Module merges | `sale_stock_margin` into `sale_margin` | Data consolidation, xmlid migration |
| Module removals | Deprecated modules | Uninstall, cleanup data |
| XMLID renames | Changed record identifiers | Update `ir_model_data` |
| New stored fields | New computed stored fields | Add column + initial computation |
| Data transformations | Selection key changes, value migrations | SQL UPDATE with mapping |
| View structure updates | Standard view arch changes | Handled by standard module update |

## What Standard Scripts DON'T Handle

| Category | Why | Impact |
|---|---|---|
| Studio inherited views | xpath targets may have moved/changed | Broken views after upgrade |
| Studio custom fields | `related`/`compute` refs may reference renamed/removed fields | Fields with broken values |
| Studio server action code | Python code may call removed methods or reference renamed fields | Runtime errors |
| Studio automation triggers | Trigger field names may have been renamed | Automations silently fail |
| Domain expressions in Studio records | Fields referenced in domains may be renamed/removed | Broken filters/rules |
| Mail template field references | `{{object.field}}` patterns may reference renamed fields | Broken email templates |
| Custom module code | Third-party/custom module Python code | Must be manually migrated |
| Custom module views | xpath targets in custom inherited views | Must be manually fixed |
| Custom JS/OWL code | Frontend code referencing changed APIs | Must be manually updated |

## Script Entry Point

All migration scripts must define a `migrate(cr, version)` function:

```python
def migrate(cr, version):
    # cr is a database cursor (psycopg2)
    # version is the module's installed version string
    pass
```

## Using upgrade-util

On your own server, start Odoo with `--upgrade-path=/path/to/upgrade-util/src`. On Odoo.sh, add `odoo_upgrade @ git+https://github.com/odoo/upgrade-util@master` to `requirements.txt`. Then scripts can use `from odoo.upgrade import util`.
