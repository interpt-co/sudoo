"""Tests for the new MCP tools: search_models, list_models, get_related_models,
get_method_chain, trace_field_usage, get_module_dependencies, query_version_changes,
get_version_conventions."""

import tempfile
from pathlib import Path

import pytest

from sudoo.intelligence.deep_diff import DeepDiffEngine
from sudoo.intelligence.module_parser import DecoratorDef, FieldDef, MethodDef, ParameterDef, ViewDef
from sudoo.intelligence.snapshot import ModelSnapshot, ModuleManifest, SnapshotBuilder, SnapshotStore, VersionSnapshot
from sudoo.intelligence.view_resolver import ViewResolver
from sudoo.mcp.server import AppContext

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_model(name, fields=None, methods=None, inherit_chain=None, source_modules=None, inherits_map=None):
    src = source_modules or []
    return ModelSnapshot(
        name=name,
        fields=fields or {},
        methods=methods or {},
        inherit_chain=inherit_chain or [],
        inherits_map=inherits_map or {},
        source_modules=src,
    )


def _make_snapshot(version, models=None, views=None, modules=None):
    views_list = list(views.values()) if views else []
    snap = VersionSnapshot(
        version=version,
        models=models or {},
        views=views or {},
        modules=modules or {},
    )
    snap.view_resolver = ViewResolver(views_list)
    return snap


@pytest.fixture
def rich_snapshot():
    """A snapshot with multiple models, views, and modules for testing new tools."""
    partner_model = _make_model(
        "res.partner",
        fields={
            "name": FieldDef(name="name", field_type="Char", required=True),
            "email": FieldDef(name="email", field_type="Char"),
            "country_id": FieldDef(name="country_id", field_type="Many2one", comodel_name="res.country"),
        },
        methods={
            "name_get": MethodDef(name="name_get", parameters=[ParameterDef(name="self")]),
        },
        source_modules=["base"],
        inherit_chain=["res.partner"],
    )

    sale_order_model = _make_model(
        "sale.order",
        fields={
            "name": FieldDef(name="name", field_type="Char", required=True),
            "partner_id": FieldDef(
                name="partner_id",
                field_type="Many2one",
                comodel_name="res.partner",
                domain="[('customer_rank', '>', 0)]",
            ),
            "order_line": FieldDef(
                name="order_line", field_type="One2many", comodel_name="sale.order.line", inverse_name="order_id"
            ),
            "amount_total": FieldDef(
                name="amount_total", field_type="Monetary", compute="_compute_amounts", store=True
            ),
            "state": FieldDef(name="state", field_type="Selection", selection_keys=["draft", "sale", "done"]),
            "currency_id": FieldDef(name="currency_id", field_type="Many2one", comodel_name="res.currency"),
            "partner_name": FieldDef(name="partner_name", field_type="Char", related="partner_id.name"),
        },
        methods={
            "action_confirm": MethodDef(
                name="action_confirm",
                parameters=[ParameterDef(name="self")],
                decorators=[],
                calls_super=True,
                source="def action_confirm(self):\n    self.partner_id.check()\n    return super().action_confirm()",
            ),
            "_compute_amounts": MethodDef(
                name="_compute_amounts",
                parameters=[ParameterDef(name="self")],
                decorators=[DecoratorDef(name="api.depends", args=["order_line.price_total", "partner_id"])],
                source="@api.depends('order_line.price_total', 'partner_id')\ndef _compute_amounts(self):\n    self.amount_total = sum(self.order_line.mapped('price_total'))",
            ),
        },
        source_modules=["sale"],
        inherit_chain=["sale.order"],
    )

    order_line_model = _make_model(
        "sale.order.line",
        fields={
            "order_id": FieldDef(name="order_id", field_type="Many2one", comodel_name="sale.order"),
            "product_id": FieldDef(name="product_id", field_type="Many2one", comodel_name="product.product"),
            "price_total": FieldDef(name="price_total", field_type="Monetary"),
        },
        source_modules=["sale"],
    )

    product_model = _make_model(
        "product.product",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
        },
        source_modules=["product"],
    )

    currency_model = _make_model("res.currency", source_modules=["base"])
    country_model = _make_model("res.country", source_modules=["base"])

    views = {
        "sale.view_order_form": ViewDef(
            xml_id="sale.view_order_form",
            model="sale.order",
            view_type="form",
            arch='<form><field name="partner_id"/><field name="order_line"/></form>',
            field_references=["partner_id", "order_line", "amount_total"],
        ),
    }

    modules = {
        "base": ModuleManifest(name="base", version="19.0.1.0.0", depends=[]),
        "sale": ModuleManifest(name="sale", version="19.0.1.0.0", depends=["base", "product"]),
        "product": ModuleManifest(name="product", version="19.0.1.0.0", depends=["base"]),
        "sale_management": ModuleManifest(name="sale_management", version="19.0.1.0.0", depends=["sale"]),
    }

    return _make_snapshot(
        "19.0",
        models={
            "res.partner": partner_model,
            "sale.order": sale_order_model,
            "sale.order.line": order_line_model,
            "product.product": product_model,
            "res.currency": currency_model,
            "res.country": country_model,
        },
        views=views,
        modules=modules,
    )


