"""Tests for version snapshot building and serialization."""

import pytest

from sudoo.intelligence.module_parser import (
    ControllerDef,
    DataRecordDef,
    FieldDef,
    MethodDef,
    ParameterDef,
    RouteDef,
    ViewDef,
)
from sudoo.intelligence.snapshot import (
    ModelSnapshot,
    ModuleManifest,
    SnapshotBuilder,
    SnapshotStore,
    VersionSnapshot,
)


@pytest.fixture
def simple_addon(temp_dir):
    """Create a simple addon directory structure."""
    addons = temp_dir / "addons"
    addons.mkdir()

    mod = addons / "test_module"
    mod.mkdir()

    (mod / "__manifest__.py").write_text("""{
    "name": "Test Module",
    "version": "17.0.1.0.0",
    "depends": ["base"],
    "data": ["views/partner_views.xml"],
    "installable": True,
    "license": "LGPL-3",
}
""")
    (mod / "__init__.py").write_text("from . import models\n")

    models_dir = mod / "models"
    models_dir.mkdir()
    (models_dir / "__init__.py").write_text("from . import partner\n")
    (models_dir / "partner.py").write_text("""from odoo import api, fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    custom_field = fields.Char(string="Custom")
    score = fields.Integer(default=0)
    status = fields.Selection([
        ("draft", "Draft"),
        ("active", "Active"),
    ], default="draft")

    @api.depends("name")
    def _compute_display(self):
        for rec in self:
            rec.display_name = rec.name

    def action_activate(self):
        result = super().action_activate()
        self.write({"status": "active"})
        self._notify()
        return result

    def _notify(self):
        pass
""")

    views_dir = mod / "views"
    views_dir.mkdir()
    (views_dir / "partner_views.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="view_partner_form_inherit" model="ir.ui.view">
        <field name="name">res.partner.form.custom</field>
        <field name="model">res.partner</field>
        <field name="inherit_id" ref="base.view_partner_form"/>
        <field name="arch" type="xml">
            <xpath expr="//field[@name='email']" position="after">
                <field name="custom_field"/>
            </xpath>
        </field>
    </record>
</odoo>
""")

    security_dir = mod / "security"
    security_dir.mkdir()
    (security_dir / "ir.model.access.csv").write_text(
        "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n"
    )

    data_dir = mod / "data"
    data_dir.mkdir()
    (data_dir / "cron.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <data noupdate="1">
        <record id="cron_cleanup" model="ir.cron">
            <field name="name">Cleanup</field>
            <field name="model_id" ref="model_res_partner"/>
            <field name="interval_number">1</field>
            <field name="interval_type">days</field>
        </record>
    </data>
</odoo>
""")

    return addons


@pytest.fixture
def snapshot_with_data():
    """Create a VersionSnapshot with known data."""
    snapshot = VersionSnapshot(version="17.0")

    snapshot.models["res.partner"] = ModelSnapshot(
        name="res.partner",
        fields={
            "name": FieldDef(name="name", field_type="Char", string="Name"),
            "email": FieldDef(name="email", field_type="Char", string="Email"),
        },
        methods={
            "write": MethodDef(
                name="write",
                parameters=[
                    ParameterDef(name="self"),
                    ParameterDef(name="vals"),
                ],
                calls_super=True,
            ),
        },
        inherit_chain=["res.partner"],
        source_modules=["base"],
    )

    snapshot.views["base.view_partner_form"] = ViewDef(
        xml_id="base.view_partner_form",
        model="res.partner",
        view_type="form",
        arch="<form><field name='name'/></form>",
        field_references=["name"],
    )

    snapshot.controllers["WebController"] = ControllerDef(
        name="WebController",
        routes={
            "index": RouteDef(
                name="index",
                route=["/web"],
                auth="user",
                parameters=[ParameterDef(name="self")],
            ),
        },
    )

    snapshot.data_records["base.cron_gc"] = DataRecordDef(
        xml_id="base.cron_gc",
        model="ir.cron",
        fields={"name": "GC", "interval_number": "1"},
        noupdate=True,
    )

    snapshot.modules["base"] = ModuleManifest(name="base", version="17.0.1.0.0", depends=[])

    return snapshot


