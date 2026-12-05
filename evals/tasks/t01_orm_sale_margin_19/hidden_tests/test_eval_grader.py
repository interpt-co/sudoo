from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError


@tagged("post_install", "-at_install")
class TestEvalSaleRebate19(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner_a = cls.env["res.partner"].create({"name": "Rebate Partner A"})
        cls.partner_b = cls.env["res.partner"].create({"name": "Rebate Partner B"})
        cls.product = cls.env["product.product"].create(
            {"name": "Rebate Product", "list_price": 200.0, "type": "consu"}
        )

    def test_01_batch_create_normalizes_rebate_code(self):
        orders = self.env["sale.order"].create(
            [
                {"partner_id": self.partner_a.id, "rebate_code": "  vip-2026  "},
                {"partner_id": self.partner_b.id, "rebate_code": False},
            ]
        )
        self.assertEqual(orders[0].rebate_code, "VIP-2026")
        self.assertFalse(orders[1].rebate_code)

    def test_02_rebate_computation(self):
        order = self.env["sale.order"].create(
            {
                "partner_id": self.partner_a.id,
                "order_line": [
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "product_uom_qty": 2.0,
                            "price_unit": 100.0,
                            "tax_ids": [(5, 0, 0)],
                            "rebate_rate": 10.0,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "product_uom_qty": 1.0,
                            "price_unit": 50.0,
                            "tax_ids": [(5, 0, 0)],
                            "rebate_rate": 20.0,
                        },
                    ),
                ],
            }
        )
        self.assertAlmostEqual(order.order_line[0].rebate_amount, 20.0, places=2)
        self.assertAlmostEqual(order.order_line[1].rebate_amount, 10.0, places=2)
        self.assertAlmostEqual(order.total_rebate_amount, 30.0, places=2)

    def test_03_invalid_rebate_rate_raises(self):
        order = self.env["sale.order"].create({"partner_id": self.partner_a.id})
        for bad_rate in (150.0, -5.0):
            raised = False
            try:
                with mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                    self.env["sale.order.line"].create(
                        {
                            "order_id": order.id,
                            "product_id": self.product.id,
                            "product_uom_qty": 1.0,
                            "price_unit": 100.0,
                            "rebate_rate": bad_rate,
                        }
                    )
            except (ValidationError, IntegrityError):
                raised = True
            self.assertTrue(raised, f"Expected ValidationError or IntegrityError for rebate_rate={bad_rate}")

    def test_04_read_group_summary(self):
        o1 = self.env["sale.order"].create(
            {
                "partner_id": self.partner_a.id,
                "order_line": [
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "product_uom_qty": 1.0,
                            "price_unit": 100.0,
                            "tax_ids": [(5, 0, 0)],
                            "rebate_rate": 15.0,
                        },
                    )
                ],
            }
        )
        o2 = self.env["sale.order"].create(
            {
                "partner_id": self.partner_b.id,
                "order_line": [
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "product_uom_qty": 2.0,
                            "price_unit": 100.0,
                            "tax_ids": [(5, 0, 0)],
                            "rebate_rate": 25.0,
                        },
                    )
                ],
            }
        )
        summary = self.env["sale.order"].get_rebate_summary_by_partner(domain=[("id", "in", (o1 | o2).ids)])
        self.assertIsInstance(summary, dict)
        self.assertAlmostEqual(summary.get(self.partner_a.id, 0.0), 15.0, places=2)
        self.assertAlmostEqual(summary.get(self.partner_b.id, 0.0), 50.0, places=2)
