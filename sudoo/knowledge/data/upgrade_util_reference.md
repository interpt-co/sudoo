# The helpers of `odoo.upgrade.util`

`upgrade-util` is Odoo's own library for upgrade scripts: https://github.com/odoo/upgrade-util. This page has the helpers
that upgrade scripts of custom modules need most, with the arguments of the version of 22 December 2026. The library has
more, and only its `master` branch is supported. `odoo_artifacts(version, kind="upgrade_util", query="...")` finds the
others when the data of that version includes the library. Do not call a helper that you find in neither place.

Use a helper instead of SQL whenever there is one. `ALTER TABLE ... RENAME COLUMN` changes one column.
`util.rename_field` also changes the models that inherit the field, saved filters, exports, dashboards, domains (also
those in views), and the related and computed fields made in Studio. It lists the server actions whose code names the
field, because it does not change code. It leaves `<field name="old_name"/>` in a view as it is: use `edit_view` for that.

Odoo's upgrade already does all of this for the fields, models and views of Odoo itself. Write a script only for what
belongs to your own modules or was made in Studio.

## Install

- On your own server, clone the repository and start Odoo with `--upgrade-path=/path/to/upgrade-util/src`.
- On Odoo.sh, put this line in `requirements.txt`: `odoo_upgrade @ git+https://github.com/odoo/upgrade-util@master`
- Anywhere else: `python3 -m pip install git+https://github.com/odoo/upgrade-util@master`

```python
from odoo.upgrade import util


def migrate(cr, version):
    util.rename_field(cr, "my.model", "old_name", "new_name")
```

## Views

`edit_view` gives you the view as an lxml element. Change it inside the `with` block, and it is saved when the block ends,
in every language. It takes no list of operations.

```python
view = "studio_customization.my_view"
with util.skippable_cm(), util.edit_view(cr, view, skip_if_not_noupdate=False) as arch:
    for node in arch.xpath("//field[@name='old_name']"):
        node.set("name", "new_name")
    for node in arch.xpath("//field[@name='removed_name']"):
        node.getparent().remove(node)
```

- A view of your module comes back from its XML file with every update, so fix the file. This is why `edit_view` skips every
  view that is not marked `noupdate`, without a word.
- Studio does not mark a view when it makes it. Always pass `skip_if_not_noupdate=False` for a Studio view.
- `util.skippable_cm()` prevents an error when the view is skipped or does not exist.
- `lxml` keeps the text behind an element in `node.tail`, and `remove()` drops it too. In a QWeb template, keep that text.
- `edit_view` turns the view on when you name it by `xmlid`. Pass `active=None` to leave it as it is.

- `edit_view(cr, xmlid=None, view_id=None, skip_if_not_noupdate=True, active="auto")`
- `skippable_cm()`
- `remove_view(cr, xml_id=None, view_id=None, silent=False, key=None)` also removes the views that inherit from it.
- `add_view(cr, name, model, view_type, arch_db, inherit_xml_id=None, priority=16, key=None)`
- `reset_cowed_views(cr, xmlid, key=None)` puts the copies that websites made of a view back to the original. It has
  nothing to do with Studio views.

## Fields

- `rename_field(cr, model, old, new, update_references=True, domain_adapter=None, skip_inherit=())`
- `remove_field(cr, model, fieldname, cascade=False, drop_column=True, skip_inherit=(), keep_as_attachments=False, update_references=True)`
- `move_field_to_module(cr, model, fieldname, old_module, new_module, skip_inherit=())`
- `update_field_usage(cr, model, old, new, domain_adapter=None, skip_inherit=())` changes the references and not the column.
- `change_field_selection_values(cr, model, field, mapping, skip_inherit=())` takes `{"old_value": "new_value"}`.
- `convert_field_to_html(cr, model, field, skip_inherit=())`
- `convert_m2o_field_to_m2m(cr, model, field, new_name=None, m2m_table=None, col1=None, col2=None)`
- `invert_boolean_field(cr, model, old, new, skip_inherit=())`
- `make_field_non_stored(cr, model, field, selectable=False)`