class TestSnapshotBuilder:
    def test_build_from_addons(self, simple_addon):
        builder = SnapshotBuilder()
        snapshot = builder.build_from_addons(simple_addon, "17.0")

        assert snapshot.version == "17.0"
        assert "test_module" in snapshot.modules
        assert snapshot.modules["test_module"].version == "17.0.1.0.0"

    def test_build_models(self, simple_addon):
        builder = SnapshotBuilder()
        snapshot = builder.build_from_addons(simple_addon, "17.0")

        assert "res.partner" in snapshot.models
        model = snapshot.models["res.partner"]
        assert "custom_field" in model.fields
        assert "score" in model.fields
        assert "status" in model.fields
        assert model.fields["status"].selection_keys == ["draft", "active"]

    def test_build_methods(self, simple_addon):
        builder = SnapshotBuilder()
        snapshot = builder.build_from_addons(simple_addon, "17.0")

        model = snapshot.models["res.partner"]
        assert "action_activate" in model.methods
        method = model.methods["action_activate"]
        assert method.calls_super is True
        assert "write" in method.method_calls
        assert "_notify" in method.method_calls

    def test_build_views(self, simple_addon):
        builder = SnapshotBuilder()
        snapshot = builder.build_from_addons(simple_addon, "17.0")

        # Views are keyed by qualified xml_id
        view_ids = list(snapshot.views.keys())
        assert any("view_partner_form_inherit" in vid for vid in view_ids)

    def test_build_data_records(self, simple_addon):
        builder = SnapshotBuilder()
        snapshot = builder.build_from_addons(simple_addon, "17.0")

        # Data records are keyed by qualified xml_id
        record_ids = list(snapshot.data_records.keys())
        assert any("cron_cleanup" in rid for rid in record_ids)

    def test_build_empty_dir(self, temp_dir):
        builder = SnapshotBuilder()
        empty = temp_dir / "empty"
        empty.mkdir()
        snapshot = builder.build_from_addons(empty, "17.0")
        assert snapshot.version == "17.0"
        assert len(snapshot.models) == 0

    def test_build_skips_non_addons(self, temp_dir):
        addons = temp_dir / "addons"
        addons.mkdir()
        # Directory without manifest
        (addons / "not_a_module").mkdir()
        (addons / "not_a_module" / "README.md").write_text("Not a module")

        builder = SnapshotBuilder()
        snapshot = builder.build_from_addons(addons, "17.0")
        assert len(snapshot.modules) == 0


