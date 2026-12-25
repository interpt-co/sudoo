"""Tests for controller and data record parsing, plus enriched method parsing."""

import pytest


@pytest.fixture
def module_with_controllers(temp_dir):
    """Create a module with controllers."""
    module_path = temp_dir / "web_custom"
    module_path.mkdir()

    (module_path / "__manifest__.py").write_text("""{
    "name": "Web Custom",
    "version": "17.0.1.0.0",
    "depends": ["web"],
    "data": [],
    "installable": True,
    "license": "LGPL-3",
}
""")
    (module_path / "__init__.py").write_text("from . import controllers\n")

    controllers_dir = module_path / "controllers"
    controllers_dir.mkdir()
    (controllers_dir / "__init__.py").write_text("from . import main\n")
    (controllers_dir / "main.py").write_text("""from odoo import http
from odoo.http import request


class WebCustomController(http.Controller):

    @http.route('/custom/page', type='http', auth='public', website=True)
    def custom_page(self, page_id=None, **kwargs):
        return request.render('web_custom.page_template', {})

    @http.route(['/api/data', '/api/data/<int:record_id>'], type='json', auth='user', methods=['GET', 'POST'], csrf=False)
    def api_data(self, record_id=None, **kwargs):
        return {'result': True}


class InheritedController(http.Controller):
    _inherit = 'web.controller'

    @http.route('/web/custom_action', type='json', auth='user')
    def custom_action(self, action_id, context=None):
        return {}
""")

    # Also add models dir (minimal) for manifest
    models_dir = module_path / "models"
    models_dir.mkdir()
    (models_dir / "__init__.py").write_text("")

    # Security dir
    security_dir = module_path / "security"
    security_dir.mkdir()
    (security_dir / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
    )

    return module_path


