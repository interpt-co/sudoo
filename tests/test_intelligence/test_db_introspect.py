"""Tests for database introspection module."""

from sudoo.intelligence.db_introspect import (
    StudioCustomizations,
    StudioFieldDef,
    StudioViewDef,
    parse_domain_expression,
    parse_python_code_refs,
    parse_template_field_refs,
    parse_view_xpaths,
)

# ---------------------------------------------------------------------------
# parse_domain_expression
# ---------------------------------------------------------------------------


class TestParseDomainExpression:
    def test_simple_domain(self):
        leaves = parse_domain_expression("[('state', '=', 'draft')]")
        assert len(leaves) == 1
        assert leaves[0] == ("state", "=", "draft")

    def test_multi_condition_domain(self):
        leaves = parse_domain_expression("[('state', '=', 'draft'), ('partner_id', '!=', False)]")
        assert len(leaves) == 2
        assert leaves[0] == ("state", "=", "draft")
        assert leaves[1] == ("partner_id", "!=", False)

    def test_domain_with_operators(self):
        leaves = parse_domain_expression("['|', ('state', '=', 'draft'), ('state', '=', 'sent')]")
        # '|' is a string operator, not a tuple — should be filtered
        assert len(leaves) == 2
        assert leaves[0] == ("state", "=", "draft")
        assert leaves[1] == ("state", "=", "sent")

    def test_domain_with_dotted_field(self):
        leaves = parse_domain_expression("[('partner_id.country_id.code', '=', 'US')]")
        assert len(leaves) == 1
        assert leaves[0] == ("partner_id.country_id.code", "=", "US")

    def test_empty_domain(self):
        assert parse_domain_expression("") == []
        assert parse_domain_expression("[]") == []

    def test_invalid_domain(self):
        assert parse_domain_expression("not a domain") == []
        assert parse_domain_expression("{invalid}") == []

    def test_none_domain(self):
        assert parse_domain_expression(None) == []

    def test_whitespace_domain(self):
        assert parse_domain_expression("   ") == []

    def test_domain_with_in_operator(self):
        leaves = parse_domain_expression("[('state', 'in', ['draft', 'sent'])]")
        assert len(leaves) == 1
        assert leaves[0][0] == "state"
        assert leaves[0][1] == "in"

    def test_domain_with_ampersand(self):
        leaves = parse_domain_expression("['&', ('active', '=', True), ('state', '=', 'done')]")
        assert len(leaves) == 2


# ---------------------------------------------------------------------------
# parse_view_xpaths
# ---------------------------------------------------------------------------


class TestParseViewXpaths:
    def test_simple_xpath(self):
        arch = """
        <data>
            <xpath expr="//field[@name='partner_id']" position="after">
                <field name="x_studio_custom"/>
            </xpath>
        </data>
        """
        xpaths, fields, positions = parse_view_xpaths(arch)
        assert "//field[@name='partner_id']" in xpaths
        assert "x_studio_custom" in fields
        assert "partner_id" in fields
        assert len(positions) == 1
        assert positions[0] == ("//field[@name='partner_id']", "after")

    def test_multiple_xpaths(self):
        arch = """
        <data>
            <xpath expr="//field[@name='name']" position="before">
                <field name="x_field1"/>
            </xpath>
            <xpath expr="//group[@name='main']" position="inside">
                <field name="x_field2"/>
            </xpath>
        </data>
        """
        xpaths, fields, positions = parse_view_xpaths(arch)
        assert len(xpaths) == 2
        assert "x_field1" in fields
        assert "x_field2" in fields

    def test_no_xpaths(self):
        arch = '<form><field name="name"/></form>'
        xpaths, fields, positions = parse_view_xpaths(arch)
        assert xpaths == []
        assert "name" in fields
        assert positions == []

    def test_empty_arch(self):
        xpaths, fields, positions = parse_view_xpaths("")
        assert xpaths == []
        assert fields == []
        assert positions == []

    def test_invalid_xml(self):
        xpaths, fields, positions = parse_view_xpaths("<not valid xml>>")
        assert xpaths == []

    def test_field_refs_in_xpath_expr(self):
        """Field names referenced in xpath expressions should be extracted."""
        arch = """
        <data>
            <xpath expr="//field[@name='amount_total']" position="replace">
                <field name="x_new_total"/>
            </xpath>
        </data>
        """
        xpaths, fields, positions = parse_view_xpaths(arch)
        assert "amount_total" in fields
        assert "x_new_total" in fields


# ---------------------------------------------------------------------------
# parse_python_code_refs
# ---------------------------------------------------------------------------