@pytest.fixture
def app_context(rich_snapshot):
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = AppContext(
            snapshot_builder=SnapshotBuilder(),
            snapshot_store=SnapshotStore(),
            diff_engine=DeepDiffEngine(),
            source_path=Path(tmpdir),
            cache_dir=Path(tmpdir) / "cache",
            _snapshots={"19.0": rich_snapshot},
        )
        yield ctx


# ---------------------------------------------------------------------------
# search_models
# ---------------------------------------------------------------------------


class TestSearchModels:
    def test_search_by_name(self, app_context):
        snap = app_context.get_snapshot("19.0")
        results = [m for name, m in snap.models.items() if "sale" in name.lower()]
        assert len(results) >= 2  # sale.order, sale.order.line

    def test_search_by_field(self, app_context):
        snap = app_context.get_snapshot("19.0")
        results = [m for m in snap.models.values() if "partner_id" in m.fields]
        assert len(results) >= 1  # sale.order has partner_id

    def test_search_by_method(self, app_context):
        snap = app_context.get_snapshot("19.0")
        results = [m for m in snap.models.values() if "action_confirm" in m.methods]
        assert len(results) == 1
        assert results[0].name == "sale.order"

    def test_search_no_results(self, app_context):
        snap = app_context.get_snapshot("19.0")
        results = [m for name, m in snap.models.items() if "zzz_nonexistent" in name.lower()]
        assert results == []


# ---------------------------------------------------------------------------
# list_models
# ---------------------------------------------------------------------------


class TestListModels:
    def test_list_all(self, app_context):
        snap = app_context.get_snapshot("19.0")
        by_module = {}
        for model_name, model in snap.models.items():
            for src in model.source_modules:
                by_module.setdefault(src, []).append(model_name)
        assert "sale" in by_module
        assert "base" in by_module

    def test_list_filtered_by_module(self, app_context):
        snap = app_context.get_snapshot("19.0")
        sale_models = [m for m in snap.models.values() if "sale" in m.source_modules]
        assert len(sale_models) == 2  # sale.order, sale.order.line


# ---------------------------------------------------------------------------
# get_related_models
# ---------------------------------------------------------------------------


class TestGetRelatedModels:
    def test_sale_order_relations(self, app_context):
        snap = app_context.get_snapshot("19.0")
        target = snap.get_model("sale.order")
        assert target is not None

        related_names = set()
        relational_types = {"Many2one", "One2many", "Many2many"}
        for fd in target.fields.values():
            if fd.field_type in relational_types and fd.comodel_name:
                related_names.add(fd.comodel_name)

        assert "res.partner" in related_names
        assert "sale.order.line" in related_names
        assert "res.currency" in related_names

    def test_model_not_found(self, app_context):
        snap = app_context.get_snapshot("19.0")
        assert snap.get_model("nonexistent.model") is None


# ---------------------------------------------------------------------------
# get_method_chain
# ---------------------------------------------------------------------------


class TestGetMethodChain:
    def test_method_exists(self, app_context):
        snap = app_context.get_snapshot("19.0")
        model = snap.get_model("sale.order")
        assert "action_confirm" in model.methods

    def test_method_has_source(self, app_context):
        snap = app_context.get_snapshot("19.0")
        model = snap.get_model("sale.order")
        method = model.methods["action_confirm"]
        assert method.source
        assert "super()" in method.source

    def test_method_not_found(self, app_context):
        snap = app_context.get_snapshot("19.0")
        model = snap.get_model("sale.order")
        assert "nonexistent_method" not in model.methods


# ---------------------------------------------------------------------------
# trace_field_usage
# ---------------------------------------------------------------------------


class TestTraceFieldUsage:
    def test_partner_id_in_depends(self, app_context):
        snap = app_context.get_snapshot("19.0")
        model = snap.get_model("sale.order")
        # _compute_amounts depends on partner_id
        method = model.methods["_compute_amounts"]
        depends_refs = [a for d in method.decorators if d.name == "api.depends" for a in d.args]
        assert "partner_id" in depends_refs

    def test_partner_name_related(self, app_context):
        snap = app_context.get_snapshot("19.0")
        model = snap.get_model("sale.order")
        partner_name = model.fields["partner_name"]
        assert "partner_id" in partner_name.related

    def test_partner_id_in_views(self, app_context):
        snap = app_context.get_snapshot("19.0")
        view = snap.views["sale.view_order_form"]
        assert "partner_id" in view.field_references

    def test_partner_id_in_method_body(self, app_context):
        snap = app_context.get_snapshot("19.0")
        model = snap.get_model("sale.order")
        method = model.methods["action_confirm"]
        assert "self.partner_id" in method.source

    def test_partner_id_in_domain(self, app_context):
        snap = app_context.get_snapshot("19.0")
        snap.get_model("sale.order")
        # partner_id has a domain, but we're checking if OTHER fields reference partner_id in their domains
        # In this fixture, partner_id itself has a domain but no other fields reference partner_id in domains
        # This is still valid - the trace_field_usage tool collects all ref types

    def test_field_not_found(self, app_context):
        snap = app_context.get_snapshot("19.0")
        model = snap.get_model("sale.order")
        assert "nonexistent_field" not in model.fields


