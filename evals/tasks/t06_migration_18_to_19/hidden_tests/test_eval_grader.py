from lxml import etree
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalSaleLegacyMigration19(TransactionCase):
    def test_01_migrated_column_preserved_and_null_backfilled(self):
        so1 = self.env["sale.order"].search([("name", "=", "SO-MIG-1")], limit=1)
        so2 = self.env["sale.order"].search([("name", "=", "SO-MIG-2")], limit=1)
        self.assertEqual(so1.x_tracking_code, "OLD-123")
        self.assertEqual(so2.x_tracking_code, "MIGRATED")

    def test_02_views_render_cleanly_in_19(self):
        so_arch = self.env["sale.order"].get_view(view_type="form")["arch"]
        root_so = etree.fromstring(so_arch.encode("utf-8"))
        self.assertTrue(root_so.xpath("//field[@name='x_tracking_code']"))
        self.assertTrue(root_so.xpath("//field[@name='x_tax_count']"))

        pk_arch = self.env["stock.picking"].get_view(view_type="form")["arch"]
        root_pk = etree.fromstring(pk_arch.encode("utf-8"))
        self.assertTrue(root_pk.xpath("//field[@name='move_ids']//field[@name='x_legacy_ref']"))

    def test_03_sale_line_computed_fields_work(self):
        partner = self.env["res.partner"].create({"name": "Post-Mig Partner"})
        product = self.env["product.product"].create({"name": "Post-Mig Prod", "list_price": 50.0, "type": "consu"})
        order = self.env["sale.order"].create(
            {
                "partner_id": partner.id,
                "order_line": [(0, 0, {"product_id": product.id, "product_uom_qty": 1.0, "price_unit": 50.0})],
            }
        )
        line = order.order_line[0]
        self.assertEqual(line.x_tax_count, len(line.tax_ids))
        self.assertEqual(line.x_uom_label, line.product_uom_id.name)
