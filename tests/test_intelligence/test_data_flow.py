"""Tests for sudoo.intelligence.data_flow."""

from __future__ import annotations

import textwrap

from sudoo.intelligence.data_flow import DataFlowAnalyzer


def test_compute_chain(tmp_path):
    code = textwrap.dedent("""\
        from odoo import models, fields, api

        class AccountMove(models.Model):
            _name = 'account.move'

            amount_untaxed = fields.Monetary(compute='_compute_amount', store=True)
            amount_tax = fields.Monetary(compute='_compute_amount', store=True)
            amount_total = fields.Monetary(compute='_compute_amount', store=True)

            @api.depends('line_ids.price_subtotal', 'line_ids.tax_amount')
            def _compute_amount(self):
                for move in self:
                    move.amount_untaxed = sum(move.line_ids.mapped('price_subtotal'))
    """)
    (tmp_path / "models.py").write_text(code)
    analyzer = DataFlowAnalyzer()
    data = analyzer.analyze_file(tmp_path / "models.py")
    assert "amount_total" in data.compute_chains
    assert data.compute_chains["amount_total"].compute_method == "_compute_amount"
    assert data.compute_chains["amount_total"].stored is True
    assert "line_ids.price_subtotal" in data.compute_chains["amount_total"].depends


def test_onchange_triggers(tmp_path):
    code = textwrap.dedent("""\
        from odoo import models, fields, api

        class AccountMove(models.Model):
            _name = 'account.move'

            partner_id = fields.Many2one('res.partner')
            payment_term_id = fields.Many2one('account.payment.term')

            @api.onchange('partner_id')
            def _onchange_partner(self):
                self.payment_term_id = self.partner_id.property_payment_term_id
    """)
    (tmp_path / "models.py").write_text(code)
    analyzer = DataFlowAnalyzer()
    data = analyzer.analyze_file(tmp_path / "models.py")
    assert "partner_id" in data.onchange_triggers
    assert "_onchange_partner" in data.onchange_triggers["partner_id"]


def test_field_writes(tmp_path):
    code = textwrap.dedent("""\
        from odoo import models, fields

        class AccountMove(models.Model):
            _name = 'account.move'

            state = fields.Selection([('draft', 'Draft'), ('posted', 'Posted')])

            def action_post(self):
                self.state = 'posted'

            def action_draft(self):
                self.state = 'draft'
    """)
    (tmp_path / "models.py").write_text(code)
    analyzer = DataFlowAnalyzer()
    data = analyzer.analyze_file(tmp_path / "models.py")
    assert "state" in data.field_writes
    assert "action_post" in data.field_writes["state"]
    assert "action_draft" in data.field_writes["state"]
