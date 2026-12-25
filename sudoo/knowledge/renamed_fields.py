"""Fields that Odoo renamed or removed, with what to use instead.

A plain comparison with the snapshot says that a field is gone. This table says what to do about it,
and it holds for every Odoo of that version, also when the snapshot does not know the model.
"""

from __future__ import annotations

_GROUPS_ID_MODELS = (
    "ir.ui.menu",
    "ir.ui.view",
    "ir.actions.act_window",
    "ir.actions.server",
    "ir.actions.report",
    "ir.cron",
    "res.users",
    "website.page",
)

# (model, field): (first version without it, what to do)
_RENAMED: dict[tuple[str, str], tuple[float, str]] = {
    ("sale.order.line", "tax_id"): (19.0, "Renamed to `tax_ids` in Odoo 19.0."),
    ("sale.order.line", "product_uom"): (19.0, "Renamed to `product_uom_id` in Odoo 19.0."),
    ("sale.order.line", "product_packaging_id"): (19.0, "Removed in Odoo 19.0 (unified into UoM)."),
    ("stock.picking", "move_ids_without_package"): (19.0, "Removed in Odoo 19.0; use `move_ids`."),
    ("res.groups", "category_id"): (
        19.0,
        "Removed in Odoo 19.0. Define a `res.groups.privilege` record (with `category_id`) and point to it with "
        '`<field name="privilege_id" ref="..."/>` on `res.groups`.',
    ),
    ("res.groups", "users"): (19.0, "Renamed to `user_ids` in Odoo 19.0."),
    ("ir.cron", "numbercall"): (18.0, "Removed in Odoo 18.0. Delete this line, a scheduled action now always repeats."),
    ("ir.cron", "doall"): (18.0, "Removed in Odoo 18.0. Delete this line."),
    ("product.template", "detailed_type"): (
        18.0,
        "Merged into `type` ('consu', 'service', 'combo') + `is_storable` in Odoo 18.0.",
    ),
    **{(model, "groups_id"): (19.0, "Renamed to `group_ids` in Odoo 19.0.") for model in _GROUPS_ID_MODELS},
}

RENAMED_NAMES = frozenset(field for _, field in _RENAMED)


def renamed_field_hint(model: str, field: str, vnum: float) -> str:
    """What to use instead of a field that this Odoo version no longer has, or ""."""
    since, hint = _RENAMED.get((model, field), (float("inf"), ""))
    return hint if vnum >= since else ""
