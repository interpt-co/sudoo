"""Tests for the deep diff engine."""

import pytest

from sudoo.intelligence.deep_diff import (
    DeepDiffEngine,
)
from sudoo.intelligence.module_parser import (
    ControllerDef,
    DataRecordDef,
    DecoratorDef,
    FieldDef,
    MethodDef,
    ParameterDef,
    RouteDef,
    ViewDef,
)
from sudoo.intelligence.snapshot import (
    ModelSnapshot,
    VersionSnapshot,
)


@pytest.fixture
def engine():
    return DeepDiffEngine()


def _make_snapshot(version, models=None, views=None, controllers=None, data_records=None):
    """Helper to create a VersionSnapshot with optional data."""
    return VersionSnapshot(
        version=version,
        models=models or {},
        views=views or {},
        controllers=controllers or {},
        data_records=data_records or {},
    )


# ---------------------------------------------------------------------------
# Model diffs
# ---------------------------------------------------------------------------


class TestModelDiffs:
    def test_model_added(self, engine):
        old = _make_snapshot("17.0")
        new = _make_snapshot(
            "18.0",
            models={
                "new.model": ModelSnapshot(name="new.model"),
            },
        )
        diff = engine.diff(old, new)
        assert "new.model" in diff.model_diffs.added

    def test_model_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "old.model": ModelSnapshot(name="old.model"),
            },
        )
        new = _make_snapshot("18.0")
        diff = engine.diff(old, new)
        assert "old.model" in diff.model_diffs.removed

    def test_model_unchanged(self, engine):
        model = ModelSnapshot(
            name="res.partner",
            fields={"name": FieldDef(name="name", field_type="Char")},
        )
        old = _make_snapshot("17.0", models={"res.partner": model})
        new = _make_snapshot("18.0", models={"res.partner": model})
        diff = engine.diff(old, new)
        assert "res.partner" not in diff.model_diffs.modified


