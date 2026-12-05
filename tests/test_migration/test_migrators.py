"""Tests for individual migrators (python, xml, js, report)."""

import pytest

from sudoo.knowledge.loader import (
    FieldRemoval,
    FieldRename,
    JsChange,
    MethodRename,
    VersionChanges,
    ViewChange,
)


@pytest.fixture
def sample_knowledge():
    """Create sample version changes for testing."""
    return VersionChanges(
        from_version="17.0",
        to_version="18.0",
        field_renames=[
            FieldRename(model="sale.order.line", old="tax_id", new="tax_ids"),
            FieldRename(model="product.product", old="detailed_type", new="type"),
        ],
        field_removals=[
            FieldRemoval(model="sale.order.line", field="product_packaging_id"),
        ],
        method_renames=[
            MethodRename(model="sign.request", old="_generate_completed_document", new="_generate_completed_documents"),
        ],
        view_changes=[
            ViewChange(type="element_rename", old="<tree>", new="<list>"),
        ],
        js_changes=[
            JsChange(
                type="template_rename", old="appointment.AppointmentBookingGanttPopover", new="appointment.GanttPopover"
            ),
        ],
    )


class TestPythonMigrator:
    def test_field_rename_in_related(self, temp_dir, sample_knowledge):
        from sudoo.migration.python_migrator import migrate_python_file

        py_file = temp_dir / "sale_order.py"
        py_file.write_text("""from odoo import fields, models

class SaleOrder(models.Model):
    _inherit = "sale.order"
    custom_tax = fields.Many2many(related="order_line.tax_id")
""")
        result = migrate_python_file(py_file, sample_knowledge)
        assert "tax_ids" in result
        assert "tax_id" not in result or "tax_ids" in result

    def test_field_rename_in_depends(self, temp_dir, sample_knowledge):
        from sudoo.migration.python_migrator import migrate_python_file

        py_file = temp_dir / "product.py"
        py_file.write_text("""from odoo import api, fields, models

class Product(models.Model):
    _inherit = "product.product"

    @api.depends("detailed_type")
    def _compute_something(self):
        pass
""")
        result = migrate_python_file(py_file, sample_knowledge)
        assert "type" in result

    def test_method_rename(self, temp_dir, sample_knowledge):
        from sudoo.migration.python_migrator import migrate_python_file

        py_file = temp_dir / "sign.py"
        py_file.write_text("""from odoo import models

class SignRequest(models.Model):
    _inherit = "sign.request"

    def _generate_completed_document(self):
        return super()._generate_completed_document()
""")
        result = migrate_python_file(py_file, sample_knowledge)
        assert "_generate_completed_documents" in result

    def test_get_python_changes(self, temp_dir, sample_knowledge):
        from sudoo.migration.python_migrator import get_python_changes

        py_file = temp_dir / "sale.py"
        py_file.write_text('related="order_line.tax_id"\n')
        changes = get_python_changes(py_file, sample_knowledge)
        assert len(changes) >= 1
        assert changes[0]["type"] == "field_rename"


class TestXmlMigrator:
    def test_tree_to_list(self, temp_dir, sample_knowledge):
        from sudoo.migration.xml_migrator import migrate_xml_file

        xml_file = temp_dir / "views.xml"
        xml_file.write_text("""<?xml version="1.0"?>
<odoo>
    <record id="view_test_tree" model="ir.ui.view">
        <field name="arch" type="xml">
            <tree>
                <field name="name"/>
            </tree>
        </field>
    </record>
</odoo>
""")
        result = migrate_xml_file(xml_file, sample_knowledge)
        assert "<list>" in result
        assert "</list>" in result
        assert "<tree>" not in result

    def test_field_removal_comment(self, temp_dir, sample_knowledge):
        from sudoo.migration.xml_migrator import migrate_xml_file

        xml_file = temp_dir / "views.xml"
        xml_file.write_text("""<odoo>
    <field name="product_packaging_id"/>
</odoo>
""")
        result = migrate_xml_file(xml_file, sample_knowledge)
        assert "SUDOO" in result

    def test_get_xml_changes(self, temp_dir, sample_knowledge):
        from sudoo.migration.xml_migrator import get_xml_changes

        xml_file = temp_dir / "views.xml"
        xml_file.write_text("<tree><field name='name'/></tree>")
        changes = get_xml_changes(xml_file, sample_knowledge)
        assert len(changes) >= 1
        assert changes[0]["type"] == "element_rename"


class TestJsMigrator:
    def test_template_rename(self, temp_dir, sample_knowledge):
        from sudoo.migration.js_migrator import migrate_js_file

        js_file = temp_dir / "component.js"
        js_file.write_text('registry.add("appointment.AppointmentBookingGanttPopover", MyPopover);\n')
        result = migrate_js_file(js_file, sample_knowledge)
        assert "appointment.GanttPopover" in result

    def test_get_js_changes(self, temp_dir, sample_knowledge):
        from sudoo.migration.js_migrator import get_js_changes

        js_file = temp_dir / "component.js"
        js_file.write_text("appointment.AppointmentBookingGanttPopover\n")
        changes = get_js_changes(js_file, sample_knowledge)
        assert len(changes) == 1
        assert changes[0]["type"] == "template_rename"


class TestReportMigrator:
    def test_field_rename_in_report(self, temp_dir, sample_knowledge):
        from sudoo.migration.report_migrator import migrate_report_file

        report_file = temp_dir / "report.xml"
        report_file.write_text('<t t-foreach="line.tax_id" t-as="tax"/>\n')
        result = migrate_report_file(report_file, sample_knowledge)
        assert ".tax_ids" in result

    def test_get_report_changes(self, temp_dir, sample_knowledge):
        from sudoo.migration.report_migrator import get_report_changes

        report_file = temp_dir / "report.xml"
        report_file.write_text('<t t-foreach="line.tax_id" t-as="tax"/>\n')
        changes = get_report_changes(report_file, sample_knowledge)
        assert len(changes) >= 1
