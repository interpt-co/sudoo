from lxml import etree
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalSaleApproval20(TransactionCase):
    def test_01_view_inherits_cleanly_in_20(self):
        arch = self.env["sale.order"].get_view(view_type="form")["arch"]
        root = etree.fromstring(arch.encode("utf-8"))
        self.assertTrue(root.xpath("//header//button[@name='action_request_approval']"))
        self.assertTrue(root.xpath("//header//button[@name='action_approve_order']"))
        self.assertTrue(root.xpath("//field[@name='approval_state']"))
        self.assertTrue(root.xpath("//field[@name='approval_note']"))
        self.assertTrue(root.xpath("//field[@name='order_line']//list//field[@name='uom_summary']"))

    def test_02_approval_workflow_methods(self):
        partner = self.env["res.partner"].create({"name": "Approval Partner"})
        order = self.env["sale.order"].create({"partner_id": partner.id})
        self.assertEqual(order.approval_state, "none")
        order.action_request_approval()
        self.assertEqual(order.approval_state, "pending")
        order.action_approve_order()
        self.assertEqual(order.approval_state, "approved")

    def test_03_uom_summary_computed(self):
        partner = self.env["res.partner"].create({"name": "UoM Partner"})
        product = self.env["product.product"].create({"name": "UoM Item", "list_price": 15.0, "type": "consu"})
        order = self.env["sale.order"].create(
            {
                "partner_id": partner.id,
                "order_line": [
                    (
                        0,
                        0,
                        {"product_id": product.id, "product_uom_qty": 3.0, "price_unit": 15.0, "tax_ids": [(5, 0, 0)]},
                    )
                ],
            }
        )
        summary = order.order_line[0].uom_summary or ""
        self.assertIn("3", summary)
        self.assertIn("0 taxes", summary)
