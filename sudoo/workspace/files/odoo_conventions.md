# Odoo Development Conventions — Complete Reference

This document defines ALL conventions for Odoo module development. Follow every rule unless explicitly stated otherwise. When a rule says "always" or "never", there are no exceptions.

---

## 1. Module Directory Structure

Every Odoo module is a Python package (a directory with `__init__.py`) that lives inside an addons path.

### 1.1 Module Naming

- The directory name IS the module's technical name.
- Use only lowercase ASCII letters and underscores. Example: `sale_stock`, `account_invoice_report`.
- NEVER use hyphens, spaces, uppercase letters, or dots in the directory name.
- The directory name must match the `_name` value you would reference in `depends`.

### 1.2 Required Files

Every module MUST have these two files at the root:

1. `__init__.py` — imports all Python sub-packages (models, controllers, wizards, etc.).
2. `__manifest__.py` — module metadata dictionary.

### 1.3 Standard Directory Layout

Below is the canonical directory tree. Create only the directories you need, but always use these exact names:

```
my_module/
├── __init__.py                  # imports: models, controllers, wizards, report
├── __manifest__.py              # module metadata
├── models/                      # persistent and abstract models
│   ├── __init__.py              # imports every .py file in this directory
│   ├── sale_order.py            # one model per file, file named after the model
│   └── sale_order_line.py
├── views/                       # XML view definitions (form, tree, search, kanban, etc.)
│   ├── sale_order_views.xml
│   └── sale_order_line_views.xml
├── security/                    # access control
│   ├── ir.model.access.csv      # model-level CRUD permissions
│   └── security.xml             # record rules and security groups
├── data/                        # initial/reference data loaded on install
│   └── data.xml
├── demo/                        # demo data loaded only when "Load Demo Data" is enabled
│   └── demo.xml
├── controllers/                 # HTTP route handlers
│   ├── __init__.py
│   └── main.py
├── wizards/                     # transient models (also acceptable: wizard/)
│   ├── __init__.py
│   ├── sale_make_invoice.py
│   └── sale_make_invoice_views.xml
├── report/                      # QWeb PDF/HTML report templates
│   ├── sale_report_templates.xml
│   └── sale_report.xml
├── static/                      # web assets — NOT a Python package, no __init__.py
│   ├── description/
│   │   └── icon.png             # module icon, 256×256 pixels PNG
│   ├── src/                     # source JS, SCSS, XML (OWL templates)
│   │   ├── js/
│   │   ├── scss/
│   │   └── xml/
│   └── lib/                     # third-party frontend libraries
├── i18n/                        # translation files
│   ├── my_module.pot            # template for translators
│   ├── pt_PT.po                 # Portuguese (Portugal) translation
│   └── fr.po                    # French translation
├── tests/                       # unit and integration tests
│   ├── __init__.py              # imports every test_*.py file
│   └── test_sale_order.py
└── migrations/                  # migration scripts for version upgrades
    └── 17.0.1.1.0/
        ├── pre-migrate.py
        └── post-migrate.py
```

### 1.4 File-to-Model Mapping Rule

Each Python file in `models/` MUST contain exactly one model class. The filename MUST match the model's `_name` with dots replaced by underscores.

| Model `_name`      | Filename               |
|---------------------|------------------------|
| `sale.order`        | `sale_order.py`        |
| `sale.order.line`   | `sale_order_line.py`   |
| `account.move`      | `account_move.py`      |

Exception: if you are ONLY inheriting an existing model (no new `_name`), you may name the file after the inherited model or after the feature you are adding. Example: `sale_order.py` that contains `class SaleOrder(models.Model): _inherit = 'sale.order'`.

### 1.5 `__init__.py` Files

Every `__init__.py` inside `models/`, `controllers/`, `wizards/`, and `tests/` MUST import all Python files in that directory.

```python
# models/__init__.py
from . import sale_order
from . import sale_order_line
```

The root `__init__.py` MUST import all sub-packages that contain Python files:

```python
# __init__.py (module root)
from . import models
from . import controllers
from . import wizards
```

---

## 2. `__manifest__.py`

The manifest is a Python dictionary literal (no imports, no function calls). Below is the canonical key order. Always use this order for consistency.

```python
{
    "name": "Sale Stock Integration",
    "version": "17.0.1.0.0",
    "category": "Sales/Sales",
    "summary": "One-line description shown in the app store",
    "description": """
        Longer multi-line description.
        Explain what the module does.
    """,
    "author": "Your Name or Company",
    "website": "https://example.com",
    "license": "LGPL-3",
    "depends": ["sale", "stock"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/sale_order_views.xml",
        "data/data.xml",
    ],
    "demo": [
        "demo/demo.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "my_module/static/src/js/**/*",
            "my_module/static/src/scss/**/*",
            "my_module/static/src/xml/**/*",
        ],
    },
    "installable": True,
    "auto_install": False,
    "application": False,
}
```

### 2.1 Key-by-Key Rules

**`name`** — Human-readable module name. Title case. This appears in the Apps menu.

**`version`** — Format: `<odoo_major_version>.X.Y.Z` where X.Y.Z is semantic versioning.
- Example: `"17.0.1.0.0"` means Odoo 17, first major release, no minor or patch changes.
- Increment X for breaking changes, Y for new features, Z for bugfixes.
- ALWAYS include the Odoo version prefix. Never use bare `"1.0.0"`.

**`category`** — Must be a valid Odoo category string. Examples: `"Sales"`, `"Sales/Sales"`, `"Accounting"`, `"Inventory"`, `"Human Resources"`, `"Website"`, `"Technical"`.

**`summary`** — One-line description. Maximum ~80 characters. Shown in the app store listing.

**`description`** — Multi-line. Can be RST or plain text. Shown on the module detail page.

**`author`** — String. For OCA modules, use `"Odoo Community Association (OCA)"`. Multiple authors separated by commas.

**`license`** — Use `"LGPL-3"` for Odoo SA-style modules. Use `"AGPL-3"` for OCA modules. These are the only two accepted values in practice.

**`depends`** — List of strings. Each string is the technical name of a module this module directly depends on.
- List ONLY direct dependencies. Never rely on transitive dependencies. If your code imports from `stock`, you MUST list `"stock"` in depends even if `sale_stock` already depends on it.
- Do NOT include `"base"` unless you explicitly extend models defined in the `base` module. `base` is always available implicitly.

**`data`** — List of file paths relative to the module root. These files are loaded in the EXACT order listed, on install and on upgrade.
- ALWAYS list security files BEFORE view files. Reason: views may reference security groups that must exist first.
- Canonical order: security XML → security CSV → data XML → view XML → report XML.

**`demo`** — Same as `data` but only loaded when demo data is enabled. Loaded after `data`.

**`assets`** — Dictionary mapping asset bundle names to lists of file paths. Used for JS, SCSS, and OWL template XML. Available from Odoo 15+.

**`installable`** — Boolean. Set to `True` for active modules. Set to `False` to hide the module from the Apps menu (used during development or for deprecated modules).

**`auto_install`** — Boolean. If `True`, the module installs automatically when ALL of its dependencies are installed. Use ONLY for glue modules that bridge two functional areas (example: `sale_stock` auto-installs when both `sale` and `stock` are installed).

**`application`** — Boolean. Set to `True` ONLY for top-level app modules that appear with their own icon in the main menu (example: Sales, Inventory, Accounting). Set to `False` for sub-modules and extensions.

### 2.2 OCA-Specific Manifest Keys

When contributing to OCA repositories, add these keys:

```python
{
    "maintainers": ["github_username"],
    "development_status": "Beta",  # or "Alpha", "Production/Stable", "Mature"
}
```

---

## 3. Python Coding Conventions

### 3.1 Import Order

Imports MUST appear in this exact order, with a blank line separating each group:

```python
# Group 1: Python standard library
import logging
from datetime import datetime, timedelta

# Group 2: Third-party libraries (rare in Odoo modules)
import requests

# Group 3: Odoo core
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

# Group 4: Odoo addons (other modules)
from odoo.addons.sale.models.sale_order import SaleOrder
```

Always define the logger immediately after imports:

```python
_logger = logging.getLogger(__name__)
```

### 3.2 License Header

Every Python file MUST start with a license header. Place it before all imports.

For LGPL-3 (Odoo SA style):
```python
# Copyright 2024 Your Company
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
```

For AGPL-3 (OCA style):
```python
# Copyright 2024 Your Company
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
```

### 3.3 Class Definition and Attribute Order

This order is MANDATORY. Violating it will cause OCA PR rejections and confusion for other developers.

