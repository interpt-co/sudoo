from odoo import api, fields, models
from odoo.exceptions import ValidationError


class EvalSubscription(models.Model):
    _name = "eval.subscription"
    _description = "Eval Subscription"

    name = fields.Char(required=True)
    partner_id = fields.Many2one("res.partner", required=True)
    plan_type = fields.Selection(
        [("starter", "Starter"), ("pro", "Pro"), ("enterprise", "Enterprise")],
        default="starter",
        required=True,
    )
    monthly_price = fields.Float(default=29.0, required=True)
    annual_total = fields.Float(compute="_compute_annual_total", store=True)

    @api.depends("monthly_price")
    def _compute_annual_total(self):
        for rec in self:
            rec.annual_total = rec.monthly_price * 12.0

    @api.onchange("plan_type")
    def _onchange_plan_type(self):
        prices = {"starter": 29.0, "pro": 99.0, "enterprise": 299.0}
        if self.plan_type in prices:
            self.monthly_price = prices[self.plan_type]

    @api.constrains("monthly_price")
    def _check_monthly_price(self):
        for rec in self:
            if rec.monthly_price < 0:
                raise ValidationError("Monthly price must be non-negative.")