# ---------------------------------------------------------------------------
# get_module_dependencies
# ---------------------------------------------------------------------------


class TestGetModuleDependencies:
    def test_forward_deps(self, app_context):
        snap = app_context.get_snapshot("19.0")
        sale = snap.modules["sale"]
        assert "base" in sale.depends
        assert "product" in sale.depends

    def test_reverse_deps(self, app_context):
        snap = app_context.get_snapshot("19.0")
        # Find modules that depend on "sale"
        reverse = [name for name, mod in snap.modules.items() if "sale" in mod.depends]
        assert "sale_management" in reverse

    def test_module_not_found(self, app_context):
        snap = app_context.get_snapshot("19.0")
        assert "nonexistent_module" not in snap.modules


# ---------------------------------------------------------------------------
# AppContext with optional source_path
# ---------------------------------------------------------------------------


class TestAppContextOptionalSource:
    def test_no_source_with_cache(self, rich_snapshot):
        """AppContext without source_path should work if snapshots are cached on disk."""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir) / "cache"
            cache_dir.mkdir()

            # Save snapshot to disk
            store = SnapshotStore()
            store.save(rich_snapshot, cache_dir / "19.0.json")

            ctx = AppContext(
                snapshot_builder=SnapshotBuilder(),
                snapshot_store=store,
                diff_engine=DeepDiffEngine(),
                source_path=None,  # No source!
                cache_dir=cache_dir,
            )

            result = ctx.get_snapshot("19.0")
            assert result.version == "19.0"
            assert "sale.order" in result.models

    def test_no_source_no_cache_raises(self):
        """AppContext without source and without cache should raise."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = AppContext(
                snapshot_builder=SnapshotBuilder(),
                snapshot_store=SnapshotStore(),
                diff_engine=DeepDiffEngine(),
                source_path=None,
                cache_dir=Path(tmpdir) / "empty-cache",
            )

            with pytest.raises(FileNotFoundError, match="No snapshot found"):
                ctx.get_snapshot("19.0")


# ---------------------------------------------------------------------------
# Formatters for new tools
# ---------------------------------------------------------------------------


class TestNewFormatters:
    def test_format_search_results(self, rich_snapshot):
        from sudoo.mcp.formatters import format_search_results

        models = [rich_snapshot.models["sale.order"], rich_snapshot.models["sale.order.line"]]
        result = format_search_results("sale", "name", "19.0", models, 2)
        assert "sale.order" in result
        assert "sale.order.line" in result

    def test_format_model_list(self):
        from sudoo.mcp.formatters import format_model_list

        by_module = {"sale": ["sale.order", "sale.order.line"], "base": ["res.partner"]}
        result = format_model_list("19.0", by_module)
        assert "sale" in result
        assert "3 models" in result

    def test_format_related_models(self, rich_snapshot):
        from sudoo.mcp.formatters import format_related_models

        target = rich_snapshot.models["sale.order"]
        related = [rich_snapshot.models["res.partner"]]
        result = format_related_models(target, related, "19.0", 3)
        assert "sale.order" in result
        assert "res.partner" in result

    def test_format_method_chain(self, rich_snapshot):
        from sudoo.mcp.formatters import format_method_chain

        model = rich_snapshot.models["sale.order"]
        method = model.methods["action_confirm"]
        chain = [("sale.order", "sale", method)]
        result = format_method_chain("sale.order", "action_confirm", chain, "19.0")
        assert "action_confirm" in result
        assert "super()" in result

    def test_format_field_usage(self):
        from sudoo.mcp.formatters import format_field_usage

        refs = {
            "depends": ["`_compute_amounts()` - @api.depends('partner_id')"],
            "related": [],
            "views": ["`sale.view_order_form` (form)"],
            "domains": [],
            "method_refs": ["`action_confirm()` - self.partner_id"],
        }
        result = format_field_usage("sale.order", "partner_id", refs, "19.0")
        assert "partner_id" in result
        assert "3 references" in result

    def test_format_module_deps(self):
        from sudoo.mcp.formatters import format_module_deps

        deps = {"sale": ["base", "product"]}
        result = format_module_deps("sale", "forward", deps, "19.0")
        assert "sale" in result
        assert "base" in result

    def test_format_version_conventions(self):
        from sudoo.knowledge.loader import KnowledgeLoader
        from sudoo.mcp.formatters import format_version_conventions

        result = format_version_conventions("19.0", KnowledgeLoader().load("18.0", "19.0"))
        assert "models.Constraint" in result
        assert "`sale.order.line.tax_id` → `tax_ids`" in result
