"""Tests for sudoo.intelligence.call_graph."""

from __future__ import annotations

import textwrap

from sudoo.intelligence.call_graph import CallGraphAnalyzer


def test_basic_function_calls(tmp_path):
    code = textwrap.dedent("""\
        from odoo import models, api

        class AccountMove(models.Model):
            _name = 'account.move'

            def action_post(self):
                self._check_balanced()
                self.line_ids._compute_amount()

            def _check_balanced(self):
                pass
    """)
    (tmp_path / "models.py").write_text(code)
    analyzer = CallGraphAnalyzer()
    data = analyzer.analyze_file(tmp_path / "models.py")
    assert "action_post" in data.calls
    assert "_check_balanced" in data.calls["action_post"]


def test_orm_env_calls(tmp_path):
    code = textwrap.dedent("""\
        from odoo import models

        class AccountMove(models.Model):
            _name = 'account.move'

            def action_post(self):
                partner = self.env['res.partner'].search([])
                self.env['account.payment'].create({'amount': 100})
    """)
    (tmp_path / "models.py").write_text(code)
    analyzer = CallGraphAnalyzer()
    data = analyzer.analyze_file(tmp_path / "models.py")
    assert "res.partner" in str(data.orm_calls.get("action_post", []))
    assert "account.payment" in str(data.orm_calls.get("action_post", []))


def test_called_by_reverse_index(tmp_path):
    code = textwrap.dedent("""\
        from odoo import models

        class AccountMove(models.Model):
            _name = 'account.move'

            def action_post(self):
                self._validate()

            def action_draft(self):
                self._validate()

            def _validate(self):
                pass
    """)
    (tmp_path / "models.py").write_text(code)
    analyzer = CallGraphAnalyzer()
    data = analyzer.analyze_file(tmp_path / "models.py")
    assert "action_post" in data.called_by.get("_validate", [])
    assert "action_draft" in data.called_by.get("_validate", [])