```python
class SaleOrder(models.Model):
    """Docstring explaining the model's purpose."""

    # ══════════════════════════════════════════════════════════════════
    # SECTION 1: Private/ORM attributes (always first)
    # ══════════════════════════════════════════════════════════════════
    _name = "sale.order"               # technical model name, dot-separated
    _inherit = ["mail.thread", "mail.activity.mixin"]  # list or string
    _description = "Sales Order"       # human-readable, used in logs and UI
    _order = "date_order desc, id desc"  # default sort order
    _rec_name = "name"                 # field used as display name
    _check_company_auto = True         # auto-check company consistency (multi-company)

    _sql_constraints = [
        (
            "name_uniq",                          # constraint name
            "unique(name, company_id)",            # SQL expression
            "Order reference must be unique per company!",  # error message
        ),
    ]

    # ══════════════════════════════════════════════════════════════════
    # SECTION 2: Default methods
    # ══════════════════════════════════════════════════════════════════
    @api.model
    def _default_warehouse_id(self):
        return self.env["stock.warehouse"].search(
            [("company_id", "=", self.env.company.id)], limit=1
        )

    # ══════════════════════════════════════════════════════════════════
    # SECTION 3: Field declarations
    # ══════════════════════════════════════════════════════════════════
    # Order fields by type in this sequence:
    #   Char → Text → Html → Boolean → Integer → Float → Monetary →
    #   Date → Datetime → Selection → Binary →
    #   Many2one → One2many → Many2many →
    #   Computed fields (at end, or inline right after their group)

    name = fields.Char(
        string="Order Reference",
        required=True,
        copy=False,
        readonly=True,
        default="/",
    )
    note = fields.Text(string="Internal Notes")
    is_locked = fields.Boolean(string="Locked", default=False)
    line_count = fields.Integer(string="Line Count", compute="_compute_line_count")
    amount_total = fields.Monetary(
        string="Total",
        compute="_compute_amount_total",
        store=True,
        currency_field="currency_id",
    )
    date_order = fields.Datetime(string="Order Date", required=True)
    state = fields.Selection(
        selection=[
            ("draft", "Quotation"),
            ("sent", "Quotation Sent"),
            ("sale", "Sales Order"),
            ("done", "Locked"),
            ("cancel", "Cancelled"),
        ],
        string="Status",
        default="draft",
        required=True,
        tracking=True,
        copy=False,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Customer",
        required=True,
        change_default=True,
        tracking=True,
    )
    currency_id = fields.Many2one(
        comodel_name="res.currency",
        string="Currency",
        required=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
    )
    line_ids = fields.One2many(
        comodel_name="sale.order.line",
        inverse_name="order_id",
        string="Order Lines",
        copy=True,
    )
    tag_ids = fields.Many2many(
        comodel_name="crm.tag",
        relation="sale_order_tag_rel",       # explicit join table name
        column1="order_id",
        column2="tag_id",
        string="Tags",
    )

    # ══════════════════════════════════════════════════════════════════
    # SECTION 4: Compute, inverse, and search methods
    # ══════════════════════════════════════════════════════════════════
    @api.depends("line_ids")
    def _compute_line_count(self):
        for order in self:
            order.line_count = len(order.line_ids)

    @api.depends("line_ids.price_subtotal")
    def _compute_amount_total(self):
        for order in self:
            order.amount_total = sum(order.line_ids.mapped("price_subtotal"))

    # ══════════════════════════════════════════════════════════════════
    # SECTION 5: Onchange methods (use sparingly; prefer computed fields)
    # ══════════════════════════════════════════════════════════════════
    @api.onchange("partner_id")
    def _onchange_partner_id(self):
        if self.partner_id:
            self.currency_id = self.partner_id.property_product_pricelist.currency_id

    # ══════════════════════════════════════════════════════════════════
    # SECTION 6: Constraint methods
    # ══════════════════════════════════════════════════════════════════
    @api.constrains("date_order")
    def _check_date_order(self):
        for order in self:
            if order.date_order and order.date_order > fields.Datetime.now():
                raise ValidationError(_("Order date cannot be in the future."))

    # ══════════════════════════════════════════════════════════════════
    # SECTION 7: CRUD method overrides (create, write, unlink, copy)
    # ══════════════════════════════════════════════════════════════════
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].next_by_code("sale.order") or "/"
        return super().create(vals_list)

    def write(self, vals):
        result = super().write(vals)
        # post-write logic here
        return result

    def unlink(self):
        for order in self:
            if order.state not in ("draft", "cancel"):
                raise UserError(_("You can only delete draft or cancelled orders."))
        return super().unlink()

    def copy(self, default=None):
        default = dict(default or {})
        default["name"] = "/"
        return super().copy(default)

    # ══════════════════════════════════════════════════════════════════
    # SECTION 8: Action methods (called from buttons in the UI)
    # ══════════════════════════════════════════════════════════════════
    def action_confirm(self):
        self.ensure_one()
        self.write({"state": "sale"})
        return True

    def action_cancel(self):
        self.write({"state": "cancel"})

    def action_draft(self):
        self.write({"state": "draft"})

    # ══════════════════════════════════════════════════════════════════
    # SECTION 9: Business logic methods (private, prefixed with _)
    # ══════════════════════════════════════════════════════════════════
    def _prepare_invoice_values(self):
        self.ensure_one()
        return {
            "partner_id": self.partner_id.id,
            "currency_id": self.currency_id.id,
            "invoice_origin": self.name,
        }
```

### 3.4 Method and Field Naming Rules

These rules are absolute. Follow them without exception.

**Fields:**

| Field type     | Naming rule                    | Examples                                  |
|----------------|--------------------------------|-------------------------------------------|
| Many2one       | End with `_id`                 | `partner_id`, `company_id`, `user_id`     |
| One2many       | End with `_ids`                | `line_ids`, `move_ids`, `child_ids`       |
| Many2many      | End with `_ids`                | `tag_ids`, `category_ids`                 |
| Boolean        | Start with `is_` or `has_`     | `is_done`, `has_invoice`, `is_active`     |
| Char           | Descriptive noun               | `name`, `code`, `reference`               |
| Date/Datetime  | Start with `date_`             | `date_order`, `date_invoice`              |
| Float/Monetary | Start with `amount_` or descriptive | `amount_total`, `price_unit`, `quantity`  |
| Selection      | Named after the concept        | `state`, `type`, `priority`               |

**Methods:**

| Method purpose              | Naming pattern                 | Examples                                    |
|-----------------------------|--------------------------------|---------------------------------------------|
| Compute a field value       | `_compute_<field_name>`        | `_compute_amount_total`                     |
| Inverse of a computed field | `_inverse_<field_name>`        | `_inverse_amount_total`                     |
| Search for a computed field | `_search_<field_name>`         | `_search_amount_total`                      |
| Onchange handler            | `_onchange_<field_name>`       | `_onchange_partner_id`                      |
| Python constraint           | `_check_<rule_description>`    | `_check_date_order`, `_check_positive_qty`  |
| Default value method        | `_default_<field_name>`        | `_default_warehouse_id`                     |
| UI button action            | `action_<verb>`                | `action_confirm`, `action_cancel`           |
| Cron job handler            | `_cron_<task_description>`     | `_cron_send_reminders`, `_cron_cleanup`     |
| Private business logic      | `_<descriptive_name>`          | `_prepare_invoice_values`, `_get_report_data` |
| Prepare values for create   | `_prepare_<model>_values`      | `_prepare_invoice_values`                   |
| CRUD overrides              | `create`, `write`, `unlink`, `copy` | (no prefix, keep original names)       |

**Critical rule:** Methods called from XML buttons (type="object") MUST NOT start with `_`. The underscore prefix makes a method private and inaccessible from the UI. Action methods use the `action_` prefix without leading underscore.

**Critical rule:** Methods that are internal (not called from UI) MUST start with `_`. This signals to other developers and the ORM that the method is not intended to be called from the XML interface.

### 3.5 Recordset Methods and Patterns

**`self.ensure_one()`** — Call this as the FIRST line in any method that expects a single record. It raises `ValueError` if `self` contains zero or more than one record.

```python
def action_confirm(self):
    self.ensure_one()  # ALWAYS first line for singleton methods
    ...
```

**Recordset iteration** — Use direct iteration for multi-record methods:

```python
def _compute_amount(self):
    for record in self:
        record.amount = record.price * record.qty
```

**Recordset operations** — Prefer these over Python list comprehensions:

```python
# CORRECT: use mapped(), filtered(), sorted()
names = self.line_ids.mapped("product_id.name")
confirmed = self.filtered(lambda r: r.state == "sale")
by_date = self.sorted(key=lambda r: r.date_order)

# INCORRECT: do not use list comprehensions on recordsets
names = [line.product_id.name for line in self.line_ids]  # avoid this
```

### 3.6 ORM Best Practices

**super() calls** — ALWAYS call `super()` when overriding CRUD methods. The position matters:

```python
# Call super() FIRST when you need the created record:
@api.model_create_multi
def create(self, vals_list):
    records = super().create(vals_list)
    # post-create logic using records
    return records

# Call super() LAST when you need to modify vals before creation:
@api.model_create_multi
def create(self, vals_list):
    for vals in vals_list:
        vals["name"] = self.env["ir.sequence"].next_by_code("sale.order")
    return super().create(vals_list)

# write() and unlink() — call super() in the position that makes logical sense:
def write(self, vals):
    # pre-write checks here
    result = super().write(vals)
    # post-write actions here
    return result

def unlink(self):
    # pre-delete checks (e.g., "cannot delete if confirmed")
    for record in self:
        if record.state == "sale":
            raise UserError(_("Cannot delete confirmed orders."))
    return super().unlink()
```

**`self.env.ref()`** — ALWAYS use `self.env.ref("module_name.xml_id")` to reference records by XML ID. NEVER hard-code database integer IDs.

```python
# CORRECT
group = self.env.ref("sales_team.group_sale_manager")

# INCORRECT — database IDs change between instances
group = self.env["res.groups"].browse(42)
```

**`sudo()`** — ONLY use `sudo()` when the current user lacks permissions but the operation is legitimate. ALWAYS add a comment explaining why.

```python
# sudo() needed because users don't have write access to ir.sequence
sequence_value = self.env["ir.sequence"].sudo().next_by_code("sale.order")
```

**Raw SQL** — Avoid raw SQL. Use ORM methods (`search`, `read_group`, `mapped`, `filtered`). When raw SQL is absolutely necessary (complex reporting, performance-critical aggregation), follow these rules:

```python
# CORRECT: parameterized query, NEVER use f-strings or % formatting with user input
self.env.cr.execute(
    "SELECT partner_id, SUM(amount_total) FROM sale_order WHERE state = %s GROUP BY partner_id",
    ("sale",),
)

# INCORRECT — SQL injection vulnerability
self.env.cr.execute(f"SELECT * FROM sale_order WHERE state = '{state}'")
```

**One2many and Many2many write operations** — Use `fields.Command` (Odoo 14+):

```python
from odoo import Command

# In create() or write() vals:
vals = {
    "line_ids": [
        Command.create({"product_id": 1, "quantity": 5}),    # (0, 0, values)
        Command.update(line_id, {"quantity": 10}),            # (1, id, values)
        Command.delete(line_id),                               # (2, id)
        Command.unlink(line_id),                               # (3, id)
        Command.link(existing_id),                             # (4, id)
        Command.clear(),                                       # (5,)
        Command.set([id1, id2, id3]),                          # (6, 0, [ids])
    ],
}
```

