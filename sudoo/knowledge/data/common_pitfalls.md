# Common Upgrade Pitfalls

## Data Quality Issues

### NOT NULL Violations
**Problem**: New `NOT NULL` constraints on columns that have NULL values in the database.
**Symptom**: `IntegrityError: null value in column "x" violates not-null constraint`
**Fix**: Pre-migrate script to fill NULL values before schema update:
```python
def migrate(cr, version):
    cr.execute("UPDATE my_table SET my_column = 'default' WHERE my_column IS NULL")
```

### Orphaned Records
**Problem**: Records referencing deleted parent records (broken foreign keys).
**Fix**: Clean up orphaned records before upgrade:
```python
cr.execute("""
    DELETE FROM child_table
    WHERE parent_id NOT IN (SELECT id FROM parent_table)
""")
```

## View Issues

### Bootstrap v3 to v4/v5 Class Changes
**Problem**: Studio views and custom templates using old Bootstrap classes.
**Common renames**:
- `panel` -> `card`
- `panel-heading` -> `card-header`
- `panel-body` -> `card-body`
- `btn-default` -> `btn-secondary`
- `pull-left` / `pull-right` -> `float-start` / `float-end`
- `hidden-xs` -> `d-none d-sm-block`
- `col-xs-*` -> `col-*`

**Fix**: Change the classes in the XML files of your module. For Studio views, change the `class` attributes with `util.edit_view`. Never with SQL on `arch_db`, which is a JSON column since 16.0.

### `%refd` in Comments
**Problem**: The `%refd` pattern in XML comments can cause upgrade script failures when views are being processed.
**Fix**: Remove `%refd` from XML comments before upgrade.

## Performance Issues

### Big Table ALTER TYPE
**Problem**: Changing column type on large tables (millions of rows) causes long locks.
**Symptom**: Upgrade hangs for hours on ALTER TABLE.
**Fix**:
1. Create new column with desired type
2. Copy data in batches using `util.explode_execute()`
3. Drop old column, rename new column

### Large Data Migrations
**Problem**: ORM-based data migration on large tables is extremely slow.
**Fix**: Always use SQL for bulk operations. Use `util.explode_execute()` for tables > 100K rows.

## Module Issues

### Demo Data Conflicts
**Problem**: Demo data in custom modules may conflict with standard demo data after upgrade.
**Symptom**: Module update fails with xmlid conflicts or constraint violations.
**Fix**:
- Use `noupdate="1"` for demo records that shouldn't be overwritten
- Check for xmlid collisions with standard modules

### IDs vs XMLIDs
**Problem**: Hardcoded database IDs in migration scripts or code.
**Symptom**: Works on test database, fails on production (different IDs).
**Fix**: Always use `ref()` or `env.ref()` to look up records by XMLID, never by ID.

### Missing Module Dependencies
**Problem**: Custom module depends on a module that was removed or renamed in target version.
**Fix**: Update `__manifest__.py` dependencies. Handle conditional dependencies:
```python
'depends': ['base', 'sale'],
# NOT: 'depends': ['base', 'sale', 'removed_module'],
```

## Process Issues

### Green Branch Saves Time
**Tip**: Maintain a "green branch" -- a branch of your custom modules that is always upgrade-ready for the next version. This means:
- Run migration tests regularly (not just before upgrade deadline)
- Fix migration issues as soon as the target version beta is available
- Keep migration scripts up to date

### Upgrade-Specific Scripts
**Tip**: Some scripts should ONLY run during the upgrade process, not during normal module updates. Use version guards:
```python
def migrate(cr, version):
    if not version:
        return  # Fresh install, not upgrade
    # Upgrade-specific logic here
```

### Filestore Handling
**Problem**: Filestore is NOT included in the upgrade dump.
**Impact**: Attachments, images, and binary fields stored in filestore must be handled separately.
**Process**: Copy filestore from old installation to new installation after restoring upgraded dump.

## Studio-Specific Pitfalls

### Inactive Studio Records
**Problem**: Deactivated Studio records (`active=False`) are often forgotten during migration analysis.
**Impact**: They may be reactivated accidentally, or they may cause issues if the underlying model changes.
**Fix**: Include inactive records in migration analysis. Either fix them or delete them.

### Studio View Priority
**Problem**: Studio views have priority 99 by default. After upgrade, if standard view priorities change, Studio views may be applied in a different order.
**Fix**: Reset Studio view priorities via SQL after upgrade: `UPDATE ir_ui_view SET priority = 16 WHERE id IN (SELECT res_id FROM ir_model_data WHERE module = 'studio_customization' AND model = 'ir.ui.view')`.

### Circular Related Fields
**Problem**: Studio fields with related paths that create circular dependencies.
**Symptom**: Maximum recursion depth exceeded during field computation.
**Fix**: Identify and break circular related chains before upgrade.