class TestFieldDiffs:
    def test_field_added(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"name": FieldDef(name="name", field_type="Char")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={
                        "name": FieldDef(name="name", field_type="Char"),
                        "phone": FieldDef(name="phone", field_type="Char"),
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        assert "phone" in diff.model_diffs.modified["res.partner"].field_diffs.added

    def test_field_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={
                        "name": FieldDef(name="name", field_type="Char"),
                        "fax": FieldDef(name="fax", field_type="Char"),
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"name": FieldDef(name="name", field_type="Char")},
                ),
            },
        )
        diff = engine.diff(old, new)
        assert "fax" in diff.model_diffs.modified["res.partner"].field_diffs.removed

    def test_field_type_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"score": FieldDef(name="score", field_type="Integer")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"score": FieldDef(name="score", field_type="Float")},
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["res.partner"].field_diffs.modified["score"]
        assert attr_diff.type_changed == ("Integer", "Float")

    def test_field_required_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"email": FieldDef(name="email", field_type="Char", required=False)},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"email": FieldDef(name="email", field_type="Char", required=True)},
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["res.partner"].field_diffs.modified["email"]
        assert attr_diff.required_changed == (False, True)

    def test_field_readonly_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"name": FieldDef(name="name", field_type="Char", readonly=False)},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"name": FieldDef(name="name", field_type="Char", readonly=True)},
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["res.partner"].field_diffs.modified["name"]
        assert attr_diff.readonly_changed == (False, True)

    def test_field_store_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"total": FieldDef(name="total", field_type="Float", store=True)},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"total": FieldDef(name="total", field_type="Float", store=False)},
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["res.partner"].field_diffs.modified["total"]
        assert attr_diff.store_changed == (True, False)

    def test_field_compute_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"display": FieldDef(name="display", field_type="Char", compute="_compute_old")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={"display": FieldDef(name="display", field_type="Char", compute="_compute_new")},
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["res.partner"].field_diffs.modified["display"]
        assert attr_diff.compute_changed == ("_compute_old", "_compute_new")

    def test_field_domain_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={
                        "parent_id": FieldDef(
                            name="parent_id", field_type="Many2one", domain="[('is_company', '=', True)]"
                        )
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    fields={
                        "parent_id": FieldDef(name="parent_id", field_type="Many2one", domain="[('active', '=', True)]")
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["res.partner"].field_diffs.modified["parent_id"]
        assert attr_diff.domain_changed is not None


class TestSelectionDiffs:
    def test_selection_keys_added(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={
                        "state": FieldDef(
                            name="state",
                            field_type="Selection",
                            selection_keys=["draft", "confirmed"],
                        )
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={
                        "state": FieldDef(
                            name="state",
                            field_type="Selection",
                            selection_keys=["draft", "confirmed", "locked"],
                        )
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["sale.order"].field_diffs.modified["state"]
        assert attr_diff.selection_keys_changed is not None
        assert "locked" in attr_diff.selection_keys_changed.added_keys

    def test_selection_keys_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={
                        "state": FieldDef(
                            name="state",
                            field_type="Selection",
                            selection_keys=["draft", "sent", "confirmed", "done"],
                        )
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={
                        "state": FieldDef(
                            name="state",
                            field_type="Selection",
                            selection_keys=["draft", "confirmed", "done"],
                        )
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        attr_diff = diff.model_diffs.modified["sale.order"].field_diffs.modified["state"]
        assert "sent" in attr_diff.selection_keys_changed.removed_keys

    def test_selection_unchanged(self, engine):
        field_def = FieldDef(
            name="state",
            field_type="Selection",
            selection_keys=["draft", "done"],
        )
        old = _make_snapshot(
            "17.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={"state": field_def},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={"state": field_def},
                ),
            },
        )
        diff = engine.diff(old, new)
        assert "sale.order" not in diff.model_diffs.modified


# ---------------------------------------------------------------------------
# Method diffs
# ---------------------------------------------------------------------------


class TestMethodDiffs:
    def test_method_added(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(name="res.partner"),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"new_method": MethodDef(name="new_method")},
                ),
            },
        )
        diff = engine.diff(old, new)
        assert "new_method" in diff.model_diffs.modified["res.partner"].method_diffs.added

    def test_method_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"old_method": MethodDef(name="old_method")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(name="res.partner"),
            },
        )
        diff = engine.diff(old, new)
        assert "old_method" in diff.model_diffs.modified["res.partner"].method_diffs.removed

    def test_method_params_added(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "write": MethodDef(
                            name="write",
                            parameters=[ParameterDef(name="self"), ParameterDef(name="vals")],
                        ),
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "write": MethodDef(
                            name="write",
                            parameters=[
                                ParameterDef(name="self"),
                                ParameterDef(name="vals"),
                                ParameterDef(name="context"),
                            ],
                        ),
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        method_diff = diff.model_diffs.modified["res.partner"].method_diffs.modified["write"]
        assert method_diff.signature_changed is True
        assert "context" in method_diff.params_added

    def test_method_params_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "search": MethodDef(
                            name="search",
                            parameters=[
                                ParameterDef(name="self"),
                                ParameterDef(name="domain"),
                                ParameterDef(name="limit"),
                            ],
                        ),
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "search": MethodDef(
                            name="search",
                            parameters=[
                                ParameterDef(name="self"),
                                ParameterDef(name="domain"),
                            ],
                        ),
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        method_diff = diff.model_diffs.modified["res.partner"].method_diffs.modified["search"]
        assert "limit" in method_diff.params_removed

    def test_super_call_added(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"write": MethodDef(name="write", calls_super=False)},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"write": MethodDef(name="write", calls_super=True)},
                ),
            },
        )
        diff = engine.diff(old, new)
        method_diff = diff.model_diffs.modified["res.partner"].method_diffs.modified["write"]
        assert method_diff.super_call_added is True

    def test_super_call_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"write": MethodDef(name="write", calls_super=True)},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"write": MethodDef(name="write", calls_super=False)},
                ),
            },
        )
        diff = engine.diff(old, new)
        method_diff = diff.model_diffs.modified["res.partner"].method_diffs.modified["write"]
        assert method_diff.super_call_removed is True

    def test_decorator_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "_compute_name": MethodDef(
                            name="_compute_name",
                            decorators=[DecoratorDef(name="api.depends", args=["name"], raw="@api.depends('name')")],
                            decorator_args={"depends": ["name"]},
                        ),
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "_compute_name": MethodDef(
                            name="_compute_name",
                            decorators=[
                                DecoratorDef(
                                    name="api.depends", args=["name", "email"], raw="@api.depends('name', 'email')"
                                )
                            ],
                            decorator_args={"depends": ["name", "email"]},
                        ),
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        method_diff = diff.model_diffs.modified["res.partner"].method_diffs.modified["_compute_name"]
        assert method_diff.decorators_changed is True

    def test_depends_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "_compute_total": MethodDef(
                            name="_compute_total",
                            decorator_args={"depends": ["amount"]},
                        ),
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={
                        "_compute_total": MethodDef(
                            name="_compute_total",
                            decorator_args={"depends": ["amount", "tax"]},
                        ),
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        method_diff = diff.model_diffs.modified["res.partner"].method_diffs.modified["_compute_total"]
        assert method_diff.depends_changed is not None
        assert method_diff.depends_changed == (["amount"], ["amount", "tax"])

    def test_method_body_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"action": MethodDef(name="action", source="def action(self): return True")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "res.partner": ModelSnapshot(
                    name="res.partner",
                    methods={"action": MethodDef(name="action", source="def action(self): return False")},
                ),
            },
        )
        diff = engine.diff(old, new)
        method_diff = diff.model_diffs.modified["res.partner"].method_diffs.modified["action"]
        assert method_diff.body_changed is True


