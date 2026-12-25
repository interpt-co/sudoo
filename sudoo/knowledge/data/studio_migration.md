# Studio Customization Migration Guide

## Overview

Odoo Studio creates customizations stored directly in the database. These are the #1 source of post-upgrade breakage because standard upgrade scripts don't fix them.

## What Studio Creates

| Record Type | Storage Table | Identifier |
|---|---|---|
| Custom fields | `ir_model_fields` | `x_studio_*` prefix or via `ir_model_data` with `module='studio_customization'` |
| Inherited views | `ir_ui_view` | Priority 99, linked via `ir_model_data` |
| Server actions | `ir_actions_server` | Via `ir_model_data` |
| Automated actions | `base_automation` | Via `ir_model_data` |
| Window actions | `ir_act_window` | Via `ir_model_data` |
| Record rules | `ir_rule`, `ir_access` from 20.0 | Via `ir_model_data` |
| Filters | `ir_filters` | Via `ir_model_data` |
| Custom models | `ir_model` | `x_studio.*` or `state='manual'` |
| Mail templates | `mail_template` | Via `ir_model_data` |
| Reports | `ir_actions_report` | Via `ir_model_data` |
| Dashboard views | `ir_ui_view` | Type `dashboard` |

## Common Breakage Patterns

### 1. Broken XPath Targets (Critical)
Studio creates inherited views that use xpath expressions to inject fields into standard views. When the standard view structure changes between versions, these xpaths fail silently or cause errors.

**Example**: Studio adds a field after `partner_id` in the sale order form:
```xml
<xpath expr="//field[@name='partner_id']" position="after">
    <field name="x_studio_custom_ref"/>
</xpath>
```
If v19 wraps `partner_id` inside a new `<div>`, the xpath still works but may inject into the wrong location. If `partner_id` is removed or renamed, the view breaks entirely.

### 2. Broken Related Fields (High)
Studio fields often use `related='partner_id.country_id.code'`. If any segment of this chain changes (field renamed, relation changed), the field breaks.

### 3. Broken Compute References (High)
Studio server actions use Python code that references fields and methods:
```python
record.write({"state": "done"})
record.action_confirm()
```
If `action_confirm()` is renamed or its signature changes, this breaks.

### 4. Broken Domain Expressions (Medium)
Domains in window actions, record rules, and filters reference field names:
```python
[("state", "=", "draft"), ("partner_id.country_id", "=", ref("base.us"))]
```
If `state` selection keys change or fields are renamed, the domain becomes invalid.

### 5. Broken Automation Triggers (High)
Automated actions trigger on field changes. If the trigger field is renamed:
```
trigger_field_names: "state,date_order"
```
If `date_order` is renamed to `date`, the automation stops triggering.

## Studio Migration Checklist

### Pre-Upgrade
1. **Inventory all Studio customizations** -- In a copy of the database, list the records that Studio made (`ir.model.data` with module `studio_customization`)
2. **Analyze against version changes** -- Compare the models and views they use with `odoo_diff`
3. **Deactivate non-essential Studio records** -- Reduce upgrade risk
4. **Document critical customizations** -- For manual verification post-upgrade

### During Upgrade
5. **Run standard upgrade** -- Submit dump to upgrade.odoo.com
6. **Write custom migration scripts** -- For Studio records that need fixing:
   - Field renames: Use `util.rename_field()` from upgrade-util
   - View fixes: Use `edit_view()` with declarative operations
   - Domain fixes: Use `adapt_domains()` from upgrade-util

### Post-Upgrade
7. **Check runtime errors** -- Read the log of the upgraded test database
8. **Verify all Studio views render** -- Check each view manually or via automated test
9. **Test all automations** -- Trigger each automated action and verify behavior
10. **Validate mail templates** -- Send test emails for each template

## SaaS to SH Conversion Notes

When migrating from Odoo SaaS to SH (self-hosted), Studio customizations undergo additional transformations:
- `x_` fields may need renaming to `x_studio_` convention
- Server actions stored as "code" type may need Python code extraction
- Views need to be separated into proper module files
- `ir_model_data` module references change from `studio_customization` to the custom module name

## Studio Records Handled by Standard Upgrade

Some Studio-created records ARE handled by the standard upgrade:
- **Field column renames**: If a standard field that a Studio `related` field points to gets renamed, the upgrade script renames the column. But the Studio field's `related` attribute string is NOT updated.
- **Model renames**: `ir_model` and `ir_model_fields` records are updated, but Studio views targeting the old model name are NOT.

## Key Distinction: `handled_by_upgrade`

A Studio impact is marked `handled_by_upgrade=True` ONLY when:
- The standard upgrade script completely resolves the issue
- No manual intervention is needed
- The Studio record will work correctly after upgrade without changes

Examples of `handled_by_upgrade=True`:
- A Studio custom field on a model that doesn't change -- nothing breaks
- A Studio field whose underlying column is correctly renamed by standard scripts AND the field definition is updated

Examples of `handled_by_upgrade=False`:
- A Studio view xpath targeting a restructured element -- scripts don't fix view xpaths
- A Studio field with `related='old_field_name.value'` -- scripts rename the column but not the related path string
- A domain expression using a renamed field -- scripts don't update domain strings in arbitrary records
