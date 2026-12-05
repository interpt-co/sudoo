# odoo.upgrade.util Reference

Complete function catalog of `odoo.upgrade.util`. Source: github.com/odoo/upgrade-util

**CRITICAL**: Always prefer these functions over raw SQL. They handle cascading updates to inheriting models, indirect references, related fields, filters, domains, views, translations, etc.

## Import
```python
from odoo.upgrade import util
```

## Field Operations

### `rename_field(cr, model, old, new, update_references=True)`
Rename a field on a model. Handles column rename, inheriting models, views, domains, filters, translations.

### `remove_field(cr, model, field, cascade=False)`
Remove a field. Cleans up ir_model_fields, views, domains, filters.

### `convert_field_to_html(cr, model, field, sanitize=True)`
Convert a Text field to Html. Handles data migration and sanitization.

### `move_field_to_module(cr, model, field, old_module, new_module)`
Transfer field ownership between modules.

### `make_field_computed(cr, model, field, compute_func=None)`
Convert a stored field to a computed field.

### `make_field_stored(cr, model, field)`
Convert a computed field to a stored field.

## Model Operations

### `rename_model(cr, old, new)`
Rename a model. Updates ir_model, ir_model_fields, ir_model_data, views, domains, security rules, mail templates, and all other references.

### `merge_model(cr, source, target, field_mapping=None)`
Merge one model into another. Migrates data and updates references.

### `remove_model(cr, model)`
Remove a model and all its data, views, actions, and references.

### `rename_xmlid(cr, old, new)`
Rename an XMLID. Updates ir_model_data and all references.

## Module Operations

### `rename_module(cr, old, new)`
Rename a module. Updates ir_module_module, ir_model_data, and all references.

### `merge_module(cr, source, target)`
Merge one module into another. Moves all data and references.

### `force_install_module(cr, module)`
Force a module to be installed during upgrade.

### `remove_module(cr, module)`
Remove a module and all its data.

### `new_module_dep(cr, module, dependency)`
Add a new dependency to a module.

## Record Operations

### `ref(cr, xmlid)`
Look up a record ID by XMLID. Returns the database ID.

### `remove_record(cr, xmlid)`
Remove a specific record by XMLID.

### `remove_view(cr, xmlid=None, view_id=None, silent=True)`
Remove a view. Handles cascading to child views.

### `edit_view(cr, xmlid, operations)`
Edit a view arch with declarative operations.

### `rename_xmlid(cr, old_xmlid, new_xmlid)`
Rename an XMLID reference.

### `ensure_xmlid_match_record(cr, xmlid, model, values)`
Ensure an XMLID points to a record with specific values.

## Domain Operations

### `adapt_domains(cr, model, changes, skip_inherit=False)`
Adapt domain expressions across all records. `changes` is a list of `(old_field, new_field)` tuples. Searches and updates domains in:
- ir_act_window
- ir_rule
- ir_filters
- base_automation
- ir_server_object_lines
- mail_activity_type

### `replace_in_domains(cr, model, old_term, new_term)`
Replace a specific domain term globally.

## PG Operations

### `parallel_execute(cr, table, query, args=None, chunk_size=10000)`
Execute a query in parallel across chunks of a table. For large data migrations.

### `explode_execute(cr, queries)`
Execute multiple queries in parallel.

### `create_column(cr, table, column, type, default=None)`
Create a column if it doesn't exist.

### `column_exists(cr, table, column)`
Check if a column exists.

### `table_exists(cr, table)`
Check if a table exists.

### `alter_column_type(cr, table, column, new_type, using=None)`
Change column type with optional USING clause.

### `format_query(cr, query, *args, **kwargs)`
Format a query with proper quoting.

## ORM Operations

### `recompute_fields(cr, model, fields, batch_size=1000)`
Recompute stored computed fields. Handles batching for large tables.

### `iter_browse(cr, model, domain=None, batch_size=200)`
Browse records in batches to avoid memory issues.

### `env(cr)`
Get an ORM environment from a cursor.

## Utility Operations

### `log(cr, message, *args)`
Log a message during migration.

### `version_gte(version)`
Check if current version is greater than or equal to a specific version.

### `chunks(iterable, size)`
Split an iterable into chunks.

## View Editing Operations

These operations are passed as a list to `util.edit_view(cr, xmlid, operations)`.

### `util.AddElements(xpath, position, elements)`
Add XML elements at a specific position relative to the xpath match.
```python
util.edit_view(
    cr,
    "my_module.view_xmlid",
    [
        util.AddElements(
            xpath="//field[@name='partner_id']",
            position="after",
            elements='<field name="x_custom_field"/>',
        ),
    ],
)
```

### `util.RemoveElements(xpath)`
Remove elements matching an xpath from the view.
```python
util.edit_view(
    cr,
    "my_module.view_xmlid",
    [
        util.RemoveElements('//field[@name="old_field_1"]'),
        util.RemoveElements('//field[@name="old_field_2"]'),
    ],
)
```

### `util.RenameElements(mapping)`
Rename element attributes (typically field names) using a `{old: new}` mapping.
```python
util.edit_view(
    cr,
    "my_module.view_xmlid",
    [
        util.RenameElements({"old_field": "new_field"}),
    ],
)
```

### `util.UpdateAttributes(xpath, attrs)`
Update attributes on elements matching an xpath.
```python
util.edit_view(
    cr,
    "my_module.view_xmlid",
    [
        util.UpdateAttributes(
            xpath="//field[@name='state']",
            attrs={"invisible": "1"},
        ),
    ],
)
```

### `util.MoveElements(xpath, target_xpath, position='after')`
Move elements from one location to another within the view.
```python
util.edit_view(
    cr,
    "my_module.view_xmlid",
    [
        util.MoveElements(
            xpath="//field[@name='amount']",
            target_xpath="//field[@name='total']",
            position="after",
        ),
    ],
)
```

### `util.ReplaceValue(xpath, old_value, new_value)`
Replace attribute values on elements matching an xpath.
```python
util.edit_view(
    cr,
    "my_module.view_xmlid",
    [
        util.ReplaceValue(
            xpath="//button[@name='action_confirm']",
            old_value="action_confirm",
            new_value="action_validate",
        ),
    ],
)
```