# ---------------------------------------------------------------------------
# Inheritance changes
# ---------------------------------------------------------------------------


class TestInheritanceDiffs:
    def test_inherit_chain_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "custom.model": ModelSnapshot(
                    name="custom.model",
                    inherit_chain=["base.model"],
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "custom.model": ModelSnapshot(
                    name="custom.model",
                    inherit_chain=["base.model", "mixin.model"],
                ),
            },
        )
        diff = engine.diff(old, new)
        model_diff = diff.model_diffs.modified["custom.model"]
        assert model_diff.inherit_changed is not None
        assert "mixin.model" in model_diff.inherit_changed[1]

    def test_inherits_map_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            models={
                "custom.model": ModelSnapshot(
                    name="custom.model",
                    inherits_map={"res.partner": "partner_id"},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "custom.model": ModelSnapshot(
                    name="custom.model",
                    inherits_map={"res.partner": "partner_id", "res.users": "user_id"},
                ),
            },
        )
        diff = engine.diff(old, new)
        model_diff = diff.model_diffs.modified["custom.model"]
        assert model_diff.inherits_changed is not None


# ---------------------------------------------------------------------------
# View diffs
# ---------------------------------------------------------------------------


class TestViewDiffs:
    def test_view_added(self, engine):
        old = _make_snapshot("17.0")
        new = _make_snapshot(
            "18.0",
            views={
                "mod.new_view": ViewDef(xml_id="mod.new_view", model="res.partner", view_type="form", arch="<form/>"),
            },
        )
        diff = engine.diff(old, new)
        assert "mod.new_view" in diff.view_diffs.added

    def test_view_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            views={
                "mod.old_view": ViewDef(xml_id="mod.old_view", model="res.partner", view_type="form", arch="<form/>"),
            },
        )
        new = _make_snapshot("18.0")
        diff = engine.diff(old, new)
        assert "mod.old_view" in diff.view_diffs.removed

    def test_view_model_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            views={
                "mod.view": ViewDef(xml_id="mod.view", model="res.partner", view_type="form", arch="<form/>"),
            },
        )
        new = _make_snapshot(
            "18.0",
            views={
                "mod.view": ViewDef(xml_id="mod.view", model="res.users", view_type="form", arch="<form/>"),
            },
        )
        diff = engine.diff(old, new)
        assert diff.view_diffs.modified["mod.view"].model_changed == ("res.partner", "res.users")

    def test_view_type_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            views={
                "mod.view": ViewDef(xml_id="mod.view", model="res.partner", view_type="tree", arch="<tree/>"),
            },
        )
        new = _make_snapshot(
            "18.0",
            views={
                "mod.view": ViewDef(xml_id="mod.view", model="res.partner", view_type="list", arch="<list/>"),
            },
        )
        diff = engine.diff(old, new)
        assert diff.view_diffs.modified["mod.view"].type_changed == ("tree", "list")

    def test_view_arch_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            views={
                "mod.view": ViewDef(
                    xml_id="mod.view",
                    model="res.partner",
                    view_type="form",
                    arch='<form><field name="name"/></form>',
                    field_references=["name"],
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            views={
                "mod.view": ViewDef(
                    xml_id="mod.view",
                    model="res.partner",
                    view_type="form",
                    arch='<form><field name="name"/><field name="email"/></form>',
                    field_references=["name", "email"],
                ),
            },
        )
        diff = engine.diff(old, new)
        view_diff = diff.view_diffs.modified["mod.view"]
        assert view_diff.arch_changed is True
        assert "email" in view_diff.fields_added

    def test_view_field_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            views={
                "mod.view": ViewDef(
                    xml_id="mod.view",
                    model="res.partner",
                    view_type="form",
                    arch='<form><field name="name"/><field name="fax"/></form>',
                    field_references=["name", "fax"],
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            views={
                "mod.view": ViewDef(
                    xml_id="mod.view",
                    model="res.partner",
                    view_type="form",
                    arch='<form><field name="name"/></form>',
                    field_references=["name"],
                ),
            },
        )
        diff = engine.diff(old, new)
        assert "fax" in diff.view_diffs.modified["mod.view"].fields_removed

    def test_view_arch_structural_changes(self, engine):
        old = _make_snapshot(
            "17.0",
            views={
                "mod.view": ViewDef(
                    xml_id="mod.view",
                    model="res.partner",
                    view_type="form",
                    arch='<form><field name="name"/></form>',
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            views={
                "mod.view": ViewDef(
                    xml_id="mod.view",
                    model="res.partner",
                    view_type="form",
                    arch='<form><field name="name" required="1"/></form>',
                ),
            },
        )
        diff = engine.diff(old, new)
        view_diff = diff.view_diffs.modified["mod.view"]
        assert len(view_diff.arch_structural_changes) > 0
        attr_changes = [c for c in view_diff.arch_structural_changes if c.change_type == "attr_changed"]
        assert len(attr_changes) > 0


# ---------------------------------------------------------------------------
# Controller diffs
# ---------------------------------------------------------------------------


class TestControllerDiffs:
    def test_new_controller_routes_added(self, engine):
        old = _make_snapshot("17.0")
        new = _make_snapshot(
            "18.0",
            controllers={
                "NewCtrl": ControllerDef(
                    name="NewCtrl",
                    routes={"index": RouteDef(name="index", route=["/new"], auth="public")},
                ),
            },
        )
        diff = engine.diff(old, new)
        assert len(diff.controller_diffs.added_routes) == 1
        assert diff.controller_diffs.added_routes[0].controller == "NewCtrl"

    def test_controller_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            controllers={
                "OldCtrl": ControllerDef(
                    name="OldCtrl",
                    routes={"index": RouteDef(name="index", route=["/old"], auth="user")},
                ),
            },
        )
        new = _make_snapshot("18.0")
        diff = engine.diff(old, new)
        assert len(diff.controller_diffs.removed_routes) == 1

    def test_route_auth_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={"page": RouteDef(name="page", route=["/page"], auth="public")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={"page": RouteDef(name="page", route=["/page"], auth="user")},
                ),
            },
        )
        diff = engine.diff(old, new)
        key = "WebCtrl.page"
        assert key in diff.controller_diffs.modified_routes
        assert diff.controller_diffs.modified_routes[key].auth_changed == ("public", "user")

    def test_route_url_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={"page": RouteDef(name="page", route=["/old/page"], auth="user")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={"page": RouteDef(name="page", route=["/new/page"], auth="user")},
                ),
            },
        )
        diff = engine.diff(old, new)
        key = "WebCtrl.page"
        rd = diff.controller_diffs.modified_routes[key]
        assert rd.route_changed == (["/old/page"], ["/new/page"])

    def test_route_params_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={
                        "page": RouteDef(
                            name="page",
                            route=["/page"],
                            auth="user",
                            parameters=[ParameterDef(name="self"), ParameterDef(name="page_id")],
                        )
                    },
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={
                        "page": RouteDef(
                            name="page",
                            route=["/page"],
                            auth="user",
                            parameters=[
                                ParameterDef(name="self"),
                                ParameterDef(name="page_id"),
                                ParameterDef(name="lang"),
                            ],
                        )
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        key = "WebCtrl.page"
        rd = diff.controller_diffs.modified_routes[key]
        assert rd.params_changed is True
        assert "lang" in rd.params_added

    def test_route_added_to_existing_controller(self, engine):
        old = _make_snapshot(
            "17.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={"index": RouteDef(name="index", route=["/"], auth="public")},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            controllers={
                "WebCtrl": ControllerDef(
                    name="WebCtrl",
                    routes={
                        "index": RouteDef(name="index", route=["/"], auth="public"),
                        "about": RouteDef(name="about", route=["/about"], auth="public"),
                    },
                ),
            },
        )
        diff = engine.diff(old, new)
        added_methods = [r.method for r in diff.controller_diffs.added_routes]
        assert "about" in added_methods