## Domains

- `adapt_domains(cr, model, old, new, adapter=None, skip_inherit=(), force_adapt=False)` replaces one field by another in
  the domains of views, filters, actions and rules. `rename_field` already does this. With `adapter`, a function that takes
  `(leaf, in_or, negated)` and returns a domain, you can also change the operator and the value.

## Models

- `rename_model(cr, old, new, rename_table=True, ignored_m2ms="ALL_BEFORE_18_1")`
- `merge_model(cr, source, target, drop_table=True, fields_mapping=None, ignore_m2m=())`
- `remove_model(cr, model, drop_table=True, ignore_m2m=())`
- `move_model(cr, model, from_module, to_module, move_data=False, keep=())`

## Records and xml ids

- `ref(cr, xmlid)` gives the id of the record, or `None`.
- `rename_xmlid(cr, old, new, noupdate=None, on_collision="fail")`
- `remove_record(cr, name)` takes an xml id such as `"my_module.my_record"`.
- `remove_records(cr, model, ids)`
- `ensure_xmlid_match_record(cr, xmlid, model, values)`
- `force_noupdate(cr, xmlid, noupdate=True, warn=False)`
- `update_record_from_xml(cr, xmlid, reset_write_metadata=True, force_create=AUTOMATIC, from_module=None, reset_translations=(), ensure_references=False, fields=None)`
  reads the record again from the XML file of the module, also when it is marked `noupdate`. It needs the ORM, so call it
  in a post or end script.

## Modules

Odoo warns when `rename_module`, `merge_module`, `remove_module` or `new_module_dep` is called outside the upgrade scripts
of the module `base`.

- `module_installed(cr, module)`
- `rename_module(cr, old, new)`
- `merge_module(cr, old, into, update_dependers=True, xmlid_mapping=None)`
- `remove_module(cr, module)`
- `new_module_dep(cr, module, new_dep)`
- `force_install_module(cr, module, if_installed=None, reason="it has been explicitly asked for")`

## Tables and SQL

- `table_exists(cr, table)`
- `column_exists(cr, table, column)`
- `column_type(cr, table, column, sized=False)`
- `create_column(cr, table, column, definition, **kwargs)` does nothing when the column exists. The keywords are `default`,
  `fk_table` and `on_delete_action`.
- `alter_column_type(cr, table, column, type, using=None, where=None, logger=_logger)`
- `format_query(cr, query, *args, **kwargs)` puts table and column names into a query in a safe way.
- `explode_execute(cr, query, table, alias=None, bucket_size=DEFAULT_BUCKET_SIZE, logger=_logger, qualifier="queries", explode_on="id")`
  splits one query on a large table into parts and runs them at the same time.
- `parallel_execute(cr, queries, logger=_logger, qualifier="queries")` takes a list of complete queries.

Both commit what was done so far.

```python
util.explode_execute(cr, "UPDATE my_table SET state = 'done' WHERE state = 'closed'", table="my_table")
```

## With the ORM

These need the models, so they belong in post and end scripts.

- `env(cr)` gives an environment, as in `util.env(cr)["my.model"]`.
- `recompute_fields(cr, model, fields, ids=None, logger=_logger, chunk_size=256, strategy="auto", query=None)`

`util.iter_browse(model, ids)` goes through many records without filling the memory. It takes a model of an environment,
not a name:

```python
MyModel = util.env(cr)["my.model"]
cr.execute("SELECT id FROM my_model WHERE state = 'done'")
for record in util.iter_browse(MyModel, [row[0] for row in cr.fetchall()]):
    record.note = record.name
```

## Other

- `version_gte(version)` and `version_between(a, b)` compare with the Odoo version that runs, for example `"18.0"`.
- `chunks(iterable, size, fmt=None)`
- `log_progress(it, logger, qualifier="elements", size=None, estimate=True, log_hundred_percent=False)`

For log lines, use Python's `logging`.
