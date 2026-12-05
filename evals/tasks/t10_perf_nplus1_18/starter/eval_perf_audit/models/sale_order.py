from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    partner_order_count = fields.Integer(compute="_compute_partner_order_count")

    @api.depends("partner_id")
    def _compute_partner_order_count(self):
        # BUG: N+1 query inside loop!
        for order in self:
            if order.partner_id:
                order.partner_order_count = self.env["sale.order"].search_count(
                    [("partner_id", "=", order.partner_id.id)]
                )
            else:
                order.partner_order_count = 0

    def compute_partner_order_stats(self):
        # BUG: N+1 queries inside loop!
        result = {}
        for order in self:
            lines = self.env["sale.order.line"].search([("order_id", "=", order.id)])
            result[order.id] = {
                "partner_name": order.partner_id.name,
                "line_count": len(lines),
                "total_qty": sum(lines.mapped("product_uom_qty")),
            }
        return result

    def get_visible_partner_totals(self):
        # BUG: .sudo() leaks cross-company / restricted orders!
        orders = self.env["sale.order"].sudo().search([])
        totals = {}
        for order in orders:
            pid = order.partner_id.id
            totals[pid] = totals.get(pid, 0.0) + order.amount_total
        return totals
