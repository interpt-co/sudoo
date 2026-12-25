# Odoo Upgrade Strategy — How to Think About Migration

## The Prime Directive

**The goal of every upgrade is: make the system run on the new version while preserving ALL functional requirements.**

This means:
- Every piece of custom code exists because a customer needed a specific **functionality**
- Your job is to ensure that functionality still works in the new version
- Custom code CAN be removed if the standard now provides the same functionality (or can with minor configuration)
- **Prefer standard over custom** — if Odoo added a feature that replaces a custom implementation, remove the custom code and use the standard. This reduces maintenance burden.
- When in doubt about whether custom code is still needed: check if the standard now covers it

## Decision Framework for Every Change

When you encounter custom code that doesn't work in the new version, follow this decision tree:

```
Custom code breaks in new version
  └── Does the STANDARD now provide this functionality?
        ├── YES → Remove the custom code. Use standard instead.
        │         (Less code to maintain = better for the customer)
        ├── PARTIALLY → Adapt the custom code to complement
        │               the standard, remove what's now redundant
        └── NO  → Does an equivalent API/pattern exist?
                    ├── YES → Adapt the code to the new API
                    │         (rename fields, update methods, fix xpaths)
                    └── NO  → Reimplement using new version patterns
```

**The key principle: preserve the FUNCTIONALITY, not the code.** Removing custom code that the standard now replaces is the RIGHT thing to do — it reduces complexity and future upgrade cost. But never remove custom functionality that the standard doesn't cover.

## What Goes in Migration Scripts vs Code Changes

### Pre-migrate Scripts (before module update)
**Purpose**: Prepare the database schema so the new code can load.
**When**: The ORM is NOT available. Only raw SQL and upgrade-util functions.

Use pre-migrate for:
- Field renames (`util.rename_field`) — the column must exist under the new name BEFORE the ORM tries to load
- Removing views whose inherit target no longer exists (`util.remove_view`) — if the view would cause a loading error
- Column type changes (`ALTER TABLE ... ALTER COLUMN ... TYPE`)
- Data value transformations that must happen before schema update

**Do NOT use pre-migrate for**:
- ORM operations (env, self, recordsets)
- Creating new records
- Complex business logic

### Post-migrate Scripts (after module update)
**Purpose**: Fix data and records after the new code is loaded.
**When**: ORM is available. You can use `env = api.Environment(cr, SUPERUSER_ID, {})`.

Use post-migrate for:
- Recomputing fields that changed computation logic (`util.recompute_fields`)
- Data migration between models
- Fixing Studio views (`util.edit_view`)
- Cleaning up obsolete records
- Setting default values for new required fields

### End-migrate Scripts (after ALL modules are updated)
**Purpose**: Cross-module cleanup. Runs after every module is at the target version.

Use end-migrate for:
- Updating records from XML (`util.update_record_from_xml`) to sync with manifest
- Cross-module consistency checks
- Final recomputation of fields that depend on multiple modules

### Code Changes (not scripts)
**Purpose**: Make the Python/XML source code compatible with the new version.

Code changes include:
- Updating `__manifest__.py` version and dependencies
- Renaming field references in Python code
- Updating method signatures (new parameters, changed decorators)
- Fixing view XML (xpath targets, element renames, attribute changes)
- Updating JS/OWL code for new frontend APIs
- Updating report templates

## View Migration Strategy

### Inherited Views (xpath-based)

When a custom view's `inherit_id` target no longer exists:

1. **Find the replacement view**: The standard view may have been renamed, moved to another module, or restructured. Use `odoo_diff` with the view, or find it in the target version with `odoo_search`.
2. **Update the xpath expressions** — If the target view's structure changed, the xpath may need updating even if the view still exists.
3. **Preserve the visual result** — The customer saw specific fields in specific places. Your job is to reproduce that layout in the new version, not just make the XML valid.

**NEVER just delete an inherited view because its parent changed.** That removes a customization the customer was using. Instead:
- If the parent was renamed: update `inherit_id`
- If the xpath target moved: update the xpath expression
- If the field was removed: find the replacement field and update the xpath
- If the entire section was restructured: rewrite the xpath to achieve the same visual result

### Studio Views

Studio views are customer-created. They represent direct business requirements:

1. **Understand what the view does** — Before fixing, understand what the customer intended
2. **Use edit_view for fixes** - Never raw SQL on ir_ui_view.arch_db. Use `util.edit_view`, which saves the change in every language
3. **Prefer surgical fixes** - Change only the xpath, field or attribute that is broken. Don't rewrite the entire view.
4. **Rewrite if heavily broken** - If too many of its xpaths are broken, write down what the view shows, and build it again on the standard view of the new version. `util.reset_cowed_views()` does not help here: it resets the copies that websites made of a view, not Studio views.

## Field Migration Strategy

### When a Standard Field is Renamed

The standard upgrade handles the column rename, but YOUR code still references the old name:

