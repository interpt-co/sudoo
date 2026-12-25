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

- Upgrades follow major version hops: 14.0 -> 15.0 -> 16.0 -> 17.0 -> 18.0 -> 19.0 -> 20.0
- Each hop runs its own set of migration scripts
- Multi-version jumps (e.g., 14.0 -> 18.0) run ALL intermediate scripts sequentially
- Cannot skip versions

## What Standard Scripts Handle

| Category | Examples | How |
|---|---|---|
| Field renames | `sale.order.line.tax_id` -> `tax_ids` (19.0) | Column rename + updates to domains, filters, exports and the `related` paths of Studio fields. Not to `<field name="tax_id"/>` in a view |
| Field removals | Unused/deprecated fields | Column drop + cleanup of references |
| Module renames | `note` -> `project_todo` (17.0) | Update `ir_module_module`, xmlid prefixes |
| Module merges | `hr_contract` into `hr` (19.0) | Data consolidation, xmlid migration |
| Module removals | Deprecated modules | Uninstall, cleanup data |
| XMLID renames | Changed record identifiers | Update `ir_model_data` |
| New stored fields | New computed stored fields | Add column + initial computation |
| Data transformations | Selection key changes, value migrations | SQL UPDATE with mapping |
| View structure updates | Standard view arch changes | Handled by standard module update |

## What Standard Scripts DON'T Handle

| Category | Why | Impact |
|---|---|---|
| Studio inherited views | xpath targets may have moved/changed | Broken views after upgrade |
| Studio custom fields | The `related` path goes through a field that Odoo removed without a new one, or the `compute` code uses an old name | The field is gone or its value cannot be computed |
| Studio server action code | Python code may call removed methods or reference renamed fields | Runtime errors |
| Studio automation triggers | The field that starts the automation was removed without a new one | The automation runs on every change of the record |
| Domain expressions in Studio records | A field in the domain was removed without a new one, so the upgrade takes that condition out | A filter or a rule selects other records than before |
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