**Context manipulation** — NEVER modify `self.env.context` directly. Use `with_context()`:

```python
# CORRECT
self_with_lang = self.with_context(lang="en_US")

# INCORRECT
self.env.context["lang"] = "en_US"
```

**Multi-company** — Use `with_company()` when operating in a different company context:

```python
record = self.with_company(target_company)
```

### 3.7 Exception Handling

Use exactly two exception types:

| Exception          | When to use                                                     |
|--------------------|-----------------------------------------------------------------|
| `UserError`        | Business logic violations shown to the end user in a dialog box. Example: "You cannot confirm an empty order." |
| `ValidationError`  | Data integrity violations, typically in `@api.constrains` methods. Example: "Quantity must be positive." |

```python
from odoo.exceptions import UserError, ValidationError

# In a button action or business logic:
if not self.line_ids:
    raise UserError(_("Cannot confirm an order with no lines."))

# In a constraint method:
@api.constrains("quantity")
def _check_quantity(self):
    for record in self:
        if record.quantity <= 0:
            raise ValidationError(_("Quantity must be greater than zero."))
```

NEVER use generic Python exceptions (`ValueError`, `RuntimeError`) for user-facing errors. NEVER use `UserError` inside `@api.constrains` — use `ValidationError`. NEVER use `ValidationError` outside constraint methods — use `UserError`.

### 3.8 Field Declaration Rules

**`copy=False`** — Set on fields that MUST NOT be duplicated when the record is copied. Always set `copy=False` on:
- Sequence/reference fields (e.g., `name` when auto-generated)
- `state` fields
- Computed fields that depend on external state
- Date fields that represent timestamps of events (e.g., `date_confirmed`)

**`tracking=True`** — Set on fields whose changes should appear in the chatter log. Use on: `state`, `partner_id`, `user_id`, and other business-critical fields.

**`Monetary` fields** — ALWAYS declare a corresponding `currency_id` Many2one field. Specify it with `currency_field="currency_id"`.

```python
currency_id = fields.Many2one("res.currency", string="Currency", required=True)
amount_total = fields.Monetary(string="Total", currency_field="currency_id")
```

**`Selection` fields** — Define the selection list as a class-level constant when reused, or inline in the field:

```python
# Inline (most common for state):
state = fields.Selection(
    selection=[("draft", "Draft"), ("done", "Done")],
    default="draft",
    required=True,
)

# Class-level constant (when reused across fields or in other methods):
PRIORITY_SELECTION = [("0", "Normal"), ("1", "Urgent")]
priority = fields.Selection(selection=PRIORITY_SELECTION, default="0")
```

**Compute fields** — Rules:
- `store=True` — set when the computed value should be saved to the database. Use when: the field is searched, filtered, sorted, or used in SQL GROUP BY. This triggers recomputation whenever dependencies change.
- `store=False` (default) — value is computed on-the-fly every time it is read. Use for display-only fields.
- `@api.depends(...)` — ALWAYS specify complete dependency paths. If your field depends on `line_ids.price_unit`, then changing `price_unit` on any line triggers recomputation.

```python
amount_total = fields.Monetary(
    compute="_compute_amount_total",
    store=True,                      # saved to DB, recomputed on dependency change
    currency_field="currency_id",
)

@api.depends("line_ids.price_subtotal", "line_ids.tax_amount")
def _compute_amount_total(self):
    for order in self:
        order.amount_total = sum(order.line_ids.mapped("price_subtotal"))
```

### 3.9 Decorator Reference

| Decorator              | Purpose                                                    | Rules                                                                |
|------------------------|------------------------------------------------------------|----------------------------------------------------------------------|
| `@api.model`           | Method operates on the model, not on a recordset           | `self` is an empty recordset. Use for methods like `_default_*`, class-level operations. |
| `@api.model_create_multi` | Override for `create()` that accepts a list of vals dicts | ALWAYS use this instead of bare `create()` override in Odoo 14+.     |
| `@api.depends(*fields)` | Declares field dependencies for compute methods           | MUST list ALL fields that affect the computed value. Missing dependencies = stale data. |
| `@api.constrains(*fields)` | Python-level constraint triggered on create/write       | ALWAYS raise `ValidationError` on failure. Never `UserError`.        |
| `@api.onchange(*fields)` | UI-only trigger when a field changes in the form          | Does NOT trigger on `create()`/`write()` from code. Prefer compute fields over onchange. |
| `@api.returns(model)`  | Declares the return type                                   | Rarely needed. Do not use unless required.                           |

**Deprecated decorators (NEVER use):**
- `@api.one` — removed in Odoo 13
- `@api.multi` — removed in Odoo 13

### 3.10 Translations

**In Python code:** Wrap ALL user-facing strings with `_()`:

```python
from odoo import _

raise UserError(_("Cannot confirm an empty order."))
```

**In field definitions:** `string=` and `help=` are automatically translatable. Do NOT wrap them with `_()`.

**At class level (Selection tuples, constants):** Use `_lt()` for lazy translation:

```python
from odoo.tools.translate import _lt

STATES = [("draft", _lt("Draft")), ("done", _lt("Done"))]
```

**String formatting rules for translations:**

```python
# CORRECT: use %s or .format() INSIDE the _() call
msg = _("Order %s has been confirmed.", self.name)
msg = _("Order %(name)s has been confirmed.", name=self.name)

# INCORRECT: NEVER concatenate translated strings
msg = _("Order ") + self.name + _(" has been confirmed.")  # breaks translations
```

---

## 4. XML Conventions

### 4.1 XML ID Naming Rules

XML IDs (also called "external IDs" or "data references") MUST follow these patterns exactly:

| Element type          | Pattern                                           | Example                                    |
|-----------------------|---------------------------------------------------|--------------------------------------------|
| Form view             | `view_<model_underscored>_form`                   | `view_sale_order_form`                     |
| Tree/list view        | `view_<model_underscored>_tree`                   | `view_sale_order_tree`                     |
| Search view           | `view_<model_underscored>_search`                 | `view_sale_order_search`                   |
| Kanban view           | `view_<model_underscored>_kanban`                 | `view_sale_order_kanban`                   |
| Pivot view            | `view_<model_underscored>_pivot`                  | `view_sale_order_pivot`                    |
| Graph view            | `view_<model_underscored>_graph`                  | `view_sale_order_graph`                    |
| Calendar view         | `view_<model_underscored>_calendar`               | `view_sale_order_calendar`                 |
| Activity view         | `view_<model_underscored>_activity`               | `view_sale_order_activity`                 |
| Inherited view        | `view_<model_underscored>_<type>_inherit_<module>`| `view_sale_order_form_inherit_my_module`   |
| Window action         | `action_<model_underscored>`                      | `action_sale_order`                        |
| Server action         | `action_server_<description>`                     | `action_server_confirm_orders`             |
| Menu (root)           | `menu_<app>_root`                                 | `menu_sale_root`                           |
| Menu (sub)            | `menu_<description>`                              | `menu_sale_orders`                         |
| Security group        | `group_<role>`                                    | `group_sale_manager`                       |
| Record rule           | `rule_<model_underscored>_<description>`          | `rule_sale_order_multi_company`            |
| Sequence              | `seq_<model_underscored>`                         | `seq_sale_order`                           |
| Email template        | `email_template_<description>`                    | `email_template_sale_confirmation`         |
| Report action         | `action_report_<description>`                     | `action_report_sale_order`                 |
| Report template       | `report_<description>_document`                   | `report_sale_order_document`               |
| Cron job              | `ir_cron_<description>`                           | `ir_cron_send_reminders`                   |

### 4.2 View Structure

#### Form View Canonical Structure

```xml
<record id="view_sale_order_form" model="ir.ui.view">
    <field name="name">sale.order.form</field>
    <field name="model">sale.order</field>
    <field name="arch" type="xml">
        <form string="Sales Order">
            <!-- 1. HEADER: status bar buttons and state widget -->
            <header>
                <button name="action_confirm"
                        string="Confirm"
                        type="object"
                        class="oe_highlight"
                        invisible="state != 'draft'"/>
                <button name="action_cancel"
                        string="Cancel"
                        type="object"
                        invisible="state in ('draft', 'cancel')"/>
                <field name="state"
                       widget="statusbar"
                       statusbar_visible="draft,sale,done"/>
            </header>

            <!-- 2. SHEET: main content area -->
            <sheet>
                <!-- 2a. Smart buttons (top right) -->
                <div class="oe_button_box" name="button_box">
                    <button name="action_view_invoice"
                            type="object"
                            class="oe_stat_button"
                            icon="fa-pencil-square-o">
                        <field name="invoice_count" widget="statinfo" string="Invoices"/>
                    </button>
                </div>

                <!-- 2b. Title area -->
                <div class="oe_title">
                    <h1>
                        <field name="name" readonly="1"/>
                    </h1>
                </div>

                <!-- 2c. Fields in groups (2-column layout) -->
                <group>
                    <group>  <!-- Left column -->
                        <field name="partner_id"/>
                        <field name="date_order"/>
                    </group>
                    <group>  <!-- Right column -->
                        <field name="currency_id"/>
                        <field name="company_id"/>
                    </group>
                </group>

                <!-- 2d. Notebook for tabbed sections -->
                <notebook>
                    <page string="Order Lines" name="order_lines">
                        <field name="line_ids">
                            <tree editable="bottom">
                                <field name="product_id"/>
                                <field name="quantity"/>
                                <field name="price_unit"/>
                                <field name="price_subtotal"/>
                            </tree>
                        </field>
                    </page>
                    <page string="Other Information" name="other_info">
                        <group>
                            <field name="note"/>
                        </group>
                    </page>
                </notebook>
            </sheet>

            <!-- 3. CHATTER: outside <sheet>, at the bottom -->
            <div class="oe_chatter">
                <field name="message_follower_ids"/>
                <field name="activity_ids"/>
                <field name="message_ids"/>
            </div>
        </form>
    </field>
</record>
```

