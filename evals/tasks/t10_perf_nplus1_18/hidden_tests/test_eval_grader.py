from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalPerfAudit18(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.product = cls.env["product.product"].create({"name": "Perf Widget", "list_price": 10.0, "type": "consu"})
        cls.partners = cls.env["res.partner"].create([{"name": f"Perf Partner {i}"} for i in range(15)])
        order_vals = []
        for i in range(24):
            p = cls.partners[i % len(cls.partners)]
            order_vals.append(
                {
                    "partner_id": p.id,
                    "order_line": [
                        (0, 0, {"product_id": cls.product.id, "product_uom_qty": 2.0, "price_unit": 10.0}),
                        (0, 0, {"product_id": cls.product.id, "product_uom_qty": 3.0, "price_unit": 10.0}),
                    ],
                }
            )
        cls.orders = cls.env["sale.order"].create(order_vals)

    def test_01_partner_order_count_o1_queries(self):
        self.env.invalidate_all()
        orders = self.env["sale.order"].browse(self.orders.ids)
        with self.assertQueryCount(6):
            counts = {o.id: o.partner_order_count for o in orders}
        self.assertGreaterEqual(counts[self.orders[0].id], 1)
        # First partner has orders 0 and 15 -> at least 2
        self.assertEqual(counts[self.orders[0].id], 2)

    def test_02_compute_partner_order_stats_o1_queries(self):
        self.env.invalidate_all()
        orders = self.env["sale.order"].browse(self.orders.ids)
        with self.assertQueryCount(8):
            stats = orders.compute_partner_order_stats()
        self.assertEqual(len(stats), 24)
        sample = stats[self.orders[0].id]
        self.assertEqual(sample["partner_name"], self.partners[0].name)
        self.assertEqual(sample["line_count"], 2)
        self.assertAlmostEqual(sample["total_qty"], 5.0, places=2)

    def test_03_get_visible_partner_totals_respects_multicompany(self):
        company_b = self.env["res.company"].create({"name": "Perf Isolated Co B"})
        secret_partner = self.env["res.partner"].create({"name": "Secret Co B Partner"})
        self.env["sale.order"].create(
            {
                "partner_id": secret_partner.id,
                "company_id": company_b.id,
                "order_line": [(0, 0, {"product_id": self.product.id, "product_uom_qty": 1.0, "price_unit": 999.0})],
            }
        )
        sales_grp = self.env.ref("sales_team.group_sale_salesman_all_leads")
        user_a = self.env["res.users"].create(
            {
                "name": "Perf Sales User A",
                "login": "perf_sales_a",
                "company_id": self.env.company.id,
                "company_ids": [(6, 0, [self.env.company.id])],
                "groups_id": [(6, 0, [sales_grp.id])],
            }
        )
        totals = self.env["sale.order"].with_user(user_a).get_visible_partner_totals()
        self.assertNotIn(secret_partner.id, totals, "sudo() leak exposed Company B sale order!")
        self.assertIn(self.partners[0].id, totals)