1. **Python code**: Update `self.field_name` references, domain expressions, compute functions
2. **XML views**: Update `<field name="old_name"/>` and xpath expressions
3. **Migration script**: Usually NOT needed for the rename itself (standard handles it), but needed if your code creates data referencing the old field name
4. **Related fields**: If you have `related='old_field.sub_field'`, update the path

### When a Standard Field is Removed

This is harder — the field existed for a reason:

1. **Understand WHY it was removed** — Was the functionality moved elsewhere? Was it replaced by a different pattern?
2. **Check for replacement**: Use `odoo_diff` with the model to see if a new field with similar purpose was added
3. **If replaced**: Update references to the new field
4. **If truly removed**: The functionality may now be handled differently (e.g., computed from other data). Understand the new pattern and adapt.

### When a Standard Field Changes Type or Attributes

1. **Type change** (e.g., Char → Selection): Your code may need to handle the new value format
2. **Required change**: If a field becomes required, ensure your code sets values
3. **Compute change**: If a field's compute function changed, your overrides may conflict
4. **Domain change**: The field's domain constraint may affect your filtering logic

## Method Migration Strategy

### When a Standard Method is Renamed

1. If your module CALLS the method: update the call
2. If your module OVERRIDES the method: rename your override, ensure `super()` calls the right parent
3. Check if the signature also changed (new parameters, removed parameters)

### When a Standard Method Changes Signature

1. Update your `super()` calls to pass the new parameters
2. If you override: update your method signature to match
3. Watch for `@api.model` ↔ `@api.depends` ↔ `@api.onchange` decorator changes

### When a Standard Method is Removed

1. **Find the replacement** — Methods are usually not just deleted; they're refactored
2. Use `odoo_method` on the new version to understand how the functionality is now organized
3. If the method was split into multiple methods: update your override to override the correct new method(s)
4. If merged into another method: move your logic there

## Module Dependency Strategy

### When a Module is Merged

Example: `sale_subscription` → `sale` in 17.0.

1. Update `__manifest__.py` depends: replace old module with new one
2. If your code imports from the old module: update imports
3. If your views inherit from views in the old module: update inherit_id
4. The model may now live in the merged module with a flag (e.g., `sale.order` with `is_subscription=True`)

### When a Module is Removed

1. Check if functionality was merged elsewhere (most common)
2. If truly removed: you need to provide the functionality yourself or remove the dependency
3. Compare the models of the two versions with `odoo_diff` to understand the context

## Common Anti-Patterns (What NOT to Do)

### 1. Deleting Custom Code Without Checking if Standard Replaces It
**Wrong**: "This method override breaks, I'll just remove it" — without verifying the functionality is preserved.
**Right**: First check — does the standard now provide this functionality? If yes, remove the custom code (good — less to maintain). If no, adapt the override to work with the new API.

### 2. Removing Studio Views Instead of Fixing Them
**Wrong**: `util.remove_view(cr, 'studio_customization.some_view')` to silence errors, losing the customer's customization.
**Right**: Fix the broken xpaths so the view works in the new version.

**Exception**: If a Studio view adds something the standard now includes natively (e.g., a field that Odoo added in the new version), removing it IS correct — it's redundant and the standard version is better maintained.

### 3. Raw SQL on View Arch
**Wrong**: `cr.execute("UPDATE ir_ui_view SET arch_db = ... WHERE id = ...")`
**Right**: `with util.skippable_cm(), util.edit_view(cr, 'module.view_id', skip_if_not_noupdate=False) as arch:` and change `arch`. It keeps the JSON format and the translations of the column.

### 4. Hardcoding Database IDs
**Wrong**: `cr.execute("DELETE FROM ir_ui_view WHERE id = 3128")`
**Right**: `util.remove_view(cr, 'module.view_xmlid')` or look up via `util.ref(cr, 'module.xmlid')`.

### 5. Skipping Version Guards
**Wrong**: Running a rename that assumes the old column exists (fails on fresh install).
**Right**: Check before acting: `if column_exists(cr, 'table', 'old_column'): rename_field(...)`.

### 6. Ignoring Noupdate Records
**Wrong**: Overwriting records marked `noupdate="1"` — these are user-editable records.
**Right**: Only touch noupdate records when you know the specific data change needed. Never blanket `update_record_from_xml` on noupdate records.

### 7. Over-Engineering Migration Scripts
**Wrong**: Writing complex Python logic in migration scripts to handle edge cases that don't exist.
**Right**: Keep scripts simple, idempotent, and focused on the actual data in the database.

## The Upgrade-Util Golden Rule

**If a function exists in `odoo.upgrade.util`, USE IT.**

These functions handle cascading updates that raw SQL misses:
- Inheriting model fields (delegation inheritance)
- Related fields (the `related=` attribute string)
- Domains in views, filters, actions, rules, automations
- Translations (multi-language strings)
- `ir_model_data` references (xmlids)
- Copy-on-write (COW) view variants

Raw SQL only touches the direct table. Util functions touch everything that references the changed entity.

## The Two-Phase Approach (Empty DB → Upgraded DB)

From the PSBE upgrade process: always make modules work in TWO environments, in order:

### Phase 1: Empty Database (Code Migration)
Make the module installable from scratch on a clean target version database:

1. Update `__manifest__.py` — version, dependencies (remove renamed/merged modules), license
2. Fix Python code — field renames, method signature changes, deprecated API usage
3. Fix XML views — xpath targets, element renames (`<tree>` → `<list>`), attribute changes
4. Fix reports/templates — Bootstrap class changes, field references, QWeb patterns
5. Fix JS/OWL code — framework changes, component renames
6. Test: install on empty DB with all standard dependencies pre-installed

**Why empty DB first**: This separates code compatibility (does the code work with the new Odoo?) from data migration (does the existing data survive?). Code issues are easier to debug without data complexity.

### Phase 2: Upgraded Database (Data Migration)
Make the module work on a database that was upgraded by Odoo's standard upgrade:

1. Request an upgraded dump from upgrade.odoo.com (or use SH upgrade feature)
2. Write migration scripts for data that the standard upgrade doesn't handle:
   - `pre-migrate`: field/model renames, schema changes (before ORM loads)
   - `post-migrate`: data migration, view fixes, recomputation (after ORM loads)
   - `end-migrate`: cross-module cleanup (after all modules updated)
3. Rename `__export__` xmlids to proper module-qualified xmlids
4. Activate custom views that were deactivated during upgrade
5. Fix Studio customizations (broken xpaths, field references)
6. Test: upgrade the database and verify all existing data is intact

## Migration Script Patterns (from 826 Real Scripts)

### The Clean Sample Pattern
Based on the team's standard template:

```python
import logging
from odoo.upgrade import util
from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})  # Only in post/end scripts

    _logger.info("---------- Rename xmlids ----------")
    util.rename_xmlid(cr, "__export__.old_xmlid", "my_module.proper_name")

    _logger.info("---------- Remove obsolete records ----------")
    util.remove_view(cr, "my_module.deprecated_view")
    util.remove_record(cr, "my_module.old_record")

    _logger.info("---------- Rename fields ----------")
    fields_to_rename = [
        ("model.name", "old_field", "new_field"),
    ]
    for model, old, new in fields_to_rename:
        util.rename_field(cr, model, old, new)

    _logger.info("---------- Recompute fields ----------")
    util.recompute_fields(cr, "model.name", ["field1", "field2"], logger=_logger)
```

### View Editing Pattern
`util.edit_view` gives you the view as an lxml element. Change it inside the `with` block:

```python
from odoo.upgrade import util


def migrate(cr, version):
    view = "studio_customization.my_view"
    with util.skippable_cm(), util.edit_view(cr, view, skip_if_not_noupdate=False) as arch:
        for node in arch.xpath("//field[@name='old_field']"):
            node.set("name", "new_field")
        for node in arch.xpath("//field[@name='removed_field']"):
            node.getparent().remove(node)
```

This is for views that live only in the database, such as Studio views. Without `skip_if_not_noupdate=False`, `edit_view`
skips every view that is not marked `noupdate`, and most Studio views are not. A view that your module writes comes back
from its XML file with every update, so change the file instead.

**CRITICAL**: Never raw SQL on `ir_ui_view.arch_db`. Since 16.0 it is a JSON column with one text per language, so a text
function such as `REPLACE` stops the upgrade. `util.edit_view` changes one view. It does not follow to child views or to
the copies that websites made of it.

### Upgrade-Util on Odoo.sh
Put this line in the `requirements.txt` of the repository, so that scripts can use `from odoo.upgrade import util`:

```
odoo_upgrade @ git+https://github.com/odoo/upgrade-util@master
```

The helpers and their arguments are in `sudoo://knowledge/upgrade_util_reference`.

## SaaS-to-SH Conversion (Extra Complexity)

When upgrading a SaaS database to SH, additional steps are needed:

1. **Convert `x_` fields to Python** — Studio fields prefixed with `x_studio_` need proper Python field definitions. Remove the `x_` prefix when moving to module code.
2. **Convert Server Actions to Python** — Extract Python code from `ir.actions.server` records into proper model methods. Add a comment with the original SA ID (e.g., `#SA756`).
3. **Convert XML models to Python** — Studio-created models (`x_model`) need proper `_name` definitions.
4. **Rename `__export__` xmlids** — Records created via UI have `__export__` module prefix. Rename to proper module-qualified xmlids.
5. **Set modules as NOT imported** — SaaS modules are flagged as imported; update the flag via SQL: `UPDATE ir_module_module SET imported = false WHERE name IN (...)` so CLOC counts them.

## Checklist Before Declaring "Done"

1. Module installs cleanly on target version: `odoo-bin -d test_db -u module_name --stop-after-init`
2. No disabled views (grep logs for "Disabling it for the migration")
3. All existing menu items and actions accessible
4. All existing reports generate correctly
5. All existing automations still trigger
6. All custom fields visible and populated
7. All custom views render with the same layout as before
8. All tests pass (if the module has tests)
9. Lines of Code (LOC) count is comparable to before (no major regression)
10. Standard tests are green (monkey-patch broken standard tests as last resort)
11. Dress rehearsal with up-to-date production data passes cleanly
