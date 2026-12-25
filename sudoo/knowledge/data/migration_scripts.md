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
**Critical rule**: If a function exists in `odoo.upgrade.util`, USE IT instead of raw SQL. They also change what refers to the field, model or record, which raw SQL misses:
- Inheriting models
- Domains in views, filters, actions and rules
- Related and computed fields made in Studio
- `ir_model_data` references

`sudoo://knowledge/upgrade_util_reference` lists them with their arguments.

### Only for Your Own Data
Odoo's upgrade renames and removes the fields of Odoo itself in the database. When a standard field has a new name, change
your code and your XML files. Write a script for the fields, models and records of your own modules and of Studio.

### SQL-First for Performance
- pre-migrate: Always SQL (no ORM available)
- post-migrate: Prefer SQL for bulk operations, ORM for record-level logic
- Large data transformations: Use `parallel_execute()` or `explode_execute()` from upgrade-util

### Reentrant Scripts
Scripts MUST be reentrant (safe to run multiple times):
```python
def migrate(cr, version):
    # Good: Check before acting
    if not util.column_exists(cr, "my_model", "old_field"):
        return
    util.rename_field(cr, "my.model", "old_field", "new_field")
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
# Also changes inheriting models, domains, filters and related fields.
# Not `<field name="old_field"/>` in a view: edit the XML file, or use util.edit_view for a Studio view.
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
Only for views that live in the database, such as Studio views. The views of your module are read again from its XML files.
Without `skip_if_not_noupdate=False`, `edit_view` skips most Studio views without a word.
```python
view = "studio_customization.my_view"
with util.skippable_cm(), util.edit_view(cr, view, skip_if_not_noupdate=False) as arch:
    for node in arch.xpath("//field[@name='old_field']"):
        node.set("name", "new_field")
    for node in arch.xpath("//field[@name='removed_field']"):
        node.getparent().remove(node)
```

### Adapt Domains
```python
# rename_field already does this. Use it alone when one field takes over from another:
util.adapt_domains(cr, "my.model", "old_field", "new_field")
```

### Recompute Stored Fields
```python
# In post-migrate (ORM available):
util.recompute_fields(cr, "my.model", ["computed_field_1", "computed_field_2"])
```

## Parallelization

For large tables, let several workers share the work. Both functions commit what was done so far.
```python
# One query, split by ranges of ids
util.explode_execute(cr, "UPDATE large_table SET col = 'new' WHERE col = 'old'", table="large_table")

# Several complete queries at the same time
util.parallel_execute(cr, [util.format_query(cr, "REINDEX TABLE {}", table) for table in tables])
```
