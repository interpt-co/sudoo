from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalWarrantyClaims18(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create({"name": "Warranty Customer", "email": "warranty@example.com"})

    def test_01_cron_exists_and_escalates_overdue(self):
        cron = self.env.ref("eval_warranty_claims.ir_cron_escalate_claims")
        self.assertEqual(cron.model_id.model, "eval.warranty.claim")
        past = fields.Date.today() - timedelta(days=3)
        future = fields.Date.today() + timedelta(days=5)
        c_old = self.env["eval.warranty.claim"].create(
            {"name": "CLM-OLD", "partner_id": self.partner.id, "deadline": past}
        )
        c_new = self.env["eval.warranty.claim"].create(
            {"name": "CLM-NEW", "partner_id": self.partner.id, "deadline": future}
        )
        escalated = self.env["eval.warranty.claim"]._cron_escalate_overdue()
        self.assertGreaterEqual(escalated, 1)
        self.assertEqual(c_old.state, "escalated")
        self.assertEqual(c_new.state, "open")

    def test_02_mail_template_renders(self):
        tmpl = self.env.ref("eval_warranty_claims.mail_template_claim_escalated")
        self.assertEqual(tmpl.model_id.model, "eval.warranty.claim")
        claim = self.env["eval.warranty.claim"].create(
            {"name": "CLM-MAIL", "partner_id": self.partner.id, "deadline": fields.Date.today()}
        )
        rendered = tmpl._render_field("body_html", [claim.id])
        self.assertIn(claim.id, rendered)
        self.assertTrue(rendered[claim.id])

    def test_03_qweb_report_renders_html(self):
        report = self.env.ref("eval_warranty_claims.action_report_warranty_claim")
        self.assertEqual(report.model, "eval.warranty.claim")
        claim = self.env["eval.warranty.claim"].create(
            {"name": "CLM-PDF-99", "partner_id": self.partner.id, "deadline": fields.Date.today()}
        )
        html, _ = self.env["ir.actions.report"]._render_qweb_html(report.report_name, [claim.id])
        text = html.decode("utf-8", errors="replace")
        self.assertIn("CLM-PDF-99", text)
        self.assertIn("Warranty Customer", text)

    def test_04_chatter_inheritance(self):
        claim = self.env["eval.warranty.claim"].create(
            {"name": "CLM-CHAT", "partner_id": self.partner.id, "deadline": fields.Date.today()}
        )
        msg = claim.message_post(body="Reviewed by QA")
        self.assertTrue(msg)