Key structural rules:
- `<header>` is the FIRST child of `<form>`. Contains buttons and statusbar.
- `<sheet>` wraps all main content. Everything except chatter goes inside `<sheet>`.
- `<div class="oe_chatter">` is OUTSIDE `<sheet>`, as the LAST child of `<form>`. It contains `message_follower_ids`, `activity_ids`, and `message_ids` in that order.
- Two-column layout: `<group><group>left</group><group>right</group></group>`.
- `<notebook>` with `<page>` elements for tabbed sections.
- Give `<page>` elements a `name` attribute for easier inheritance targeting.

#### Tree/List View

```xml
<record id="view_sale_order_tree" model="ir.ui.view">
    <field name="name">sale.order.tree</field>
    <field name="model">sale.order</field>
    <field name="arch" type="xml">
        <tree string="Sales Orders" decoration-danger="state == 'cancel'" multi_edit="1">
            <field name="name"/>
            <field name="partner_id"/>
            <field name="date_order"/>
            <field name="state" decoration-success="state == 'sale'" widget="badge"/>
            <field name="amount_total" sum="Total"/>
        </tree>
    </field>
</record>
```

#### Search View

```xml
<record id="view_sale_order_search" model="ir.ui.view">
    <field name="name">sale.order.search</field>
    <field name="model">sale.order</field>
    <field name="arch" type="xml">
        <search string="Search Sales Orders">
            <!-- Search fields -->
            <field name="name"/>
            <field name="partner_id" operator="child_of"/>

            <!-- Filters -->
            <filter name="filter_draft" string="Draft" domain="[('state', '=', 'draft')]"/>
            <filter name="filter_confirmed" string="Confirmed" domain="[('state', '=', 'sale')]"/>
            <separator/>
            <filter name="filter_my_orders" string="My Orders" domain="[('user_id', '=', uid)]"/>

            <!-- Group By -->
            <group expand="0" string="Group By">
                <filter name="groupby_partner" string="Customer" context="{'group_by': 'partner_id'}"/>
                <filter name="groupby_state" string="Status" context="{'group_by': 'state'}"/>
            </group>
        </search>
    </field>
</record>
```

Give every `<filter>` a `name` attribute. This enables activating the filter via context: `search_default_filter_draft=1`.

### 4.3 View Inheritance

When extending views from other modules:

```xml
<record id="view_sale_order_form_inherit_my_module" model="ir.ui.view">
    <field name="name">sale.order.form.inherit.my_module</field>
    <field name="model">sale.order</field>
    <field name="inherit_id" ref="sale.view_order_form"/>
    <field name="arch" type="xml">
        <!-- Add a field after an existing field -->
        <xpath expr="//field[@name='partner_id']" position="after">
            <field name="my_custom_field"/>
        </xpath>

        <!-- Add a field inside a group -->
        <xpath expr="//group[@name='sale_header']" position="inside">
            <field name="another_field"/>
        </xpath>

        <!-- Change an attribute on an existing element -->
        <xpath expr="//field[@name='partner_id']" position="attributes">
            <attribute name="required">1</attribute>
        </xpath>

        <!-- Shorthand: use <field> directly instead of xpath when the field name is unique -->
        <field name="note" position="after">
            <field name="custom_note"/>
        </field>
    </field>
</record>
```

**Position values:**
- `after` — insert new content after the matched element (sibling)
- `before` — insert new content before the matched element (sibling)
- `inside` — insert new content as the last child of the matched element
- `replace` — replace the matched element entirely. USE SPARINGLY. Prefer `attributes` for small changes.
- `attributes` — modify XML attributes of the matched element without replacing it

**Priority** — default view priority is 16. Inherited views load in priority order. Use a higher priority number (e.g., 20, 50) to ensure your view loads after other inherited views.

### 4.4 Dynamic Visibility (Odoo 17+ vs Earlier)

**Odoo 17+:** Use `invisible`, `readonly`, and `required` as direct attributes with Python-like domain expressions:

```xml
<field name="partner_shipping_id" invisible="state != 'sale'"/>
<field name="amount" readonly="state == 'done'"/>
<field name="partner_id" required="state == 'sale'"/>
```

**Odoo 16 and earlier:** Use the `attrs` attribute with domain syntax:

```xml
<field name="partner_shipping_id"
       attrs="{'invisible': [('state', '!=', 'sale')],
               'readonly': [('state', '=', 'done')],
               'required': [('state', '=', 'sale')]}"/>
```

### 4.5 Action Definitions

```xml
<record id="action_sale_order" model="ir.actions.act_window">
    <field name="name">Sales Orders</field>
    <field name="res_model">sale.order</field>
    <field name="view_mode">tree,form,kanban,pivot,graph</field>
    <field name="search_view_id" ref="view_sale_order_search"/>
    <field name="context">{'search_default_filter_my_orders': 1}</field>
    <field name="domain">[('state', '!=', 'cancel')]</field>
    <field name="help" type="html">
        <p class="o_view_nocontent_smiling_face">
            Create your first sales order!
        </p>
    </field>
</record>
```

### 4.6 Menu Definitions

```xml
<!-- Root menu (appears in the top bar) -->
<menuitem id="menu_sale_root"
          name="Sales"
          sequence="10"
          web_icon="sale,static/description/icon.png"/>

<!-- First-level submenu -->
<menuitem id="menu_sale_orders"
          name="Orders"
          parent="menu_sale_root"
          sequence="10"/>

<!-- Action-linked menu item (leaf) -->
<menuitem id="menu_sale_order_list"
          name="Sales Orders"
          parent="menu_sale_orders"
          action="action_sale_order"
          sequence="10"/>
```

### 4.7 Noupdate Flag

Use `noupdate="1"` on `<odoo>` or `<data>` wrapper for records that should NOT be overwritten when the module is upgraded. This includes:
- User-modifiable reference data
- Record rules
- Email templates (users may customize them)
- Sequences (users may change numbering)

```xml
<odoo noupdate="1">
    <record id="seq_sale_order" model="ir.sequence">
        <field name="name">Sales Order</field>
        <field name="code">sale.order</field>
        <field name="prefix">SO</field>
        <field name="padding">5</field>
    </record>
</odoo>
```

Do NOT use `noupdate="1"` on views, menu items, or access rights — those should be updated on module upgrade.

### 4.8 Many2one Field Widget Options

Common widget options for Many2one fields in XML views:

```xml
<!-- Prevent creating new records from the dropdown -->
<field name="partner_id" options="{'no_create': True}"/>

<!-- Prevent opening the record's form view -->
<field name="partner_id" options="{'no_open': True}"/>

<!-- Prevent both -->
<field name="partner_id" options="{'no_create': True, 'no_open': True}"/>

<!-- Prevent quick-create (the inline "Create" option) but allow "Create and Edit" -->
<field name="partner_id" options="{'no_quick_create': True}"/>
```

---

## 5. Security

### 5.1 Model Access Rights (`ir.model.access.csv`)

This CSV file defines which user groups can perform CRUD operations on which models.

```csv
id,name,model_id/id,group_id/id,perm_read,perm_write,perm_create,perm_unlink
access_sale_order_user,sale.order.user,model_sale_order,sales_team.group_sale_salesman,1,1,1,0
access_sale_order_manager,sale.order.manager,model_sale_order,sales_team.group_sale_manager,1,1,1,1
access_sale_order_line_user,sale.order.line.user,model_sale_order_line,sales_team.group_sale_salesman,1,1,1,1
```

Column rules:
- `id` — unique XML ID. Pattern: `access_<model_underscored>_<group_shortname>`
- `name` — human-readable description. Pattern: `<model.name>.<group_shortname>`
- `model_id/id` — reference to the model. Pattern: `model_<model_name_with_underscores>`. The model `sale.order` becomes `model_sale_order`.
- `group_id/id` — reference to the security group XML ID. Use `module.group_name` format.
- `perm_read`, `perm_write`, `perm_create`, `perm_unlink` — `1` to grant, `0` to deny.

**Rules:**
- Create AT LEAST one access rule for every model you define. If no access rule exists, the model is inaccessible.
- Transient models (wizards) also need access rules.
- Typically define two levels: user (read/write/create, no delete) and manager (full CRUD).
- If `group_id/id` is empty, the rule applies to ALL users (including public/portal). Use this rarely and intentionally.

### 5.2 Record Rules (Row-Level Security)

Defined in XML. Restrict which specific records a user can access based on domain filters.

```xml
<record id="rule_sale_order_see_own" model="ir.rule">
    <field name="name">Sale Order: see own only</field>
    <field name="model_id" ref="model_sale_order"/>
    <field name="domain_force">[('user_id', '=', user.id)]</field>
    <field name="groups" eval="[(4, ref('sales_team.group_sale_salesman'))]"/>
    <field name="perm_read" eval="True"/>
    <field name="perm_write" eval="True"/>
    <field name="perm_create" eval="True"/>
    <field name="perm_unlink" eval="True"/>
</record>
```

**Global rules** — To create a rule that applies to ALL users regardless of group, omit the `groups` field or set it to `[(5,)]` (clear). Mark as global:

```xml
<field name="global" eval="True"/>
```

**Multi-company rule** — Standard pattern:

```xml
<record id="rule_sale_order_multi_company" model="ir.rule">
    <field name="name">Sale Order: multi-company</field>
    <field name="model_id" ref="model_sale_order"/>
    <field name="domain_force">
        ['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]
    </field>
    <field name="global" eval="True"/>
</record>
```

### 5.3 Security Groups

Define custom security groups when your module needs tiered access:

```xml
<record id="group_sale_user" model="res.groups">
    <field name="name">Sales: User</field>
    <field name="category_id" ref="base.module_category_sales"/>
    <field name="implied_ids" eval="[(4, ref('base.group_user'))]"/>
</record>

<record id="group_sale_manager" model="res.groups">
    <field name="name">Sales: Manager</field>
    <field name="category_id" ref="base.module_category_sales"/>
    <field name="implied_ids" eval="[(4, ref('group_sale_user'))]"/>
    <field name="users" eval="[(4, ref('base.user_root')), (4, ref('base.user_admin'))]"/>
</record>
```

