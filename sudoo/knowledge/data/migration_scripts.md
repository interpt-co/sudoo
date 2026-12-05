# Writing Odoo Migration Scripts

## Script Structure

### File Location
```
my_module/
  migrations/
    18.0.1.0.0/
      pre-migrate.py
      post-migrate.py
      end-migrate.py
```

### Entry Point
```python
def migrate(cr, version):
    """
    cr: psycopg2 cursor (raw SQL, no ORM in pre-migrate)
    version: installed version string of the module
    """
    pass
```

## Script Types

### pre-migrate (Before Module Update)
- Runs BEFORE the module's models are loaded/updated
- Only raw SQL available (no ORM, no `self.env`)
- Use for: column renames, column type changes, data transformations that must happen before schema update
- **Critical**: If you need to rename a column that the new code expects under a different name, do it here

### post-migrate (After Module Update)
- Runs AFTER the module's models are updated
- ORM is available via `from odoo import api, SUPERUSER_ID; env = api.Environment(cr, SUPERUSER_ID, {})`
- Use for: record creation, recomputation, data migration using ORM, view updates
- Most migration logic goes here

### end-migrate (After ALL Modules Updated)
- Runs after ALL modules in the `-u` list are updated
- Use for: cross-module consistency, final cleanup, aggregated recomputation
- Rare -- only use when you need all modules at target version

## Conventions

### Always Prefer Util Functions
**Critical rule**: If a function exists in `odoo.upgrade.util`, USE IT instead of raw SQL. These functions handle cascading updates that raw SQL misses:
- Inheriting model fields
- Related fields
- Domains in views, filters, actions, rules
- Translations
- `ir_model_data` references

### SQL-First for Performance
- pre-migrate: Always SQL (no ORM available)
- post-migrate: Prefer SQL for bulk operations, ORM for record-level logic
- Large data transformations: Use `parallel_execute()` or `explode_execute()` from upgrade-util

### Reentrant Scripts
Scripts MUST be reentrant (safe to run multiple times):
```python
def migrate(cr, version):
    # Good: Check before acting
    if not column_exists(cr, "my_table", "old_column"):
        return
    rename_field(cr, "my.model", "old_field", "new_field")
```

### Import Pattern
```python
# Standard upgrade environment
from odoo.upgrade import util

# Check availability
try:
    from odoo.upgrade import util
except ImportError:
    # Running outside upgrade context -- provide fallbacks or skip
    pass
```

## Common Operations

### Rename a Field
```python
# DON'T do this:
cr.execute("ALTER TABLE my_table RENAME COLUMN old_name TO new_name")

# DO this:
util.rename_field(cr, "my.model", "old_field", "new_field")
# Handles: column rename, inheriting models, views, domains, filters, translations
```

### Remove a Field
```python
util.remove_field(cr, "my.model", "field_name")
```

### Rename a Model
```python
util.rename_model(cr, "old.model", "new.model")
```

### Edit a View
```python
from odoo.upgrade import util

util.edit_view(
    cr,
    "my_module.view_xmlid",
    [
        util.RemoveElements('//field[@name="old_field"]'),
        util.RenameElements({"old_field": "new_field"}),
        util.AddElements(
            xpath="//field[@name='name']",
            position="after",
            elements='<field name="new_field"/>',
        ),
    ],
)
```

### Adapt Domains
```python
# Fix all domains referencing renamed fields
util.adapt_domains(
    cr,
    "my.model",
    [
        ("old_field", "new_field"),
    ],
)
```

### Recompute Stored Fields
```python
# In post-migrate (ORM available):
util.recompute_fields(cr, "my.model", ["computed_field_1", "computed_field_2"])
```

## Parallelization

For large tables, use parallel execution:
```python
# Execute in parallel across table chunks
util.parallel_execute(cr, "large_table", "UPDATE large_table SET col = %s WHERE id BETWEEN %s AND %s", [value])

# Or explode a single query into parallel chunks
util.explode_execute(cr, queries)
```