# ---------------------------------------------------------------------------
# Data record diffs
# ---------------------------------------------------------------------------


class TestDataRecordDiffs:
    def test_record_added(self, engine):
        old = _make_snapshot("17.0")
        new = _make_snapshot(
            "18.0",
            data_records={
                "mod.new_cron": DataRecordDef(xml_id="mod.new_cron", model="ir.cron", fields={"name": "New"}),
            },
        )
        diff = engine.diff(old, new)
        assert "mod.new_cron" in diff.data_record_diffs.added

    def test_record_removed(self, engine):
        old = _make_snapshot(
            "17.0",
            data_records={
                "mod.old_cron": DataRecordDef(xml_id="mod.old_cron", model="ir.cron", fields={"name": "Old"}),
            },
        )
        new = _make_snapshot("18.0")
        diff = engine.diff(old, new)
        assert "mod.old_cron" in diff.data_record_diffs.removed

    def test_record_field_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            data_records={
                "mod.cron": DataRecordDef(
                    xml_id="mod.cron",
                    model="ir.cron",
                    fields={"name": "Old Name", "interval_number": "1"},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            data_records={
                "mod.cron": DataRecordDef(
                    xml_id="mod.cron",
                    model="ir.cron",
                    fields={"name": "New Name", "interval_number": "1"},
                ),
            },
        )
        diff = engine.diff(old, new)
        dr = diff.data_record_diffs.modified["mod.cron"]
        assert "name" in dr.fields_changed
        assert dr.fields_changed["name"] == ("Old Name", "New Name")

    def test_record_field_added(self, engine):
        old = _make_snapshot(
            "17.0",
            data_records={
                "mod.cron": DataRecordDef(
                    xml_id="mod.cron",
                    model="ir.cron",
                    fields={"name": "Test"},
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            data_records={
                "mod.cron": DataRecordDef(
                    xml_id="mod.cron",
                    model="ir.cron",
                    fields={"name": "Test", "active": "True"},
                ),
            },
        )
        diff = engine.diff(old, new)
        assert "active" in diff.data_record_diffs.modified["mod.cron"].fields_added

    def test_record_noupdate_changed(self, engine):
        old = _make_snapshot(
            "17.0",
            data_records={
                "mod.cron": DataRecordDef(
                    xml_id="mod.cron",
                    model="ir.cron",
                    fields={"name": "Test"},
                    noupdate=False,
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            data_records={
                "mod.cron": DataRecordDef(
                    xml_id="mod.cron",
                    model="ir.cron",
                    fields={"name": "Test"},
                    noupdate=True,
                ),
            },
        )
        diff = engine.diff(old, new)
        assert diff.data_record_diffs.modified["mod.cron"].noupdate_changed == (False, True)


# ---------------------------------------------------------------------------
# Full integration
# ---------------------------------------------------------------------------


class TestFullDiff:
    def test_comprehensive_diff(self, engine):
        """Test that a diff across multiple dimensions works correctly."""
        old = _make_snapshot(
            "17.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={
                        "state": FieldDef(
                            name="state", field_type="Selection", selection_keys=["draft", "sent", "sale"]
                        ),
                        "note": FieldDef(name="note", field_type="Text"),
                    },
                    methods={
                        "action_confirm": MethodDef(
                            name="action_confirm",
                            parameters=[ParameterDef(name="self")],
                            calls_super=False,
                        ),
                    },
                ),
            },
            views={
                "sale.view_order_form": ViewDef(
                    xml_id="sale.view_order_form",
                    model="sale.order",
                    view_type="form",
                    arch='<form><field name="state"/><field name="note"/></form>',
                    field_references=["state", "note"],
                ),
            },
        )
        new = _make_snapshot(
            "18.0",
            models={
                "sale.order": ModelSnapshot(
                    name="sale.order",
                    fields={
                        "state": FieldDef(
                            name="state", field_type="Selection", selection_keys=["draft", "sale", "locked"]
                        ),
                        "note": FieldDef(name="note", field_type="Html"),
                    },
                    methods={
                        "action_confirm": MethodDef(
                            name="action_confirm",
                            parameters=[ParameterDef(name="self"), ParameterDef(name="force")],
                            calls_super=True,
                        ),
                    },
                ),
            },
            views={
                "sale.view_order_form": ViewDef(
                    xml_id="sale.view_order_form",
                    model="sale.order",
                    view_type="form",
                    arch='<form><field name="state"/></form>',
                    field_references=["state"],
                ),
            },
        )

        diff = engine.diff(old, new)

        # Model changes
        model_diff = diff.model_diffs.modified["sale.order"]

        # Selection: "sent" removed, "locked" added
        sel = model_diff.field_diffs.modified["state"].selection_keys_changed
        assert "sent" in sel.removed_keys
        assert "locked" in sel.added_keys

        # Field type change: Text -> Html
        assert model_diff.field_diffs.modified["note"].type_changed == ("Text", "Html")

        # Method: param added, super() added
        method_diff = model_diff.method_diffs.modified["action_confirm"]
        assert "force" in method_diff.params_added
        assert method_diff.super_call_added is True

        # View: note field removed
        view_diff = diff.view_diffs.modified["sale.view_order_form"]
        assert "note" in view_diff.fields_removed