Convention: Manager group implies User group via `implied_ids`. This creates an inheritance chain so managers automatically get all user permissions.

---

## 6. Inheritance Patterns

### 6.0 One Inheritance per Model/Record Rule

**Within a single module, each model and each record (view, action, etc.) MUST be inherited at most once.** Consolidate all changes to the same model into a single class and all changes to the same view into a single `<record>` block.

```python
# CORRECT — one inheritance of sale.order per module
class SaleOrder(models.Model):
    _inherit = "sale.order"

    custom_field_a = fields.Char(string="Custom A")
    custom_field_b = fields.Boolean(string="Custom B")

    def action_confirm(self):
        result = super().action_confirm()
        self._do_custom_a_logic()
        self._do_custom_b_logic()
        return result
```

```python
# INCORRECT — multiple inheritances of the same model in the same module
class SaleOrderCustomA(models.Model):
    _inherit = "sale.order"
    custom_field_a = fields.Char(string="Custom A")

class SaleOrderCustomB(models.Model):
    _inherit = "sale.order"
    custom_field_b = fields.Boolean(string="Custom B")
```

The same applies to XML records — use a single inherited view record with multiple xpath expressions:

```xml
<!-- CORRECT — one inherited view record with all changes -->
<record id="view_sale_order_form_inherit_my_module" model="ir.ui.view">
    <field name="name">sale.order.form.inherit.my_module</field>
    <field name="model">sale.order</field>
    <field name="inherit_id" ref="sale.view_order_form"/>
    <field name="arch" type="xml">
        <xpath expr="//field[@name='partner_id']" position="after">
            <field name="custom_field_a"/>
        </xpath>
        <xpath expr="//field[@name='date_order']" position="after">
            <field name="custom_field_b"/>
        </xpath>
    </field>
</record>
```

**Exceptions** — splitting into multiple inheritances is acceptable ONLY when:
- **Extensibility**: other modules need to inherit or override one part independently
- **Maintainability**: the changes are so large that a single class/record becomes unmanageable
- **Separation of concerns**: the changes are truly unrelated features — but in that case, consider whether they belong in separate *modules* instead

When in doubt, consolidate. Separation of concerns should happen at the **module level**, not by splitting inheritances within the same module.

### 6.1 Classical Inheritance (Extension) — Most Common

Extend an existing model without creating a new database table. The extended model keeps the same `_name`.

```python
class SaleOrder(models.Model):
    _inherit = "sale.order"  # NO _name — extending the existing model

    custom_field = fields.Char(string="Custom Field")

    def action_confirm(self):
        # Add custom logic before or after calling super
        result = super().action_confirm()
        # post-confirm logic
        return result
```

Use this pattern for: adding fields, overriding methods, adding constraints to existing models.

### 6.2 Prototype Inheritance (Copy) — Rare

Create a NEW model that copies all fields and methods from an existing model into a new database table.

```python
class PurchaseQuotation(models.Model):
    _name = "purchase.quotation"          # NEW model name
    _inherit = "sale.order"                # copies from sale.order
    _description = "Purchase Quotation"
```

Use this pattern for: creating a model that is structurally identical to another but stores data separately. This is rarely needed.

### 6.3 Delegation Inheritance (Composition) — Use Carefully

Link a new model to an existing model using a required Many2one, automatically delegating field access.

```python
class ProductProduct(models.Model):
    _name = "product.product"
    _inherits = {"product.template": "product_tmpl_id"}  # note: _inheritS (with S)
    _description = "Product Variant"

    product_tmpl_id = fields.Many2one(
        "product.template", required=True, ondelete="cascade"
    )
    barcode = fields.Char(string="Barcode")  # field specific to this model
```

Use this pattern for: variant/specialization relationships where the child model should transparently expose the parent's fields. Example: `product.product` delegates to `product.template`.

### 6.4 Mixin Inheritance

Use `AbstractModel` to define reusable mixins that do not create database tables:

```python
class MailThread(models.AbstractModel):
    _name = "mail.thread"
    _description = "Mail Thread"

    message_ids = fields.One2many("mail.message", "res_id", string="Messages")
```

Consuming model:

```python
class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["mail.thread", "mail.activity.mixin"]
```

Common mixins to inherit:
- `mail.thread` — chatter, messaging, followers
- `mail.activity.mixin` — scheduled activities
- `portal.mixin` — portal/website access
- `image.mixin` — image handling with thumbnails

---

## 7. Testing

### 7.1 Test File Organization

- All test files go in the `tests/` directory.
- Each test file MUST be named `test_<feature>.py`.
- `tests/__init__.py` MUST import all test files.

```python
# tests/__init__.py
from . import test_sale_order
from . import test_sale_order_line
```

### 7.2 Test Class Structure

```python
from odoo.tests import tagged, TransactionCase, Form
from odoo.exceptions import UserError, ValidationError


@tagged("post_install", "-at_install")
class TestSaleOrder(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Create test data once for all tests in this class
        cls.partner = cls.env["res.partner"].create({"name": "Test Partner"})
        cls.product = cls.env["product.product"].create({
            "name": "Test Product",
            "list_price": 100.0,
        })

    def test_create_sale_order(self):
        """Test that a sale order is created in draft state."""
        order = self.env["sale.order"].create({
            "partner_id": self.partner.id,
        })
        self.assertEqual(order.state, "draft")

    def test_confirm_empty_order_raises(self):
        """Test that confirming an order with no lines raises UserError."""
        order = self.env["sale.order"].create({"partner_id": self.partner.id})
        with self.assertRaises(UserError):
            order.action_confirm()

    def test_negative_quantity_raises(self):
        """Test that a negative quantity triggers a ValidationError."""
        with self.assertRaises(ValidationError):
            self.env["sale.order.line"].create({
                "order_id": self.order.id,
                "product_id": self.product.id,
                "quantity": -5,
            })
```

### 7.3 Test Base Classes

| Class              | Behavior                                                            | Use for                        |
|--------------------|---------------------------------------------------------------------|--------------------------------|
| `TransactionCase`  | Each test method runs in its own transaction that is rolled back    | Most model tests               |
| `SavepointCase`    | Uses savepoints within a single transaction (faster)                | Tests needing shared setup     |
| `HttpCase`         | Full HTTP stack available, can test controllers and UI tours         | Controller tests, UI tours     |

### 7.4 Form Helper for UI Simulation

Use the `Form` helper to simulate how users interact with forms (triggers onchange, compute, etc.):

```python
from odoo.tests.common import Form

def test_onchange_partner(self):
    order_form = Form(self.env["sale.order"])
    order_form.partner_id = self.partner
    # At this point, _onchange_partner_id has been triggered
    self.assertEqual(order_form.currency_id, self.partner.currency_id)
    order = order_form.save()
```

### 7.5 Test Tags

Use `@tagged()` to control when tests run:

```python
@tagged("post_install", "-at_install")  # run after module install, not during
@tagged("-standard", "custom")           # exclude from standard suite, run with --test-tags=custom
```

---

## 8. Performance Best Practices

### 8.1 ORM Efficiency Rules

**NEVER do this — N+1 queries:**
```python
# WRONG: executes one SQL query per record
for order in orders:
    partner_name = order.partner_id.name  # each access may trigger a query
    for line in order.line_ids:           # another query per order
        total += line.price_subtotal
```

**DO this — batched access:**
```python
# CORRECT: prefetch happens automatically when you access fields on a recordset
orders = self.env["sale.order"].search([("state", "=", "sale")])
# Accessing a field on the entire recordset prefetches for all records at once
for order in orders:
    partner_name = order.partner_id.name  # all partner_ids were prefetched
```

**Aggregation — use `read_group()` instead of loading all records:**

```python
# CORRECT: single SQL query with GROUP BY
results = self.env["sale.order"].read_group(
    domain=[("state", "=", "sale")],
    fields=["amount_total:sum"],
    groupby=["partner_id"],
)

# INCORRECT: loads all records into memory
orders = self.env["sale.order"].search([("state", "=", "sale")])
partner_totals = {}
for order in orders:
    partner_totals[order.partner_id] = partner_totals.get(order.partner_id, 0) + order.amount_total
```

**Search efficiency:**
```python
# Use search() directly — it returns a recordset. Do NOT chain search() + browse().
records = self.env["sale.order"].search([("state", "=", "sale")])

# If you only need a count:
count = self.env["sale.order"].search_count([("state", "=", "sale")])
# Do NOT do: len(self.env["sale.order"].search([("state", "=", "sale")]))
```

**SQL constraints over Python constraints** — SQL constraints are enforced at the database level and are faster than Python `@api.constrains` methods. Use SQL constraints for simple uniqueness or check conditions:

```python
_sql_constraints = [
    ("name_uniq", "unique(name, company_id)", "Name must be unique per company!"),
    ("positive_amount", "CHECK(amount > 0)", "Amount must be positive!"),
]
```

### 8.2 Stored Computed Fields

Set `store=True` on computed fields that are:
- Used in search domains
- Used in `GROUP BY` / `read_group()`
- Displayed in tree views with sorting
- Frequently read but infrequently updated

Do NOT set `store=True` on fields that:
- Depend on volatile data that changes constantly
- Have complex dependency chains that would trigger frequent recomputation
- Are only displayed on the form view and rarely read

---

## 9. Common Patterns

### 9.1 Sequence Generation

```python
class SaleOrder(models.Model):
    _name = "sale.order"

    name = fields.Char(
        string="Order Reference",
        required=True,
        copy=False,
        readonly=True,
        default="/",
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].next_by_code("sale.order") or "/"
        return super().create(vals_list)
```

Sequence data (in XML):
```xml
<odoo noupdate="1">
    <record id="seq_sale_order" model="ir.sequence">
        <field name="name">Sales Order</field>
        <field name="code">sale.order</field>
        <field name="prefix">SO</field>
        <field name="padding">5</field>
    </record>
</odoo>
```

### 9.2 Mail Integration (Chatter)

To add the chatter (messages, followers, activities) to a model:

