from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    x_legacy_code = fields.Char(string="Legacy Tracking Code")
    x_priority_flag = fields.Boolean(string="Priority Flag", default=False)

    _sql_constraints = [
        ("x_legacy_code_not_empty", "CHECK(length(trim(x_legacy_code)) > 0)", "Tracking code cannot be empty."),
    ]

    def _cron_audit_legacy_orders(self):
        return self.search_count([("x_priority_flag", "=", True)])


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    x_tax_count = fields.Integer(compute="_compute_x_tax_count", store=True)
    x_uom_label = fields.Char(compute="_compute_x_uom_label")

    @api.depends("tax_id")
    def _compute_x_tax_count(self):
        for line in self:
            line.x_tax_count = len(line.tax_id)

    @api.depends("product_uom")
    def _compute_x_uom_label(self):
        for line in self:
            line.x_uom_label = line.product_uom.name or ""


class StockMove(models.Model):
    _inherit = "stock.move"

    x_legacy_ref = fields.Char(string="Legacy Ref")


class EvalLegacyLog(models.Model):
    _name = "eval.legacy.log"
    _description = "Legacy Audit Log"

    name = fields.Char(required=True)
    order_id = fields.Many2one("sale.order")
