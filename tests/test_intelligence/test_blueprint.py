"""Tests for the blueprint engine."""

import pytest

from sudoo.intelligence.blueprint import (
    EntityExtraction,
    _detect_task_type,
    _extract_domain_keyword,
    build_blueprint,
    extract_entities_keyword,
    find_similar_module,
)
from sudoo.intelligence.module_parser import DataRecordDef, DecoratorDef, FieldDef, MethodDef, ParameterDef, ViewDef
from sudoo.intelligence.snapshot import ModelSnapshot, ModuleManifest, VersionSnapshot
from sudoo.intelligence.view_resolver import ViewResolver


@pytest.fixture
def sample_snapshot():
    """Build a minimal VersionSnapshot for testing."""
    snap = VersionSnapshot(version="18.0")

    # sale.order model
    snap.models["sale.order"] = ModelSnapshot(
        name="sale.order",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
            "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
            "order_line": FieldDef(name="order_line", field_type="One2many", comodel_name="sale.order.line"),
            "state": FieldDef(name="state", field_type="Selection", selection_keys=["draft", "sale", "done"]),
            "amount_total": FieldDef(name="amount_total", field_type="Monetary", compute="_compute_amount"),
            "old_field": FieldDef(name="old_field", field_type="Char"),
        },
        methods={
            "action_confirm": MethodDef(
                name="action_confirm",
                parameters=[ParameterDef(name="self")],
                decorators=[],
            ),
            "_compute_amount": MethodDef(
                name="_compute_amount",
                parameters=[ParameterDef(name="self")],
                decorators=[DecoratorDef(name="api.depends", args=["order_line.price_total"])],
            ),
            "old_method": MethodDef(
                name="old_method",
                parameters=[ParameterDef(name="self")],
            ),
        },
        source_modules=["sale"],
        inherit_chain=["sale.order"],
    )

    # sale.order.line model
    snap.models["sale.order.line"] = ModelSnapshot(
        name="sale.order.line",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
            "order_id": FieldDef(name="order_id", field_type="Many2one", comodel_name="sale.order"),
            "product_id": FieldDef(name="product_id", field_type="Many2one", comodel_name="product.product"),
            "price_unit": FieldDef(name="price_unit", field_type="Float"),
            "discount": FieldDef(name="discount", field_type="Float"),
        },
        source_modules=["sale"],
    )

    # res.partner model
    snap.models["res.partner"] = ModelSnapshot(
        name="res.partner",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
            "email": FieldDef(name="email", field_type="Char"),
        },
        source_modules=["base"],
    )

    # product.product model
    snap.models["product.product"] = ModelSnapshot(
        name="product.product",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
        },
        source_modules=["product"],
    )

    # purchase.order model
    snap.models["purchase.order"] = ModelSnapshot(
        name="purchase.order",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
            "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
        },
        source_modules=["purchase"],
    )

    # account.move model
    snap.models["account.move"] = ModelSnapshot(
        name="account.move",
        fields={
            "name": FieldDef(name="name", field_type="Char"),
        },
        source_modules=["account"],
    )

    # Modules
    snap.modules["sale"] = ModuleManifest(name="Sales", version="18.0.1.0.0", depends=["base", "product"])
    snap.modules["purchase"] = ModuleManifest(name="Purchase", version="18.0.1.0.0", depends=["base", "product"])
    snap.modules["base"] = ModuleManifest(name="Base", version="18.0.1.0.0", depends=[])
    snap.modules["product"] = ModuleManifest(name="Product", version="18.0.1.0.0", depends=["base"])
    snap.modules["account"] = ModuleManifest(name="Accounting", version="18.0.1.0.0", depends=["base"])
    snap.modules["sale_discount"] = ModuleManifest(name="Sale Discount", version="18.0.1.0.0", depends=["sale"])

    # Add sale_discount as an extension module for sale.order
    snap.models["sale.order"].source_modules.append("sale_discount")

    # Views
    snap.views["sale.view_order_form"] = ViewDef(
        xml_id="sale.view_order_form",
        model="sale.order",
        view_type="form",
        arch='<form><field name="name"/><field name="partner_id"/></form>',
    )
    snap.views["sale.view_order_list"] = ViewDef(
        xml_id="sale.view_order_list",
        model="sale.order",
        view_type="tree",
        arch='<tree><field name="name"/></tree>',
    )

    # Data records
    snap.data_records["sale.ir_cron_sale"] = DataRecordDef(
        xml_id="sale.ir_cron_sale",
        model="ir.cron",
        fields={"model_id": "sale.order", "name": "Sale Order Cron"},
    )
    snap.data_records["mail.template_sale"] = DataRecordDef(
        xml_id="mail.template_sale",
        model="mail.template",
        fields={"model_id": "sale.order", "name": "Sale Confirmation"},
    )

    # Build view resolver
    snap.view_resolver = ViewResolver(list(snap.views.values()))

    return snap


