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
Studio fields often use `related='partner_id.country_id.code'`. If Odoo removes a field of this chain without a new one, or a relation points to another model, the field breaks. A field that Odoo only renames is changed in the path by the upgrade.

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
A field or a `state` value that Odoo only renames is changed by the upgrade. If Odoo removes a field, the upgrade takes its condition out, so the domain selects other records.

### 5. Broken Automation Triggers (High)
Automated actions start when one of their fields changes (`trigger_field_ids`). A renamed field keeps working. If Odoo removes the only field without a new one, the automation runs on every change of the record.

## Studio Migration Checklist

### Pre-Upgrade
1. **Inventory all Studio customizations** -- In a copy of the database, list the records that Studio made (`ir.model.data` with module `studio_customization`)
2. **Analyze against version changes** -- Compare the models and views they use with `odoo_diff`
3. **Deactivate non-essential Studio records** -- Reduce upgrade risk
4. **Document critical customizations** -- For manual verification post-upgrade

### During Upgrade
5. **Run standard upgrade** -- Submit dump to upgrade.odoo.com
6. **Write custom migration scripts** -- For Studio records that need fixing:
   - Fields that Studio made: `util.rename_field()`, which also changes domains and related fields
   - Views: `with util.skippable_cm(), util.edit_view(cr, xmlid, skip_if_not_noupdate=False) as arch:` and change `arch`
   - Code of server actions: by hand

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

## What Odoo's Upgrade Does with Studio Records

When Odoo renames one of its own fields or models, its upgrade scripts also change the Studio records that point to it:
- The `related` path and the `depends` list of Studio fields
- Domains in filters, actions, record rules, automations and views
- Saved filters, exports and dashboards

They do not change:
- `<field name="old_field"/>` and xpaths in Studio views
- Python code of server actions and computed fields. The upgrade report lists the ones that name the old field
- Field names in mail templates

A field that Odoo removes without a new one is taken out of domains and saved filters. In all the other places it leaves work.