class TestParsePythonCodeRefs:
    def test_field_references(self):
        code = """
record.write({'state': 'done'})
value = record.amount_total
name = record.partner_id.name
"""
        fields, methods, envs = parse_python_code_refs(code)
        assert "amount_total" in fields
        assert "partner_id" in fields

    def test_method_calls(self):
        code = """
record.action_confirm()
record.write({'state': 'done'})
record.message_post(body='Hello')
"""
        fields, methods, envs = parse_python_code_refs(code)
        assert "action_confirm" in methods
        assert "write" in methods
        assert "message_post" in methods

    def test_env_references(self):
        code = """
partner = self.env['res.partner'].browse(1)
order = env['sale.order'].search([])
"""
        fields, methods, envs = parse_python_code_refs(code)
        assert "res.partner" in envs
        assert "sale.order" in envs

    def test_self_field_refs(self):
        code = """
self.name = 'test'
self.partner_id = partner
"""
        fields, methods, envs = parse_python_code_refs(code)
        assert "name" in fields
        assert "partner_id" in fields

    def test_empty_code(self):
        fields, methods, envs = parse_python_code_refs("")
        assert fields == []
        assert methods == []
        assert envs == []

    def test_none_code(self):
        fields, methods, envs = parse_python_code_refs(None)
        assert fields == []

    def test_invalid_python(self):
        """Fallback to regex when code doesn't parse."""
        code = "record.field_name = value\nrecord.method_call()\nenv['my.model']"
        fields, methods, envs = parse_python_code_refs(code)
        # Regex fallback should still find references
        assert "field_name" in fields or "method_call" in methods

    def test_private_attrs_excluded(self):
        """Private attributes (starting with _) should not be in field refs."""
        code = "record._compute_amount()"
        fields, methods, envs = parse_python_code_refs(code)
        # _compute_amount starts with _, should not be in fields
        assert "_compute_amount" not in fields

    def test_rec_variable(self):
        code = "rec.amount_total"
        fields, methods, envs = parse_python_code_refs(code)
        assert "amount_total" in fields


# ---------------------------------------------------------------------------
# parse_template_field_refs
# ---------------------------------------------------------------------------


class TestParseTemplateFieldRefs:
    def test_double_brace_pattern(self):
        body = "Dear {{object.partner_id.name}}, your order {{object.name}} is ready."
        refs = parse_template_field_refs(body)
        assert "partner_id.name" in refs
        assert "name" in refs

    def test_dollar_brace_pattern(self):
        body = "Amount: ${object.amount_total}"
        refs = parse_template_field_refs(body)
        assert "amount_total" in refs

    def test_qweb_pattern(self):
        body = '<span t-field="object.partner_id"/><span t-esc="object.name"/>'
        refs = parse_template_field_refs(body)
        assert "partner_id" in refs
        assert "name" in refs

    def test_subject_field_refs(self):
        refs = parse_template_field_refs("", subject="Order {{object.name}} confirmed")
        assert "name" in refs

    def test_empty_template(self):
        assert parse_template_field_refs("") == []
        assert parse_template_field_refs("", "") == []

    def test_no_refs(self):
        assert parse_template_field_refs("Hello, this is a plain text template.") == []

    def test_doc_variable(self):
        body = '<span t-esc="doc.partner_id"/>'
        refs = parse_template_field_refs(body)
        assert "partner_id" in refs


# ---------------------------------------------------------------------------
# StudioCustomizations
# ---------------------------------------------------------------------------


class TestStudioCustomizations:
    def test_total_records(self):
        studio = StudioCustomizations(
            database="test_db",
            fields=[StudioFieldDef(name="x_test", model="res.partner", field_type="Char")],
            views=[StudioViewDef(db_id=1, name="test", model="res.partner", view_type="form", arch_db="<form/>")],
        )
        assert studio.total_records == 2

    def test_fields_by_model(self):
        studio = StudioCustomizations(
            database="test_db",
            fields=[
                StudioFieldDef(name="x_field1", model="res.partner", field_type="Char"),
                StudioFieldDef(name="x_field2", model="res.partner", field_type="Integer"),
                StudioFieldDef(name="x_field3", model="sale.order", field_type="Float"),
            ],
        )
        by_model = studio.fields_by_model
        assert len(by_model["res.partner"]) == 2
        assert len(by_model["sale.order"]) == 1

    def test_views_by_model(self):
        studio = StudioCustomizations(
            database="test_db",
            views=[
                StudioViewDef(db_id=1, name="v1", model="res.partner", view_type="form", arch_db="<form/>"),
                StudioViewDef(db_id=2, name="v2", model="res.partner", view_type="list", arch_db="<list/>"),
            ],
        )
        by_model = studio.views_by_model
        assert len(by_model["res.partner"]) == 2

    def test_empty_customizations(self):
        studio = StudioCustomizations(database="test_db")
        assert studio.total_records == 0
        assert studio.fields_by_model == {}
        assert studio.views_by_model == {}