**Python:**
```python
class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Sales Order"

    state = fields.Selection([...], tracking=True)  # changes logged in chatter
    partner_id = fields.Many2one("res.partner", tracking=True)
```

**XML** (in the form view, OUTSIDE `<sheet>`, at the bottom):
```xml
<div class="oe_chatter">
    <field name="message_follower_ids"/>
    <field name="activity_ids"/>
    <field name="message_ids"/>
</div>
```

### 9.3 Multi-Company Pattern

```python
class SaleOrder(models.Model):
    _name = "sale.order"
    _check_company_auto = True  # auto-validate company consistency on relational fields

    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
    )
    # Add check_company=True to all relational fields that should respect company boundaries
    warehouse_id = fields.Many2one(
        "stock.warehouse",
        string="Warehouse",
        check_company=True,
    )
```

### 9.4 Context and Domain Patterns

**Passing defaults via context:**
```xml
<!-- In an action, set a default value for a field -->
<field name="context">{'default_partner_id': active_id, 'default_state': 'draft'}</field>
```

**Activating search filters via context:**
```xml
<field name="context">{'search_default_filter_my_orders': 1}</field>
```

**Domain syntax reference:**
```python
# AND is implicit (default operator between conditions)
[("state", "=", "sale"), ("partner_id", "!=", False)]
# is equivalent to:
["&", ("state", "=", "sale"), ("partner_id", "!=", False)]

# OR requires explicit '|' prefix operator
["|", ("state", "=", "draft"), ("state", "=", "sent")]

# Complex: (state = sale) AND (partner_id is set OR amount > 100)
["&", ("state", "=", "sale"), "|", ("partner_id", "!=", False), ("amount_total", ">", 100)]
```

### 9.5 Wizard (Transient Model) Pattern

```python
# wizards/sale_make_invoice.py
class SaleMakeInvoice(models.TransientModel):
    _name = "sale.make.invoice"
    _description = "Create Invoice from Sales Order"

    order_id = fields.Many2one("sale.order", string="Sales Order", required=True)
    date_invoice = fields.Date(string="Invoice Date", default=fields.Date.today)

    def action_create_invoice(self):
        self.ensure_one()
        invoice = self.env["account.move"].create(
            self.order_id._prepare_invoice_values()
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "res_id": invoice.id,
            "view_mode": "form",
        }
```

Wizard XML view:
```xml
<record id="view_sale_make_invoice_form" model="ir.ui.view">
    <field name="name">sale.make.invoice.form</field>
    <field name="model">sale.make.invoice</field>
    <field name="arch" type="xml">
        <form string="Create Invoice">
            <group>
                <field name="order_id"/>
                <field name="date_invoice"/>
            </group>
            <footer>
                <button name="action_create_invoice"
                        string="Create Invoice"
                        type="object"
                        class="oe_highlight"/>
                <button string="Cancel" special="cancel"/>
            </footer>
        </form>
    </field>
</record>

<record id="action_sale_make_invoice" model="ir.actions.act_window">
    <field name="name">Create Invoice</field>
    <field name="res_model">sale.make.invoice</field>
    <field name="view_mode">form</field>
    <field name="target">new</field>
</record>
```

### 9.6 Cron Job Pattern

```xml
<odoo noupdate="1">
    <record id="ir_cron_send_reminders" model="ir.cron">
        <field name="name">Sales: Send Payment Reminders</field>
        <field name="model_id" ref="model_sale_order"/>
        <field name="state">code</field>
        <field name="code">model._cron_send_payment_reminders()</field>
        <field name="interval_number">1</field>
        <field name="interval_type">days</field>
        <field name="numbercall">-1</field>  <!-- -1 = infinite -->
        <field name="doall" eval="False"/>   <!-- False = skip missed runs -->
    </record>
</odoo>
```

Python method:
```python
@api.model
def _cron_send_payment_reminders(self):
    overdue_orders = self.search([
        ("state", "=", "sale"),
        ("date_due", "<", fields.Date.today()),
    ])
    for order in overdue_orders:
        order._send_payment_reminder()
```

### 9.7 Report Pattern

Report action:
```xml
<record id="action_report_sale_order" model="ir.actions.report">
    <field name="name">Sales Order</field>
    <field name="model">sale.order</field>
    <field name="report_type">qweb-pdf</field>
    <field name="report_name">my_module.report_sale_order_document</field>
    <field name="report_file">my_module.report_sale_order_document</field>
    <field name="print_report_name">'SO - %s' % (object.name)</field>
    <field name="binding_model_id" ref="model_sale_order"/>
    <field name="binding_type">report</field>
</record>
```

QWeb report template:
```xml
<template id="report_sale_order_document">
    <t t-call="web.html_container">
        <t t-foreach="docs" t-as="doc">
            <t t-call="web.external_layout">
                <div class="page">
                    <h2><t t-esc="doc.name"/></h2>
                    <table class="table table-sm">
                        <thead>
                            <tr>
                                <th>Product</th>
                                <th>Quantity</th>
                                <th>Price</th>
                            </tr>
                        </thead>
                        <tbody>
                            <t t-foreach="doc.line_ids" t-as="line">
                                <tr>
                                    <td><t t-esc="line.product_id.name"/></td>
                                    <td><t t-esc="line.quantity"/></td>
                                    <td><t t-esc="line.price_unit"/></td>
                                </tr>
                            </t>
                        </tbody>
                    </table>
                </div>
            </t>
        </t>
    </t>
</template>
```

---

## 10. JavaScript / OWL Conventions (Odoo 15+)

### 10.1 File Organization

```
static/
├── src/
│   ├── js/
│   │   └── my_component.js       # OWL component JavaScript
│   ├── xml/
│   │   └── my_component.xml      # OWL component template
│   └── scss/
│       └── my_component.scss     # Component styles
```

### 10.2 Asset Declaration in Manifest

```python
"assets": {
    "web.assets_backend": [
        "my_module/static/src/js/my_component.js",
        "my_module/static/src/xml/my_component.xml",
        "my_module/static/src/scss/my_component.scss",
    ],
    # For frontend/website assets:
    "web.assets_frontend": [
        "my_module/static/src/js/frontend_widget.js",
    ],
},
```

### 10.3 OWL Component (Odoo 16+/17+)

```javascript
/** @odoo-module **/

import { Component, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class MyComponent extends Component {
    static template = "my_module.MyComponent";
    static props = {
        recordId: { type: Number, optional: true },
    };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.state = useState({ count: 0 });
    }

    async onButtonClick() {
        this.state.count++;
        this.notification.add("Button clicked!", { type: "success" });
    }
}

// Register in appropriate registry
registry.category("actions").add("my_module.MyAction", MyComponent);
```

OWL template (XML):
```xml
<?xml version="1.0" encoding="UTF-8"?>
<templates xml:space="preserve">
    <t t-name="my_module.MyComponent">
        <div class="my-component">
            <span>Count: <t t-esc="state.count"/></span>
            <button t-on-click="onButtonClick" class="btn btn-primary">
                Click Me
            </button>
        </div>
    </t>
</templates>
```

### 10.4 Legacy Widget Pattern (Odoo 14 and earlier)

```javascript
odoo.define("my_module.MyWidget", function (require) {
    "use strict";

    var Widget = require("web.Widget");

    var MyWidget = Widget.extend({
        template: "my_module.MyWidget",
        events: {
            "click .my-button": "_onButtonClick",
        },
        _onButtonClick: function () {
            // handler logic
        },
    });

    return MyWidget;
});
```

---

## 11. Migration Scripts

When upgrading a module version and database schema changes are needed:

### 11.1 Directory Structure

```
migrations/
└── 17.0.1.1.0/          # target version
    ├── pre-migrate.py    # runs BEFORE the module's fields/views are updated
    └── post-migrate.py   # runs AFTER the module's fields/views are updated
```

### 11.2 Script Structure

```python
# migrations/17.0.1.1.0/pre-migrate.py
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Pre-migration: runs before ORM updates columns/tables."""
    if not version:
        return
    _logger.info("Pre-migrating my_module to 17.0.1.1.0")
    # Use raw SQL here — ORM is not fully available in pre-migrate
    cr.execute("ALTER TABLE sale_order ADD COLUMN IF NOT EXISTS legacy_field VARCHAR")
```

```python
# migrations/17.0.1.1.0/post-migrate.py
import logging
from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Post-migration: runs after ORM updates, full environment available."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    _logger.info("Post-migrating my_module to 17.0.1.1.0")
    orders = env["sale.order"].search([("legacy_field", "!=", False)])
    for order in orders:
        order.new_field = order.legacy_field
```

### 11.3 When to Use Pre vs Post

| Script           | When it runs                                    | Use for                                               |
|------------------|-------------------------------------------------|-------------------------------------------------------|
| `pre-migrate.py` | Before ORM updates the database schema          | Renaming columns, preserving data before columns are dropped, creating temporary columns |
| `post-migrate.py`| After ORM updates the database schema           | Data migration using ORM, computing new field values, cleaning up temporary data |

---

## 12. Git Commit Conventions

### 12.1 Commit Message Prefixes

Every commit message MUST start with a tag in brackets followed by the module name and a colon:

```
[TAG] module_name: short description
```

| Tag     | Meaning                                              | Example                                         |
|---------|------------------------------------------------------|-------------------------------------------------|
| `[ADD]` | New feature or module                                | `[ADD] sale_custom: add custom discount field`   |
| `[IMP]` | Improvement to existing feature                      | `[IMP] sale: improve order confirmation flow`    |
| `[FIX]` | Bug fix                                              | `[FIX] sale: correct tax computation rounding`   |
| `[REM]` | Remove a feature or dead code                        | `[REM] sale: remove deprecated wizard`           |
| `[REF]` | Refactoring (no functional change)                   | `[REF] sale: simplify compute methods`           |
| `[MOV]` | Move code between modules or files                   | `[MOV] sale: move report to sale_report module`  |
| `[MIG]` | Migration to a new Odoo version                      | `[MIG] sale_custom: migrate to 17.0`             |

### 12.2 Branch Naming

