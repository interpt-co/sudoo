"""The change lists between Odoo versions say what is true."""

from sudoo.knowledge.loader import KnowledgeLoader


def test_curated_yaml_knowledge_base_is_factually_accurate():
    kb = KnowledgeLoader()

    c17 = kb.load("16.0", "17.0")
    assert all(r.old != "detailed_type" for r in c17.field_renames)
    assert all(r.old != "type" or r.model != "account.move" for r in c17.field_renames)
    assert any(
        r.model == "stock.move" and r.old == "reserved_availability" and r.new == "quantity" for r in c17.field_renames
    )
    assert any(vc.old == "attrs" for vc in c17.view_changes)

    c18 = kb.load("17.0", "18.0")
    assert all(rem.field != "payment_term_id" for rem in c18.field_removals)
    assert any(
        r.model == "product.template" and r.old == "detailed_type" and r.new == "type" for r in c18.field_renames
    )
    assert any(vc.old == "<tree>" and vc.new == "<list>" for vc in c18.view_changes)

    c19 = kb.load("18.0", "19.0")
    assert any(
        r.model == "sale.order.line" and r.old == "product_uom" and r.new == "product_uom_id" for r in c19.field_renames
    )
    assert any(r.model == "sale.order.line" and r.old == "tax_id" and r.new == "tax_ids" for r in c19.field_renames)
    assert any(rem.model == "sale.order.line" and rem.field == "product_packaging_id" for rem in c19.field_removals)