@pytest.fixture
def module_with_data_records(temp_dir):
    """Create a module with XML data records."""
    module_path = temp_dir / "cron_module"
    module_path.mkdir()

    (module_path / "__manifest__.py").write_text("""{
    "name": "Cron Module",
    "version": "17.0.1.0.0",
    "depends": ["base"],
    "data": ["data/cron_data.xml"],
    "installable": True,
    "license": "LGPL-3",
}
""")
    (module_path / "__init__.py").write_text("")

    data_dir = module_path / "data"
    data_dir.mkdir()
    (data_dir / "cron_data.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <data noupdate="1">
        <record id="ir_cron_clean_data" model="ir.cron">
            <field name="name">Clean Old Data</field>
            <field name="model_id" ref="model_res_partner"/>
            <field name="interval_number">1</field>
            <field name="interval_type">days</field>
            <field name="code">model._cron_clean()</field>
        </record>
    </data>

    <record id="action_custom" model="ir.actions.act_window">
        <field name="name">Custom Action</field>
        <field name="res_model">res.partner</field>
        <field name="view_mode">list,form</field>
    </record>
</odoo>
""")

    # Security dir
    security_dir = module_path / "security"
    security_dir.mkdir()
    (security_dir / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
    )

    return module_path


@pytest.fixture
def module_with_enriched_methods(temp_dir):
    """Create a module with methods that have decorators, super calls, etc."""
    module_path = temp_dir / "enriched_module"
    module_path.mkdir()

    (module_path / "__manifest__.py").write_text("""{
    "name": "Enriched Module",
    "version": "17.0.1.0.0",
    "depends": ["base", "sale"],
    "data": [],
    "installable": True,
    "license": "LGPL-3",
}
""")
    (module_path / "__init__.py").write_text("from . import models\n")

    models_dir = module_path / "models"
    models_dir.mkdir()
    (models_dir / "__init__.py").write_text("from . import sale_order\n")
    (models_dir / "sale_order.py").write_text("""from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    custom_total = fields.Float(compute="_compute_custom_total", store=True)
    custom_state = fields.Selection([
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ], default="pending")

    @api.depends("amount_total", "order_line.price_subtotal")
    def _compute_custom_total(self):
        for rec in self:
            rec.custom_total = rec.amount_total * 1.1

    @api.onchange("partner_id")
    def _onchange_partner(self):
        if self.partner_id:
            self.custom_state = "approved"

    def action_confirm(self):
        result = super().action_confirm()
        self.write({"custom_state": "approved"})
        self._send_notification()
        return result

    def _send_notification(self):
        self.env["mail.message"].create({})
""")

    # Security dir
    security_dir = module_path / "security"
    security_dir.mkdir()
    (security_dir / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
    )

    return module_path


class TestParseControllers:
    def test_controller_detection(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_controllers

        controllers = parse_controllers(module_with_controllers)
        assert "WebCustomController" in controllers
        assert "InheritedController" in controllers

    def test_route_extraction(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_controllers

        controllers = parse_controllers(module_with_controllers)
        ctrl = controllers["WebCustomController"]

        assert "custom_page" in ctrl.routes
        route = ctrl.routes["custom_page"]
        assert "/custom/page" in route.route
        assert route.auth == "public"
        assert route.website is True

    def test_multiple_routes(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_controllers

        controllers = parse_controllers(module_with_controllers)
        ctrl = controllers["WebCustomController"]

        api_route = ctrl.routes["api_data"]
        assert "/api/data" in api_route.route
        assert "/api/data/<int:record_id>" in api_route.route
        assert "GET" in api_route.methods
        assert "POST" in api_route.methods
        assert api_route.csrf is False

    def test_controller_inherit(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_controllers

        controllers = parse_controllers(module_with_controllers)
        ctrl = controllers["InheritedController"]
        assert ctrl.inherit == "web.controller"

    def test_route_parameters(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_controllers

        controllers = parse_controllers(module_with_controllers)
        route = controllers["InheritedController"].routes["custom_action"]
        param_names = [p.name for p in route.parameters]
        assert "self" in param_names
        assert "action_id" in param_names
        assert "context" in param_names

    def test_a_class_that_extends_a_controller_of_another_module(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_controllers

        (module_with_controllers / "controllers" / "portal.py").write_text(
            "from odoo.addons.portal.controllers import portal\n"
            "class CustomerPortal(portal.CustomerPortal):\n"
            "    @http.route()\n"
            "    def home(self): ...\n"
            "class NoRoutes(portal.CustomerPortal): ...\n"
        )
        controllers = parse_controllers(module_with_controllers)
        # The access of the original counts, so none is made up.
        assert controllers["CustomerPortal"].routes["home"].auth == "inherited"
        assert "NoRoutes" not in controllers

    def test_a_wrapper_around_route(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_controllers

        (module_with_controllers / "controllers" / "thread.py").write_text(
            "from odoo import http\n"
            "from odoo.addons.mail.tools.discuss import mail_route\n"
            "class Thread(http.Controller):\n"
            "    @mail_route('/mail/more', auth='public')\n"
            "    def more(self): ...\n"
        )
        route = parse_controllers(module_with_controllers)["Thread"].routes["more"]
        assert (route.route, route.auth) == (["/mail/more"], "public")

    def test_no_controllers_dir(self, temp_dir):
        from sudoo.intelligence.module_parser import parse_controllers

        empty_dir = temp_dir / "empty"
        empty_dir.mkdir()
        assert parse_controllers(empty_dir) == {}


class TestParseDataRecords:
    def test_data_record_detection(self, module_with_data_records):
        from sudoo.intelligence.module_parser import parse_data_records

        records = parse_data_records(module_with_data_records)
        assert len(records) >= 2

        xml_ids = [r.xml_id for r in records]
        assert "ir_cron_clean_data" in xml_ids
        assert "action_custom" in xml_ids

    def test_cron_record_fields(self, module_with_data_records):
        from sudoo.intelligence.module_parser import parse_data_records

        records = parse_data_records(module_with_data_records)
        cron = next(r for r in records if r.xml_id == "ir_cron_clean_data")

        assert cron.model == "ir.cron"
        assert cron.noupdate is True
        assert "name" in cron.fields
        assert cron.fields["name"] == "Clean Old Data"
        assert "model_id" in cron.fields
        assert "ref(" in cron.fields["model_id"]

    def test_action_record(self, module_with_data_records):
        from sudoo.intelligence.module_parser import parse_data_records

        records = parse_data_records(module_with_data_records)
        action = next(r for r in records if r.xml_id == "action_custom")

        assert action.model == "ir.actions.act_window"
        assert action.noupdate is False
        assert action.fields["res_model"] == "res.partner"

    def test_no_data_dir(self, temp_dir):
        from sudoo.intelligence.module_parser import parse_data_records

        empty_dir = temp_dir / "empty"
        empty_dir.mkdir()
        assert parse_data_records(empty_dir) == []


class TestEnrichedMethodParsing:
    def test_parameters_captured(self, module_with_enriched_methods):
        from sudoo.intelligence.module_parser import parse_models_enriched

        models = parse_models_enriched(module_with_enriched_methods)
        model = models["sale.order"]

        method = model.method_defs["action_confirm"]
        param_names = [p.name for p in method.parameters]
        assert "self" in param_names

    def test_super_call_detected(self, module_with_enriched_methods):
        from sudoo.intelligence.module_parser import parse_models_enriched

        models = parse_models_enriched(module_with_enriched_methods)
        model = models["sale.order"]

        assert model.method_defs["action_confirm"].calls_super is True
        assert model.method_defs["_send_notification"].calls_super is False
        assert model.method_defs["_compute_custom_total"].calls_super is False

    def test_method_calls_extracted(self, module_with_enriched_methods):
        from sudoo.intelligence.module_parser import parse_models_enriched

        models = parse_models_enriched(module_with_enriched_methods)
        model = models["sale.order"]

        method = model.method_defs["action_confirm"]
        assert "write" in method.method_calls
        assert "_send_notification" in method.method_calls

    def test_decorators_captured(self, module_with_enriched_methods):
        from sudoo.intelligence.module_parser import parse_models_enriched

        models = parse_models_enriched(module_with_enriched_methods)
        model = models["sale.order"]

        compute_method = model.method_defs["_compute_custom_total"]
        assert len(compute_method.decorators) >= 1
        dec_names = [d.name for d in compute_method.decorators]
        assert "api.depends" in dec_names

        # Check decorator_args compat is also populated
        assert "depends" in compute_method.decorator_args
        assert "amount_total" in compute_method.decorator_args["depends"]

    def test_all_decorators_captured(self, module_with_enriched_methods):
        from sudoo.intelligence.module_parser import parse_models_enriched

        models = parse_models_enriched(module_with_enriched_methods)
        model = models["sale.order"]

        onchange_method = model.method_defs["_onchange_partner"]
        dec_names = [d.name for d in onchange_method.decorators]
        assert "api.onchange" in dec_names


class TestModuleInfoWithControllersAndRecords:
    def test_parse_module_includes_controllers(self, module_with_controllers):
        from sudoo.intelligence.module_parser import parse_module

        info = parse_module(module_with_controllers)
        assert len(info.controllers) >= 1
        assert "WebCustomController" in info.controllers

    def test_parse_module_includes_data_records(self, module_with_data_records):
        from sudoo.intelligence.module_parser import parse_module

        info = parse_module(module_with_data_records)
        assert len(info.data_records) >= 2