class TestExtractEntitiesKeyword:
    """Tests for keyword-based entity extraction."""

    def test_direct_model_name(self, sample_snapshot):
        result = extract_entities_keyword("modify sale.order to add discount", sample_snapshot)
        assert "sale.order" in result.models

    def test_alias_matching(self, sample_snapshot):
        result = extract_entities_keyword("add discount to purchase orders", sample_snapshot)
        assert "purchase.order" in result.models

    def test_invoice_alias(self, sample_snapshot):
        result = extract_entities_keyword("add field to invoice", sample_snapshot)
        assert "account.move" in result.models

    def test_multiple_models(self, sample_snapshot):
        result = extract_entities_keyword("link sale.order and res.partner", sample_snapshot)
        assert "sale.order" in result.models
        assert "res.partner" in result.models

    def test_no_match(self, sample_snapshot):
        result = extract_entities_keyword("xyzzq blurfl quux", sample_snapshot)
        assert len(result.models) == 0

    def test_module_matching(self, sample_snapshot):
        result = extract_entities_keyword("extend the sale module", sample_snapshot)
        assert "sale" in result.modules

    def test_field_extraction(self, sample_snapshot):
        result = extract_entities_keyword("modify the discount field on sale.order.line", sample_snapshot)
        assert "sale.order.line" in result.models
        assert "discount" in result.suggested_fields

    def test_task_type_detection(self, sample_snapshot):
        result = extract_entities_keyword("create a new module for discounts", sample_snapshot)
        assert result.task_type == "new_module"

    def test_task_type_extend(self, sample_snapshot):
        result = extract_entities_keyword("add a field to sale.order", sample_snapshot)
        assert result.task_type == "extend_existing"

    def test_task_type_migrate(self, sample_snapshot):
        result = extract_entities_keyword("migrate the sale module from 17 to 18", sample_snapshot)
        assert result.task_type == "migrate"

    def test_task_type_fix(self, sample_snapshot):
        result = extract_entities_keyword("fix the bug in sale.order confirm", sample_snapshot)
        assert result.task_type == "fix"

    def test_similar_domain_extracted(self, sample_snapshot):
        result = extract_entities_keyword("add discount approval workflow", sample_snapshot)
        assert result.similar_domain == "discount"

    def test_caps_model_at_five(self, sample_snapshot):
        desc = "sale.order sale.order.line res.partner product.product purchase.order account.move"
        result = extract_entities_keyword(desc, sample_snapshot)
        assert len(result.models) <= 5


class TestDetectTaskType:
    def test_new_module(self):
        assert _detect_task_type("create module for billing") == "new_module"

    def test_extend(self):
        assert _detect_task_type("add field to orders") == "extend_existing"

    def test_migrate(self):
        assert _detect_task_type("migrate this to version 19") == "migrate"

    def test_fix(self):
        assert _detect_task_type("fix this broken view") == "fix"

    def test_report(self):
        assert _detect_task_type("generate a pdf report") == "report"

    def test_default(self):
        assert _detect_task_type("something unrecognized") == "extend_existing"


class TestExtractDomainKeyword:
    def test_known_keyword(self):
        assert _extract_domain_keyword("add a discount feature") == "discount"

    def test_shipping(self):
        assert _extract_domain_keyword("manage shipping and delivery") == "shipping"

    def test_fallback(self):
        result = _extract_domain_keyword("implement barcode scanning")
        assert result == "barcode"


class TestBuildBlueprint:
    def test_basic_blueprint(self, sample_snapshot):
        bp = build_blueprint(sample_snapshot, "add discount approval to sale.order")
        assert bp.version == "18.0"
        assert "sale.order" in bp.model_snapshots
        assert bp.extraction.task_type == "extend_existing"

    def test_related_models_populated(self, sample_snapshot):
        bp = build_blueprint(sample_snapshot, "modify sale.order")
        assert "sale.order" in bp.related_models
        neighbors = bp.related_models["sale.order"]
        assert "res.partner" in neighbors
        assert "sale.order.line" in neighbors

    def test_conventions_included(self, sample_snapshot):
        bp = build_blueprint(sample_snapshot, "modify sale.order")
        assert "Conventions" in bp.conventions

    def test_data_records_matching(self, sample_snapshot):
        bp = build_blueprint(sample_snapshot, "modify sale.order")
        xml_ids = [r.xml_id for r in bp.data_records]
        assert "sale.ir_cron_sale" in xml_ids or "mail.template_sale" in xml_ids

    def test_similar_module_found(self, sample_snapshot):
        bp = build_blueprint(sample_snapshot, "add discount to sale.order")
        assert bp.similar_module == "sale_discount"

    def test_unknown_model_warning(self, sample_snapshot):
        # Force extraction to include a non-existent model
        sample_snapshot.models.pop("sale.order")
        build_blueprint(sample_snapshot, "modify sale.order")
        # Should not crash

    def test_no_models_found(self, sample_snapshot):
        bp = build_blueprint(sample_snapshot, "do something generic")
        # Should not crash, just return empty blueprint
        assert bp.version == "18.0"

    def test_views_resolved(self, sample_snapshot):
        bp = build_blueprint(sample_snapshot, "extend sale.order")
        assert isinstance(bp.resolved_views, dict)


class TestFindSimilarModule:
    def test_finds_extension_module(self, sample_snapshot):
        extraction = EntityExtraction(
            models=["sale.order"],
            modules=[],
            task_type="extend_existing",
            suggested_fields=[],
            similar_domain="discount",
        )
        module, manifest = find_similar_module(sample_snapshot, extraction)
        assert module == "sale_discount"
        assert manifest is not None

    def test_no_models_returns_none(self, sample_snapshot):
        extraction = EntityExtraction(
            models=[],
            modules=[],
            task_type="new_module",
            suggested_fields=[],
            similar_domain="",
        )
        module, manifest = find_similar_module(sample_snapshot, extraction)
        assert module is None
        assert manifest is None

    def test_domain_keyword_matching(self, sample_snapshot):
        extraction = EntityExtraction(
            models=[],
            modules=[],
            task_type="new_module",
            suggested_fields=[],
            similar_domain="discount",
        )
        # sale_discount should match via domain keyword even without model extraction
        # But since models is empty, the model-based scoring won't fire.
        # The domain matching adds it though
        module, manifest = find_similar_module(sample_snapshot, extraction)
        assert module == "sale_discount"
