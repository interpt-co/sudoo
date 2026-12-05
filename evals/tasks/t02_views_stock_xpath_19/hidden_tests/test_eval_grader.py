from lxml import etree
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalStockInspectionViews19(TransactionCase):
    def test_01_picking_form_view_renders_with_custom_fields(self):
        view_info = self.env["stock.picking"].get_view(view_type="form")
        arch = view_info["arch"]
        root = etree.fromstring(arch.encode("utf-8"))
        self.assertTrue(root.xpath("//field[@name='inspection_required']"))
        self.assertTrue(root.xpath("//field[@name='inspection_note']"))
        self.assertTrue(root.xpath("//field[@name='move_ids']//field[@name='qc_status']"))

    def test_02_inspection_views_render(self):
        Inspection = self.env["stock.inspection"]
        for vtype in ("list", "kanban", "form", "search"):
            v = Inspection.get_view(view_type=vtype)
            self.assertTrue(v.get("arch"), f"Missing arch for view_type={vtype}")

    def test_03_inspection_action_uses_list_mode(self):
        actions = self.env["ir.actions.act_window"].search([("res_model", "=", "stock.inspection")])
        self.assertTrue(actions, "Expected ir.actions.act_window for stock.inspection")
        modes = [m.strip() for m in (actions[0].view_mode or "").split(",")]
        self.assertIn("list", modes)
        self.assertNotIn("tree", modes)

    def test_04_model_crud_and_security(self):
        picking_type = self.env["stock.picking.type"].search([], limit=1)
        picking = self.env["stock.picking"].create(
            {
                "picking_type_id": picking_type.id,
                "location_id": picking_type.default_location_src_id.id or self.env.ref("stock.stock_location_stock").id,
                "location_dest_id": picking_type.default_location_dest_id.id
                or self.env.ref("stock.stock_location_customers").id,
                "inspection_required": True,
                "inspection_note": "Check seals",
            }
        )
        insp = self.env["stock.inspection"].create({"name": "QC-001", "picking_id": picking.id, "state": "passed"})
        self.assertEqual(insp.state, "passed")