class TestSnapshotStore:
    def test_save_and_load_roundtrip(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "snapshot.json"

        store.save(snapshot_with_data, path)
        assert path.is_file()

        loaded = store.load(path)

        assert loaded.version == "17.0"
        assert "res.partner" in loaded.models
        assert "name" in loaded.models["res.partner"].fields
        assert loaded.models["res.partner"].fields["name"].field_type == "Char"

    def test_roundtrip_methods(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "snapshot.json"
        store.save(snapshot_with_data, path)
        loaded = store.load(path)

        method = loaded.models["res.partner"].methods["write"]
        assert method.name == "write"
        assert method.calls_super is True
        param_names = [p.name for p in method.parameters]
        assert "self" in param_names
        assert "vals" in param_names

    def test_roundtrip_views(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "snapshot.json"
        store.save(snapshot_with_data, path)
        loaded = store.load(path)

        assert "base.view_partner_form" in loaded.views
        view = loaded.views["base.view_partner_form"]
        assert view.model == "res.partner"
        assert view.view_type == "form"

    def test_roundtrip_controllers(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "snapshot.json"
        store.save(snapshot_with_data, path)
        loaded = store.load(path)

        assert "WebController" in loaded.controllers
        ctrl = loaded.controllers["WebController"]
        assert "index" in ctrl.routes
        assert ctrl.routes["index"].auth == "user"

    def test_roundtrip_data_records(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "snapshot.json"
        store.save(snapshot_with_data, path)
        loaded = store.load(path)

        assert "base.cron_gc" in loaded.data_records
        rec = loaded.data_records["base.cron_gc"]
        assert rec.model == "ir.cron"
        assert rec.noupdate is True
        assert rec.fields["name"] == "GC"

    def test_roundtrip_modules(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "snapshot.json"
        store.save(snapshot_with_data, path)
        loaded = store.load(path)

        assert "base" in loaded.modules
        assert loaded.modules["base"].version == "17.0.1.0.0"

    def test_roundtrip_view_resolver_rebuilt(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "snapshot.json"
        store.save(snapshot_with_data, path)
        loaded = store.load(path)

        assert loaded.view_resolver is not None
        view = loaded.view_resolver.get_view("base.view_partner_form")
        assert view is not None

    def test_save_creates_directories(self, snapshot_with_data, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "deep" / "nested" / "snapshot.json"
        store.save(snapshot_with_data, path)
        assert path.is_file()


class TestVersionSnapshotHelpers:
    def test_get_model(self, snapshot_with_data):
        model = snapshot_with_data.get_model("res.partner")
        assert model is not None
        assert model.name == "res.partner"

    def test_get_model_not_found(self, snapshot_with_data):
        assert snapshot_with_data.get_model("nonexistent") is None


class TestDocstringCommentRoundTrip:
    """Test that models with fields and methods survive serialize/deserialize."""

    def test_field_and_method_roundtrip(self, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "doc_snapshot.json"

        snapshot = VersionSnapshot(version="18.0")
        snapshot.models["test.model"] = ModelSnapshot(
            name="test.model",
            fields={
                "code": FieldDef(
                    name="code",
                    field_type="Char",
                    required=True,
                ),
            },
            methods={
                "action_do": MethodDef(
                    name="action_do",
                    calls_super=True,
                ),
            },
            source_modules=["_test"],
        )

        store.save(snapshot, path)
        loaded = store.load(path)

        ms = loaded.models["test.model"]
        assert "code" in ms.fields
        assert ms.fields["code"].field_type == "Char"
        assert ms.fields["code"].required is True
        assert "action_do" in ms.methods
        assert ms.methods["action_do"].calls_super is True


class TestMigrationReportsRoundTrip:
    """Test that migration_reports survive serialize/deserialize."""

    def test_roundtrip(self, temp_dir):
        from sudoo.intelligence.upgrade_parser import MigrationReportEntry

        store = SnapshotStore()
        path = temp_dir / "reports_snapshot.json"

        snapshot = VersionSnapshot(version="18.0")
        snapshot.migration_reports = [
            MigrationReportEntry(
                message="Journal entries renumbered.",
                category="Accounting",
                format="text",
                source_file="migrations/account/saas~16.5.1.1/end-migrate.py",
                module="account",
                migration_version="saas~16.5.1.1",
                is_dynamic=False,
            ),
            MigrationReportEntry(
                message="Migrated {...} tax records",
                category="Accounting",
                format="html",
                source_file="migrations/account/saas~16.5.1.1/end-migrate.py",
                module="account",
                migration_version="saas~16.5.1.1",
                is_dynamic=True,
            ),
        ]

        store.save(snapshot, path)
        loaded = store.load(path)

        assert len(loaded.migration_reports) == 2
        e0 = loaded.migration_reports[0]
        assert e0.message == "Journal entries renumbered."
        assert e0.category == "Accounting"
        assert e0.format == "text"
        assert e0.module == "account"
        assert e0.migration_version == "saas~16.5.1.1"
        assert e0.is_dynamic is False

        e1 = loaded.migration_reports[1]
        assert e1.is_dynamic is True
        assert e1.format == "html"

    def test_empty_reports_roundtrip(self, temp_dir):
        store = SnapshotStore()
        path = temp_dir / "empty_reports.json"

        snapshot = VersionSnapshot(version="19.0")
        store.save(snapshot, path)
        loaded = store.load(path)

        assert loaded.migration_reports == []


class TestSnapshotStoreV1Compat:
    """Test backward-compatible loading of v1 snapshot format (field_layers/method_layers)."""

    def _make_v1_json(self, version="17.0"):
        """Build a v1-format snapshot dict (field_layers/method_layers)."""
        return {
            "version": version,
            "models": {
                "sale.order": {
                    "name": "sale.order",
                    "field_layers": {
                        "sale": {
                            "name": {
                                "name": "name",
                                "field_type": "Char",
                                "comodel_name": "",
                                "related": "",
                                "compute": "",
                                "string": "Order Reference",
                                "required": True,
                                "readonly": False,
                                "store": None,
                                "selection_keys": [],
                                "inverse_name": "",
                                "domain": "",
                                "attrs": {},
                            },
                            "state": {
                                "name": "state",
                                "field_type": "Selection",
                                "comodel_name": "",
                                "related": "",
                                "compute": "",
                                "string": "Status",
                                "required": False,
                                "readonly": False,
                                "store": None,
                                "selection_keys": ["draft", "sale", "done", "cancel"],
                                "inverse_name": "",
                                "domain": "",
                                "attrs": {},
                            },
                        },
                        "sale_stock": {
                            "warehouse_id": {
                                "name": "warehouse_id",
                                "field_type": "Many2one",
                                "comodel_name": "stock.warehouse",
                                "related": "",
                                "compute": "",
                                "string": "Warehouse",
                                "required": False,
                                "readonly": False,
                                "store": None,
                                "selection_keys": [],
                                "inverse_name": "",
                                "domain": "",
                                "attrs": {},
                            },
                        },
                    },
                    "method_layers": {
                        "sale": {
                            "action_confirm": {
                                "name": "action_confirm",
                                "parameters": [
                                    {"name": "self", "annotation": "", "default": "", "kind": ""},
                                ],
                                "decorators": [],
                                "decorator_args": {},
                                "self_field_refs": [],
                                "return_annotation": "",
                                "calls_super": False,
                                "method_calls": ["write", "_confirm_picking"],
                                "source": "",
                            },
                        },
                    },
                    "inherit_chain": ["sale.order"],
                    "inherits_map": {},
                    "inherit_types": {"sale.order": "primary"},
                    "source_modules": ["sale", "sale_stock"],
                    "docstring": "",
                },
            },
            "views": {},
            "controllers": {},
            "data_records": {},
            "modules": {},
            "migration_reports": [],
        }

    def test_load_v1_field_layers(self, temp_dir):
        """v1 field_layers from multiple modules should be merged into flat fields dict."""
        store = SnapshotStore()
        path = temp_dir / "v1_snapshot.json"
        import json

        path.write_text(json.dumps(self._make_v1_json()))

        loaded = store.load(path)

        assert "sale.order" in loaded.models
        ms = loaded.models["sale.order"]

        # Fields from both layers should be present
        assert "name" in ms.fields
        assert "state" in ms.fields
        assert "warehouse_id" in ms.fields

        # Field attributes should be correct
        assert ms.fields["name"].field_type == "Char"
        assert ms.fields["name"].required is True
        assert ms.fields["state"].selection_keys == ["draft", "sale", "done", "cancel"]
        assert ms.fields["warehouse_id"].comodel_name == "stock.warehouse"

    def test_load_v1_field_layers_later_module_overrides(self, temp_dir):
        """Later modules in field_layers should override earlier ones for same field."""
        store = SnapshotStore()
        path = temp_dir / "v1_override.json"
        import json

        data = self._make_v1_json()
        # Add an override: sale_stock redefines 'name' with different string
        data["models"]["sale.order"]["field_layers"]["sale_stock"]["name"] = {
            "name": "name",
            "field_type": "Char",
            "comodel_name": "",
            "related": "",
            "compute": "",
            "string": "Override Name",
            "required": True,
            "readonly": False,
            "store": None,
            "selection_keys": [],
            "inverse_name": "",
            "domain": "",
            "attrs": {},
        }
        path.write_text(json.dumps(data))

        loaded = store.load(path)
        ms = loaded.models["sale.order"]
        assert ms.fields["name"].string == "Override Name"

    def test_load_v1_methods(self, temp_dir):
        """v1 method_layers should be merged into flat methods dict."""
        store = SnapshotStore()
        path = temp_dir / "v1_snapshot.json"
        import json

        path.write_text(json.dumps(self._make_v1_json()))

        loaded = store.load(path)
        ms = loaded.models["sale.order"]

        assert "action_confirm" in ms.methods
        method = ms.methods["action_confirm"]
        assert method.name == "action_confirm"
        assert "write" in method.method_calls
        assert "_confirm_picking" in method.method_calls

    def test_load_v1_preserves_source_modules(self, temp_dir):
        """inherit_chain and source_modules should load correctly from v1 format."""
        store = SnapshotStore()
        path = temp_dir / "v1_snapshot.json"
        import json

        path.write_text(json.dumps(self._make_v1_json()))

        loaded = store.load(path)
        ms = loaded.models["sale.order"]

        assert ms.inherit_chain == ["sale.order"]
        assert "sale" in ms.source_modules
        assert "sale_stock" in ms.source_modules

    def test_load_v2_still_works(self, snapshot_with_data, temp_dir):
        """v2 format (fields/methods) should continue to work after compat changes."""
        store = SnapshotStore()
        path = temp_dir / "v2_snapshot.json"

        store.save(snapshot_with_data, path)
        loaded = store.load(path)

        assert loaded.version == "17.0"
        ms = loaded.models["res.partner"]
        assert "name" in ms.fields
        assert ms.fields["name"].field_type == "Char"
        assert "write" in ms.methods
        assert ms.methods["write"].calls_super is True

    def test_load_v2_format_version_in_json(self, snapshot_with_data, temp_dir):
        """Saved v2 snapshots should include format_version: 2 in the JSON."""
        import json

        store = SnapshotStore()
        path = temp_dir / "v2_snapshot.json"
        store.save(snapshot_with_data, path)

        raw = json.loads(path.read_text())
        assert raw.get("format_version") == 2

    def test_load_normalizes_view_xml_id(self, temp_dir):
        """Dict key is prefixed but ViewDef.xml_id is bare — load() must normalize the ViewDef."""
        import json

        store = SnapshotStore()
        path = temp_dir / "mismatch_snapshot.json"

        # Simulate the mismatch: dict key has module prefix, ViewDef.xml_id is bare
        data = {
            "format_version": 2,
            "version": "17.0",
            "models": {
                "project.task": {
                    "name": "project.task",
                    "fields": {
                        "name": {
                            "name": "name",
                            "field_type": "Char",
                            "comodel_name": "",
                            "related": "",
                            "compute": "",
                            "string": "Name",
                            "required": False,
                            "readonly": False,
                            "store": None,
                            "selection_keys": [],
                            "inverse_name": "",
                            "domain": "",
                            "attrs": {},
                        }
                    },
                    "methods": {},
                    "inherit_chain": [],
                    "inherits_map": {},
                    "source_modules": ["project"],
                }
            },
            "views": {
                # dict key is prefixed
                "project.view_task_form2": {
                    "xml_id": "view_task_form2",  # bare — the mismatch
                    "model": "project.task",
                    "view_type": "form",
                    "arch": "<form><field name='name'/></form>",
                    "inherit_id": "",
                    "priority": 16,
                    "source_file": "",
                    "field_references": [],
                    "arch_elements": [],
                }
            },
            "controllers": {},
            "data_records": {},
            "modules": {},
            "migration_reports": [],
        }
        path.write_text(json.dumps(data))

        loaded = store.load(path)

        # The ViewDef.xml_id must be normalized to the prefixed key
        view = loaded.views["project.view_task_form2"]
        assert view.xml_id == "project.view_task_form2"

        # The view resolver must be able to find it by the prefixed id
        assert loaded.view_resolver is not None
        resolved_view = loaded.view_resolver.get_view("project.view_task_form2")
        assert resolved_view is not None

    def test_load_corrupt_snapshot_raises(self, temp_dir):
        """A v2 snapshot where ALL models have 0 fields should raise ValueError."""
        import json

        store = SnapshotStore()
        path = temp_dir / "corrupt_snapshot.json"

        # v2 format but all models have empty fields
        data = {
            "format_version": 2,
            "version": "17.0",
            "models": {
                "sale.order": {
                    "name": "sale.order",
                    "fields": {},
                    "methods": {},
                    "inherit_chain": [],
                    "inherits_map": {},
                    "source_modules": ["sale"],
                },
                "res.partner": {
                    "name": "res.partner",
                    "fields": {},
                    "methods": {},
                    "inherit_chain": [],
                    "inherits_map": {},
                    "source_modules": ["base"],
                },
            },
            "views": {},
            "controllers": {},
            "data_records": {},
            "modules": {},
            "migration_reports": [],
        }
        path.write_text(json.dumps(data))

        with pytest.raises(ValueError, match="fields"):
            store.load(path)
