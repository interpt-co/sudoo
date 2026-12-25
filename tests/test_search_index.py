"""What the optional search index (sudoo.rag) reads from the Odoo source. Runs without the packages of sudoo[rag]."""

from sudoo.intelligence.snapshot import SnapshotBuilder
from sudoo.rag.chunker import OdooChunker


def test_a_search_in_one_module_finds_its_models_and_screens(tmp_path):
    """Two modules use the same short id for a screen, and one of them extends a model of the other."""
    for module, code in (("delivery", "_inherit = 'sale.order'"), ("sale", "_name = 'sale.order'")):
        addon = tmp_path / "addons" / module
        (addon / "models").mkdir(parents=True)
        (addon / "views").mkdir()
        (addon / "__manifest__.py").write_text(f"{{'name': '{module}', 'depends': ['base']}}")
        (addon / "models" / "order.py").write_text(
            f"from odoo import fields, models\n\nclass Order(models.Model):\n    {code}\n    {module} = fields.Char()\n"
        )
        (addon / "views" / "order_views.xml").write_text(
            '<odoo><record id="order_form" model="ir.ui.view"><field name="model">sale.order</field>'
            '<field name="arch" type="xml"><form><field name="partner_id"/></form></field></record></odoo>'
        )
    chunks = OdooChunker("18.0").chunk_version_snapshot(SnapshotBuilder().build(tmp_path, "18.0"))
    screens = {(chunk.module, chunk.name, chunk.id) for chunk in chunks if chunk.chunk_type == "view_structure"}
    assert screens == {
        ("sale", "sale.order_form", "sale__sale_order__view_structure__sale_order_form"),
        ("delivery", "delivery.order_form", "delivery__sale_order__view_structure__delivery_order_form"),
    }
    assert [chunk.module for chunk in chunks if chunk.chunk_type == "model_snapshot"] == ["sale"]