One branch per Odoo major version: `17.0`, `16.0`, `15.0`, etc.

### 12.3 PR Rules (OCA)

- One module per pull request.
- Squash all commits before merging.
- PR title follows commit message format: `[ADD] sale_custom: new discount feature`.
- All linting checks must pass (pre-commit, pylint-odoo).

---

## 13. Linting and Code Quality (OCA / pylint-odoo)

### 13.1 Pre-commit Configuration

OCA repositories use pre-commit hooks. Key checks:

- `pylint` with the `pylint-odoo` plugin
- `flake8` for PEP 8 style
- `isort` for import ordering
- `black` for code formatting (some OCA repos)

### 13.2 Common pylint-odoo Rules

| Rule                        | Description                                                  |
|-----------------------------|--------------------------------------------------------------|
| `missing-readme`            | Module must have a README                                    |
| `missing-return`            | All methods must have a return statement or return None       |
| `manifest-required-key`     | Manifest must include required keys                          |
| `translation-required`      | User-facing strings must be wrapped in `_()`                 |
| `except-pass`               | Never silently swallow exceptions with bare `except: pass`   |
| `license-allowed`           | License must be AGPL-3 or LGPL-3                             |
| `method-required-super`     | `create`, `write`, `unlink` MUST call `super()`              |
| `sql-injection`             | SQL queries must use parameterized queries                   |
| `translation-format-truncated` | Translation strings must not be concatenated              |
| `no-raise-unlink`           | Do not raise errors inside `unlink()` without checking state |

---

## 14. Complete Naming Convention Reference Table

This table consolidates ALL naming rules in one place for quick lookup.

| Element                  | Convention                                   | Pattern                                          | Example                                     |
|--------------------------|----------------------------------------------|--------------------------------------------------|----------------------------------------------|
| Module directory         | lowercase + underscores                      | `<app>_<feature>`                                | `sale_stock`                                 |
| Python file (model)      | model name, dots → underscores               | `<model_name>.py`                                | `sale_order.py`                              |
| Python class             | CamelCase                                    | `<ModelName>`                                    | `SaleOrder`                                  |
| Model `_name`            | lowercase, dot-separated                     | `<namespace>.<entity>`                           | `sale.order`                                 |
| Model `_description`     | Title Case, human-readable                   | `"<Human Name>"`                                 | `"Sales Order"`                              |
| Field (Char, Text, etc.) | lowercase + underscores                      | descriptive noun                                 | `name`, `code`, `description`                |
| Field (Many2one)         | lowercase + underscores + `_id`              | `<related_model>_id`                             | `partner_id`, `company_id`                   |
| Field (One2many)         | lowercase + underscores + `_ids`             | `<related_model>_ids`                            | `line_ids`, `move_ids`                       |
| Field (Many2many)        | lowercase + underscores + `_ids`             | `<related_model>_ids`                            | `tag_ids`, `category_ids`                    |
| Field (Boolean)          | `is_` or `has_` prefix                       | `is_<adjective>` or `has_<noun>`                 | `is_done`, `has_invoice`                     |
| Field (Date/Datetime)    | `date_` prefix                               | `date_<event>`                                   | `date_order`, `date_invoice`                 |
| Compute method           | `_compute_<field>`                           |                                                  | `_compute_amount_total`                      |
| Inverse method           | `_inverse_<field>`                           |                                                  | `_inverse_amount_total`                      |
| Search method            | `_search_<field>`                            |                                                  | `_search_display_name`                       |
| Onchange method          | `_onchange_<field>`                          |                                                  | `_onchange_partner_id`                       |
| Constraint method        | `_check_<rule>`                              |                                                  | `_check_positive_qty`                        |
| Default method           | `_default_<field>`                           |                                                  | `_default_warehouse_id`                      |
| Action method (button)   | `action_<verb>`                              |                                                  | `action_confirm`, `action_cancel`            |
| Cron method              | `_cron_<task>`                               |                                                  | `_cron_send_reminders`                       |
| Private method           | `_<descriptive>`                             |                                                  | `_prepare_invoice_values`                    |
| Prepare-values method    | `_prepare_<target>_values`                   |                                                  | `_prepare_invoice_values`                    |
| XML ID (form view)       | `view_<model>_form`                          |                                                  | `view_sale_order_form`                       |
| XML ID (tree view)       | `view_<model>_tree`                          |                                                  | `view_sale_order_tree`                       |
| XML ID (search view)     | `view_<model>_search`                        |                                                  | `view_sale_order_search`                     |
| XML ID (kanban view)     | `view_<model>_kanban`                        |                                                  | `view_sale_order_kanban`                     |
| XML ID (inherited view)  | `view_<model>_<type>_inherit_<module>`       |                                                  | `view_sale_order_form_inherit_my_module`     |
| XML ID (action)          | `action_<model>`                             |                                                  | `action_sale_order`                          |
| XML ID (server action)   | `action_server_<desc>`                       |                                                  | `action_server_confirm_orders`               |
| XML ID (menu root)       | `menu_<app>_root`                            |                                                  | `menu_sale_root`                             |
| XML ID (menu item)       | `menu_<description>`                         |                                                  | `menu_sale_orders`                           |
| XML ID (security group)  | `group_<role>`                               |                                                  | `group_sale_manager`                         |
| XML ID (record rule)     | `rule_<model>_<desc>`                        |                                                  | `rule_sale_order_multi_company`              |
| XML ID (sequence)        | `seq_<model>`                                |                                                  | `seq_sale_order`                             |
| XML ID (cron)            | `ir_cron_<desc>`                             |                                                  | `ir_cron_send_reminders`                     |
| XML ID (report action)   | `action_report_<desc>`                       |                                                  | `action_report_sale_order`                   |
| XML ID (report template) | `report_<desc>_document`                     |                                                  | `report_sale_order_document`                 |
| XML ID (email template)  | `email_template_<desc>`                      |                                                  | `email_template_sale_confirmation`           |
| XML ID (access CSV)      | `access_<model>_<group>`                     |                                                  | `access_sale_order_user`                     |
| SQL constraint name      | `<table>_<rule>`                             |                                                  | `sale_order_name_uniq`                       |
| Version string           | `<odoo_version>.X.Y.Z`                       |                                                  | `17.0.1.0.0`                                 |
| Git commit               | `[TAG] module: description`                  |                                                  | `[IMP] sale: add discount field`             |
| Git branch               | Odoo version number                          | `<major>.0`                                      | `17.0`                                       |
| Translation file         | `i18n/<lang_code>.po`                        |                                                  | `i18n/pt_PT.po`                              |
| Migration directory      | `migrations/<target_version>/`               |                                                  | `migrations/17.0.1.1.0/`                     |

---

## 15. Anti-Patterns — Things to NEVER Do

This section lists common mistakes. Every item here is something you MUST avoid.

1. **NEVER hard-code database IDs.** Always use `self.env.ref("module.xml_id")`.
2. **NEVER use f-strings or string formatting in SQL queries.** Always use parameterized queries with `%s`.
3. **NEVER modify `self.env.context` directly.** Use `self.with_context()`.
4. **NEVER use `@api.one` or `@api.multi`.** They were removed in Odoo 13.
5. **NEVER use `sudo()` without a comment explaining why.**
6. **NEVER raise `UserError` inside `@api.constrains`.** Use `ValidationError`.
7. **NEVER raise `ValidationError` outside `@api.constrains`.** Use `UserError`.
8. **NEVER use bare `except:` or `except Exception: pass`.** Always catch specific exceptions and handle or log them.
9. **NEVER concatenate translated strings.** Use `%s` or format parameters inside `_()`.
10. **NEVER put chatter fields inside `<sheet>`.** They go in `<div class="oe_chatter">` OUTSIDE `<sheet>`.
11. **NEVER use `position="replace"` when `position="attributes"` would suffice.** Replacing entire XML blocks breaks other modules' inheritance.
12. **NEVER rely on transitive dependencies.** If you use a model from module X, list X in your `depends`.
13. **NEVER create a model without at least one `ir.model.access.csv` entry.** The model will be inaccessible.
14. **NEVER use `len(search())` when `search_count()` exists.** `search_count()` is more efficient.
15. **NEVER put `base` in `depends` unless you actually extend a `base` model.**
16. **NEVER name a button method with a leading underscore.** `_action_confirm` is not callable from XML; use `action_confirm`.
17. **NEVER forget to call `super()` in `create`, `write`, `unlink`, or `copy` overrides.**
18. **NEVER use the `openerp` namespace.** It was replaced by `odoo` years ago.
19. **NEVER declare a `Monetary` field without a corresponding `currency_id` field.**
20. **NEVER write one-line compute methods without iterating.** Even single-record compute methods MUST loop: `for rec in self: rec.field = value`.
21. **NEVER inherit the same model or view multiple times within a single module.** Consolidate all changes into one class and one inherited view record. Split only when extensibility, maintainability, or separation of concerns demands it — and even then, consider separate modules instead.
22. **NEVER use f-strings or `.format()` in user-facing `raise UserError()`/`ValidationError()` messages.** This breaks the translation system. Always use `_("Message %s", variable)` or `_("Message %(name)s", name=variable)`.
23. **NEVER define the same method twice in a single class.** Python silently overwrites the first definition. The second definition wins and the first is lost with no error. Always consolidate logic into a single method.
24. **NEVER set `_name` when you only intend to extend a model with `_inherit`.** Setting both `_name` and `_inherit` to different values creates prototype (copy) inheritance — a new database table. If you just want to add fields/methods to an existing model, use ONLY `_inherit` without `_name`.
25. **NEVER write error messages in a hardcoded language (e.g., raw French or Spanish strings).** Always wrap user-facing strings in `_()` for translation, even during initial development. Hardcoded strings cannot be translated later without code changes.
26. **NEVER write a `write()` override longer than ~30 lines.** Extract logic into private helper methods. A massive `write()` with deeply nested conditionals is a maintenance nightmare and makes it nearly impossible for other modules to safely extend the same model.
27. **NEVER swallow exceptions silently with `except Exception: pass`.** At minimum, log the exception with `_logger.exception()`. Silent exception swallowing hides bugs and makes debugging impossible.
28. **NEVER use `sudo()` in `create()` to bypass access rules without a clear, documented reason.** Calling `super(Model, self.sudo()).create(vals)` defeats the entire security model. If sudo is needed, explain why in a comment and limit its scope.
29. **NEVER put multiple unrelated models in the same Python file when creating new models.** One model per file, filename matching the model's `_name` with dots replaced by underscores. Exception: closely related parent+child models (e.g., `SaleOrder` + `SaleOrderLine`) may share a file when extending existing models.
30. **NEVER use non-standard directory names.** Use `data/` not `datas/`, `wizards/` not `wizard_views/`, `security/` not `acl/`. Consistent directory names help developers navigate any module instantly.

---

## 16. Real-World Customization Patterns

This section documents proven patterns observed across dozens of production Odoo customization projects. Use these as templates when implementing similar features.

### 16.1 Module Organization for Client Projects

Split customizations into separate modules per functional area rather than one monolithic module. Use a consistent naming prefix:

```
client_project/
├── client_sale/            # sale.order, sale.order.line extensions
├── client_purchase/        # purchase.order extensions
├── client_product/         # product.template, product.product extensions
├── client_stock/           # stock.picking, stock.move extensions
├── client_account/         # account.move extensions
└── client_base/            # res.partner, res.company, security groups, menus
```

**Rules:**
- The `client_base` module holds shared security groups, menu restructuring, and cross-cutting concerns.
- Each functional module depends on `client_base` plus the relevant Odoo app module.
- This structure allows enabling/disabling features independently and keeps each module focused.

### 16.2 Related Fields for Cross-Record Data

The most common field pattern in customizations is adding `related` fields to surface data from linked records in views:

```python
class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    product_code = fields.Char(related="product_id.default_code", string="Product Code")
    partner_city = fields.Char(related="order_id.partner_id.city", string="Customer City")
```

**When to use:** When users need to see a field from a related record in a tree view, search view, or export — without navigating to the related record.

**When NOT to use:** When you need to store a snapshot of the value at a point in time (use a regular field populated in `create`/`write` instead). Related fields always reflect the current value of the source.

### 16.3 Stored Computed Warning/Status Fields

Add a computed `warnings` or `status_message` field to aggregate validation messages for display in the UI:

```python
class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    warnings = fields.Text(compute="_compute_warnings", store=True)

    @api.depends("partner_id.has_certificate", "order_line.product_qty")
    def _compute_warnings(self):
        for order in self:
            messages = []
            if not order.partner_id.has_certificate:
                messages.append(_("Vendor is not certified."))
            if order.amount_total > order.partner_id.credit_limit:
                messages.append(_("Credit limit exceeded."))
            order.warnings = "\n".join(messages)
```

This pattern keeps validation logic centralized and the warnings visible in both form and tree views.

### 16.4 Button Interception with Confirmation Wizard

When the standard workflow button (`action_confirm`, `button_confirm`) needs additional validation or user confirmation, intercept it and return a wizard:

```python
class SaleOrder(models.Model):
    _inherit = "sale.order"

    force_confirm = fields.Boolean()

    def action_confirm(self):
        for order in self:
            if not order.force_confirm and order.warnings:
                return {
                    "name": _("Confirmation Warning"),
                    "type": "ir.actions.act_window",
                    "res_model": "sale.order.confirmation.wizard",
                    "view_mode": "form",
                    "target": "new",
                    "context": {
                        "default_order_id": order.id,
                        "default_warnings": order.warnings,
                    },
                }
        return super().action_confirm()
```

The wizard provides "Force Confirm" and "Cancel" buttons. The force button sets `force_confirm = True` and calls the original method again.

### 16.5 Context Flags to Gate Side Effects

Use context flags to prevent recursive or unwanted side effects during batch operations:

```python
class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    @api.model_create_multi
    def create(self, vals_list):
        res = super().create(vals_list)
        if not self.env.context.get("skip_packaging_update"):
            res._update_packaging_lines()
        return res

    def write(self, vals):
        res = super().write(vals)
        if vals.get("order_line") and not self.env.context.get("skip_packaging_update"):
            self._update_packaging_lines()
        return res

    def _update_packaging_lines(self):
        # Prevent recursive calls when this method itself writes to order_line
        self = self.with_context(skip_packaging_update=True)
        # ... update logic ...
```

**Convention:** Name context flags descriptively: `skip_<action>`, `bypass_<check>`, `from_<source>`.

### 16.6 Custom Display Name with Search Support

When a model needs a richer display name (e.g., including a code or parent name), override both `_compute_display_name` and `_name_search`:

```python
class ProductTemplate(models.Model):
    _inherit = "product.template"

    product_code = fields.Char(string="Article Code")

    def _compute_display_name(self):
        for product in self:
            name = product.name or ""
            if product.product_code:
                name = "[%s] %s" % (product.product_code, name)
            product.display_name = name

    @api.model
    def _name_search(self, name, domain=None, operator="ilike", limit=None, order=None):
        domain = domain or []
        if name and operator == "ilike":
            domain = ["|", "|",
                ("name", operator, name),
                ("default_code", operator, name),
                ("product_code", operator, name),
            ] + domain
            return self._search(domain, limit=limit, order=order)
        return super()._name_search(name, domain=domain, operator=operator, limit=limit, order=order)
```

This ensures the custom code appears in dropdowns AND users can search by it.

### 16.7 Propagating Custom Fields Through Business Flows

When a custom field must travel from sale order → invoice (or similar chain), override the `_prepare_*_values` method:

```python
class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    custom_reference = fields.Char(string="Custom Reference")

    def _prepare_invoice_line(self, **optional_values):
        res = super()._prepare_invoice_line(**optional_values)
        if self.custom_reference:
            res["custom_reference"] = self.custom_reference
        return res
```

**Common propagation chains:**
- `sale.order.line._prepare_invoice_line()` → `account.move.line`
- `sale.order._prepare_invoice()` → `account.move`
- `purchase.order.line._prepare_stock_move_vals()` → `stock.move`
- `stock.move._prepare_account_move_vals()` → `account.move`

Always check if the target model also has the custom field defined.

### 16.8 New Lookup/Reference Models

When clients need custom categorization, create lightweight reference models:

```python
class ProductMaterial(models.Model):
    _name = "product.material"
    _description = "Product Material"

    name = fields.Char(string="Name", required=True, translate=True)
    code = fields.Char(string="Code")
    active = fields.Boolean(default=True)
```

**Always:**
- Add `_description` (used in logs and error messages).
- Add an `ir.model.access.csv` entry for at least user and manager groups.
- Add `active = fields.Boolean(default=True)` for archiving support.
- Create a simple tree+form view and a menu item so users can manage the records.

### 16.9 Security Group for Menu/Feature Gating

Create a base security module that defines groups used to show/hide menus and features:

```xml
<!-- security/groups.xml -->
<record id="group_advanced_user" model="res.groups">
    <field name="name">Advanced User</field>
    <field name="category_id" ref="base.module_category_hidden"/>
    <field name="implied_ids" eval="[(4, ref('base.group_user'))]"/>
</record>
```

```xml
<!-- security/menus.xml — hide menus from non-advanced users -->
<record id="account.menu_finance_configuration" model="ir.ui.menu">
    <field name="groups_id" eval="[(4, ref('group_advanced_user'))]"/>
</record>
```

This is the standard approach for restricting the Odoo backend without complex record rules — simply hide the menu items.

### 16.10 Studio-to-Code Migration Pattern

When converting Studio customizations (`x_studio_*` fields) to proper code, the migration has two phases:

**Pre-migrate (before ORM updates):**
```python
def migrate(cr, version):
    field_renames = [
        ("product.template", "x_studio_article_code", "product_code"),
        ("sale.order", "x_studio_custom_ref", "custom_reference"),
    ]
    for model, old_name, new_name in field_renames:
        # Mark field as 'base' so ORM doesn't try to remove it
        cr.execute(
            "UPDATE ir_model_fields SET state='base' WHERE name=%s AND model=%s",
            [old_name, model],
        )
        # Rename the database column
        table = model.replace(".", "_")
        cr.execute(
            "ALTER TABLE %s RENAME COLUMN %s TO %s" % (table, old_name, new_name)
        )
```

**Post-migrate (after ORM updates):**
```python
def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Fix views that still reference old field names
    views = env["ir.ui.view"].search([("arch_db", "like", "x_studio_article_code")])
    for view in views:
        new_arch = view.arch_db.replace("x_studio_article_code", "product_code")
        cr.execute("UPDATE ir_ui_view SET arch_db=%s WHERE id=%s", [new_arch, view.id])
```

**Key points:**
- In pre-migrate, use raw SQL — the ORM is not yet updated.
- Rename the `ir_model_fields` state to `'base'` before renaming, so the ORM recognizes it as a code-defined field.
- In post-migrate, fix view architectures that still reference the old `x_studio_*` names.
- Also check and fix: filters (`ir_filters`), actions (`ir_act_window`), email templates, and report templates.

### 16.11 View Activation After Migration

During major version migrations, inherited views may become inactive (their parent changed). Re-activate them in a post-migration script:

```python
def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    views_to_activate = [
        "my_module.view_sale_order_form_inherit_my_module",
        "my_module.view_product_template_form_inherit_my_module",
    ]
    for xmlid in views_to_activate:
        view = env.ref(xmlid, raise_if_not_found=False)
        if view and not view.active:
            view.active = True
```

### 16.12 Stored Field Recomputation After Migration

When a stored computed field's dependencies or logic changed during migration, trigger recomputation:

```python
def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env["sale.order"].search([("state", "=", "sale")])
    orders._compute_amount_total()  # recompute using the new logic
```

For large datasets, do this in batches to avoid memory issues:

```python
def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env["sale.order"].search([("state", "=", "sale")])
    batch_size = 1000
    for i in range(0, len(orders), batch_size):
        batch = orders[i:i + batch_size]
        batch._compute_amount_total()
        env.cr.commit()
```
