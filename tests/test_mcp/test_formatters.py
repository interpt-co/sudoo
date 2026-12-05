"""Unit tests for MCP formatters."""

from pathlib import Path

from sudoo.intelligence.db_introspect import (
    StudioAutomation,
    StudioCustomizations,
    StudioFieldDef,
    StudioServerAction,
    StudioViewDef,
)
from sudoo.intelligence.deep_diff import (
    ArchChange,
    FieldAttrDiff,
    FieldDiffs,
    FieldRenameDiff,
    MethodDiff,
    MethodDiffs,
    MethodRenameDiff,
    ModelDiff,
    ViewDiff,
)
from sudoo.intelligence.module_parser import (
    ControllerDef,
    DataRecordDef,
    DecoratorDef,
    FieldDef,
    ManifestData,
    MethodDef,
    ModelDef,
    ModuleInfo,
    ParameterDef,
    RouteDef,
    SecurityRule,
    ViewDef,
)
from sudoo.intelligence.runtime_checker import RuntimeCheckReport, RuntimeIssue
from sudoo.intelligence.snapshot import ModelSnapshot
from sudoo.intelligence.studio_analyzer import StudioAnalysisReport, StudioImpact, ViewSimplification
from sudoo.mcp.formatters import (
    format_business_summary,
    format_compound_summary,
    format_diff_summaries,
    format_field_diff,
    format_migration_report,
    format_model_diff,
    format_model_snapshot,
    format_module_info,
    format_module_summaries,
    format_resolved_view,
    format_runtime_check,
    format_snapshot_health,
    format_studio_analysis,
    format_studio_introspection,
    format_studio_simplifications,
    format_view_diff,
)
from sudoo.migration.analyzer import MigrationImpact, MigrationReport

# ---------------------------------------------------------------------------
# format_migration_report
# ---------------------------------------------------------------------------


class TestFormatMigrationReport:
    def test_empty_report(self):
        report = MigrationReport(module_name="my_module", from_version="18.0", to_version="19.0")
        result = format_migration_report(report)
        assert "my_module" in result
        assert "18.0" in result
        assert "19.0" in result
        assert "No migration impacts detected" in result

    def test_report_with_impacts(self):
        report = MigrationReport(
            module_name="sale_custom",
            from_version="17.0",
            to_version="18.0",
            impacts=[
                MigrationImpact(
                    category="field_rename",
                    severity="high",
                    description="Field sale.order.old_field renamed to new_field",
                    file="models/sale.py",
                    line=42,
                    auto_fixable=True,
                    fix_description="Update reference",
                ),
                MigrationImpact(
                    category="view_change",
                    severity="medium",
                    description="View uses deprecated <tree> tag",
                    file="views/sale.xml",
                    auto_fixable=True,
                    fix_description="Replace <tree> with <list>",
                ),
                MigrationImpact(
                    category="manifest",
                    severity="low",
                    description="Version needs update",
                    auto_fixable=False,
                ),
            ],
        )
        result = format_migration_report(report)
        assert "HIGH (1)" in result
        assert "MEDIUM (1)" in result
        assert "LOW (1)" in result
        assert "[auto-fix]" in result
        assert "[manual]" in result
        assert "field_rename" in result
        assert "models/sale.py:42" in result
        assert "3 impacts" in result
        assert "2 auto-fixable" in result


# ---------------------------------------------------------------------------
# format_model_diff
# ---------------------------------------------------------------------------


class TestFormatModelDiff:
    def test_field_changes(self):
        diff = ModelDiff(
            name="sale.order",
            field_diffs=FieldDiffs(
                added=["new_field", "id"],  # id should be filtered
                removed=["old_field", "create_uid"],  # create_uid should be filtered
                modified={
                    "state": FieldAttrDiff(
                        field_name="state",
                        required_changed=(False, True),
                    ),
                },
            ),
        )
        result = format_model_diff("sale.order", diff)
        assert "sale.order" in result
        assert "`new_field`" in result
        assert "`old_field`" in result
        assert "`state`" in result
        assert "required" in result
        # Trivial fields should be filtered out
        assert "`id`" not in result
        assert "`create_uid`" not in result

    def test_method_changes(self):
        diff = ModelDiff(
            name="sale.order",
            method_diffs=MethodDiffs(
                added=["action_confirm_new"],
                removed=["action_confirm_old"],
                renamed=[MethodRenameDiff(old="compute_total", new="_compute_total")],
                modified={
                    "action_done": MethodDiff(
                        name="action_done",
                        signature_changed=True,
                        params_added=["force"],
                        super_call_removed=True,
                        body_changed=True,
                    ),
                },
            ),
        )
        result = format_model_diff("sale.order", diff)
        assert "action_confirm_new" in result
        assert "action_confirm_old" in result
        assert "compute_total" in result
        assert "_compute_total" in result
        assert "action_done" in result
        assert "+params" in result
        assert "-super()" in result

    def test_field_renames(self):
        diff = ModelDiff(
            name="sale.order",
            field_diffs=FieldDiffs(
                renamed=[FieldRenameDiff(old="x_field", new="y_field", confidence=0.85)],
            ),
        )
        result = format_model_diff("sale.order", diff)
        assert "x_field" in result
        assert "y_field" in result
        assert "85%" in result

    def test_inheritance_changes(self):
        diff = ModelDiff(
            name="sale.order",
            inherit_changed=(["sale.order"], ["sale.order", "mail.thread"]),
        )
        result = format_model_diff("sale.order", diff)
        assert "Inheritance" in result
        assert "mail.thread" in result

    def test_empty_diff(self):
        diff = ModelDiff(name="sale.order")
        result = format_model_diff("sale.order", diff)
        assert "sale.order" in result


# ---------------------------------------------------------------------------
# format_field_diff
# ---------------------------------------------------------------------------


class TestFormatFieldDiff:
    def test_added_field(self):
        new_field = FieldDef(name="state", field_type="Selection", required=True, selection_keys=["draft", "done"])
        result = format_field_diff("sale.order", "state", None, new_field)
        assert "Added" in result
        assert "Selection" in result
        assert "required" in result

    def test_removed_field(self):
        old_field = FieldDef(name="old_field", field_type="Char", string="Old Field")
        result = format_field_diff("sale.order", "old_field", old_field, None)
        assert "Removed" in result
        assert "Char" in result

    def test_modified_field(self):
        old_field = FieldDef(name="amount", field_type="Float", required=False)
        new_field = FieldDef(name="amount", field_type="Monetary", required=True)
        attr_diff = FieldAttrDiff(
            field_name="amount",
            type_changed=("Float", "Monetary"),
            required_changed=(False, True),
        )
        result = format_field_diff("sale.order", "amount", old_field, new_field, attr_diff)
        assert "Float" in result
        assert "Monetary" in result
        assert "required" in result

    def test_not_found(self):
        result = format_field_diff("sale.order", "missing", None, None)
        assert "not found" in result

    def test_no_changes(self):
        old_field = FieldDef(name="name", field_type="Char")
        new_field = FieldDef(name="name", field_type="Char")
        result = format_field_diff("sale.order", "name", old_field, new_field)
        assert "No attribute changes" in result


# ---------------------------------------------------------------------------
# format_view_diff
# ---------------------------------------------------------------------------


class TestFormatViewDiff:
    def test_view_diff_with_changes(self):
        diff = ViewDiff(
            xml_id="sale.view_order_form",
            model_changed=None,
            fields_added=["new_field"],
            fields_removed=["old_field"],
            arch_changed=True,
            arch_structural_changes=[
                ArchChange(
                    change_type="element_added",
                    xpath="/form/sheet/group",
                    element_tag="field",
                    new_value='<field name="new_field">',
                ),
                ArchChange(
                    change_type="element_removed",
                    xpath="/form/sheet/group",
                    element_tag="field",
                    old_value='<field name="old_field">',
                ),
            ],
        )
        result = format_view_diff("sale.view_order_form", diff)
        assert "sale.view_order_form" in result
        assert "new_field" in result
        assert "old_field" in result
        assert "Structural Changes" in result

    def test_view_type_changed(self):
        diff = ViewDiff(
            xml_id="sale.view_order_tree",
            type_changed=("tree", "list"),
        )
        result = format_view_diff("sale.view_order_tree", diff)
        assert "tree" in result
        assert "list" in result


# ---------------------------------------------------------------------------
# format_resolved_view
# ---------------------------------------------------------------------------


class TestFormatResolvedView:
    def test_resolved_view(self):
        arch = '<form string="Sale Order"><sheet><field name="name"/></sheet></form>'
        chain = ["sale.view_order_form", "sale_custom.inherit_order_form"]
        result = format_resolved_view("sale.view_order_form", arch, chain)
        assert "sale.view_order_form" in result
        assert "Inheritance Chain" in result
        assert "base" in result
        assert "inherit #1" in result
        assert "```xml" in result
        assert "Sale Order" in result

    def test_empty_arch(self):
        result = format_resolved_view("test.view", "", [])
        assert "(empty)" in result


# ---------------------------------------------------------------------------
# format_model_snapshot
# ---------------------------------------------------------------------------


class TestFormatModelSnapshot:
    def test_model_snapshot(self):
        model = ModelSnapshot(
            name="sale.order",
            fields={
                "name": FieldDef(name="name", field_type="Char", string="Order Reference", required=True),
                "partner_id": FieldDef(
                    name="partner_id", field_type="Many2one", comodel_name="res.partner", required=True
                ),
                "state": FieldDef(
                    name="state",
                    field_type="Selection",
                    selection_keys=["draft", "sale", "done", "cancel"],
                ),
                "amount_total": FieldDef(
                    name="amount_total", field_type="Monetary", compute="_compute_amounts", store=True
                ),
                # Trivial fields that should be filtered
                "id": FieldDef(name="id", field_type="Integer"),
                "create_uid": FieldDef(name="create_uid", field_type="Many2one", comodel_name="res.users"),
                "write_date": FieldDef(name="write_date", field_type="Datetime"),
            },
            methods={
                "action_confirm": MethodDef(
                    name="action_confirm",
                    parameters=[ParameterDef(name="self", kind="positional")],
                    decorators=[],
                    calls_super=True,
                ),
                "_compute_amounts": MethodDef(
                    name="_compute_amounts",
                    parameters=[ParameterDef(name="self", kind="positional")],
                    decorators=[
                        DecoratorDef(
                            name="api.depends",
                            args=["'order_line.price_total'"],
                            raw="api.depends('order_line.price_total')",
                        )
                    ],
                ),
            },
            inherit_chain=["sale.order"],
            inherits_map={},
            source_modules=["sale"],
        )
        result = format_model_snapshot(model)
        assert "sale.order" in result
        assert "Fields" in result
        assert "`name`" in result
        assert "`partner_id`" in result
        assert "Methods" in result
        assert "action_confirm" in result
        assert "_compute_amounts" in result
        assert "api.depends" in result
        # Trivial fields should be filtered
        assert "| `id`" not in result
        assert "| `create_uid`" not in result
        assert "| `write_date`" not in result

    def test_empty_model(self):
        model = ModelSnapshot(name="empty.model")
        result = format_model_snapshot(model)
        assert "empty.model" in result
        assert "Fields" not in result
        assert "Methods" not in result


# ---------------------------------------------------------------------------
# format_module_info
# ---------------------------------------------------------------------------


class TestFormatModuleInfo:
    def test_complete_module(self):
        info = ModuleInfo(
            name="sale_custom",
            path=Path("/tmp/sale_custom"),
            manifest=ManifestData(
                name="Sale Custom",
                version="18.0.1.0.0",
                depends=["sale", "account"],
                summary="Custom sale module",
                license="LGPL-3",
            ),
            models={
                "sale.order": ModelDef(
                    name="sale.order",
                    inherit=["sale.order"],
                    fields={"x_custom": FieldDef(name="x_custom", field_type="Char")},
                    methods=["action_custom"],
                ),
            },
            views=[
                ViewDef(
                    xml_id="sale_custom.view_order_form",
                    model="sale.order",
                    view_type="form",
                    arch="<form/>",
                    inherit_id="sale.view_order_form",
                ),
            ],
            security_rules=[
                SecurityRule(
                    id="access_sale_order_custom",
                    model="sale.order",
                    group="base.group_user",
                    perm_read=True,
                    perm_write=True,
                    perm_create=True,
                    perm_unlink=False,
                ),
            ],
            controllers={
                "SaleController": ControllerDef(
                    name="SaleController",
                    routes={"get_orders": RouteDef(name="get_orders", route=["/api/orders"])},
                ),
            },
            data_records=[
                DataRecordDef(xml_id="sale_custom.cron_sync", model="ir.cron"),
            ],
        )
        result = format_module_info(info)
        assert "sale_custom" in result
        assert "18.0.1.0.0" in result
        assert "sale, account" in result
        assert "**Type**: Full module" in result
        assert "Models" in result
        assert "sale.order" in result
        assert "Views" in result
        assert "sale_custom.view_order_form" in result
        assert "Controllers" in result
        assert "SaleController" in result
        assert "Security Rules" in result
        assert "R/W/C" in result
        assert "Data Records" in result
        assert "ir.cron" in result

    def test_minimal_module(self):
        info = ModuleInfo(
            name="tiny_module",
            path=Path("/tmp/tiny"),
            manifest=ManifestData(name="Tiny", version="18.0.1.0.0"),
        )
        result = format_module_info(info)
        assert "tiny_module" in result
        assert "Models" not in result

    def test_saas_module(self):
        info = ModuleInfo(
            name="saas_custom",
            path=Path("/tmp/saas_custom"),
            manifest=ManifestData(
                name="SaaS Custom",
                version="18.0.1.0.0",
                depends=["sale"],
            ),
            views=[
                ViewDef(
                    xml_id="saas_custom.view_order_form",
                    model="sale.order",
                    view_type="form",
                    arch="<form/>",
                    inherit_id="sale.view_order_form",
                ),
            ],
            module_type="saas",
        )
        result = format_module_info(info)
        assert "**Type**: SaaS module" in result
        assert "no Python code is allowed" in result
        assert "static content" in result
        assert "empty `__init__.py`" in result


# ---------------------------------------------------------------------------
# format_studio_introspection
# ---------------------------------------------------------------------------


class TestFormatStudioIntrospection:
    def test_empty_studio(self):
        studio = StudioCustomizations(database="test_db", odoo_version="18.0")
        result = format_studio_introspection(studio)
        assert "test_db" in result
        assert "18.0" in result
        assert "No Studio customizations found" in result

    def test_studio_with_records(self):
        studio = StudioCustomizations(
            database="my_db",
            odoo_version="18.0",
            fields=[
                StudioFieldDef(name="x_studio_custom", model="sale.order", field_type="Char"),
                StudioFieldDef(name="x_studio_amount", model="sale.order", field_type="Float"),
            ],
            views=[
                StudioViewDef(
                    db_id=1,
                    name="studio_view",
                    model="sale.order",
                    view_type="form",
                    arch_db="<form/>",
                    inherit_xml_id="sale.view_order_form",
                    xml_id="studio.view_1",
                ),
            ],
            server_actions=[
                StudioServerAction(
                    db_id=1,
                    name="Test Action",
                    model_name="sale.order",
                    state="code",
                    xml_id="studio.action_1",
                ),
            ],
            automations=[
                StudioAutomation(
                    db_id=1,
                    name="Auto Test",
                    model_name="sale.order",
                    trigger="on_write",
                    trigger_field_names=["state"],
                    xml_id="studio.auto_1",
                ),
            ],
        )
        result = format_studio_introspection(studio)
        assert "my_db" in result
        assert "Studio Fields (2)" in result
        assert "sale.order" in result
        assert "Studio Views (1)" in result
        assert "Server Actions (1)" in result
        assert "Automations (1)" in result
        assert "x_studio_custom" in result


# ---------------------------------------------------------------------------
# format_studio_analysis
# ---------------------------------------------------------------------------


class TestFormatStudioAnalysis:
    def test_empty_report(self):
        report = StudioAnalysisReport(
            database="test_db",
            from_version="18.0",
            to_version="19.0",
            total_studio_records=5,
        )
        result = format_studio_analysis(report)
        assert "test_db" in result
        assert "18.0" in result
        assert "19.0" in result
        assert "No migration impacts detected" in result

    def test_report_with_impacts(self):
        report = StudioAnalysisReport(
            database="test_db",
            from_version="18.0",
            to_version="19.0",
            total_studio_records=10,
            impacts=[
                StudioImpact(
                    category="broken_xpath",
                    severity="critical",
                    record_type="view",
                    record_id="studio.view_1",
                    description="Parent view removed",
                    fix_suggestion="Remove this view",
                    root_cause="View no longer exists",
                ),
                StudioImpact(
                    category="broken_field_ref",
                    severity="high",
                    record_type="field",
                    record_id="sale.order.x_studio_old",
                    description="Field old_field not found",
                    handled_by_upgrade=True,
                ),
                StudioImpact(
                    category="broken_domain",
                    severity="medium",
                    record_type="window_action",
                    record_id="studio.action_1",
                    description="Domain references removed field",
                ),
            ],
        )
        result = format_studio_analysis(report)
        assert "CRITICAL (1)" in result
        assert "HIGH (1)" in result
        assert "MEDIUM (1)" in result
        assert "broken_xpath" in result
        assert "handled by upgrade" in result
        assert "Fix:" in result
        assert "Cause:" in result


# ---------------------------------------------------------------------------
# format_runtime_check
# ---------------------------------------------------------------------------


class TestFormatRuntimeCheck:
    def test_empty_report(self):
        report = RuntimeCheckReport(
            database="test_db",
            odoo_version="18.0",
            views_checked=10,
            rules_checked=5,
            actions_checked=3,
        )
        result = format_runtime_check(report)
        assert "test_db" in result
        assert "18.0" in result
        assert "No runtime issues detected" in result
        assert "Views checked: 10" in result

    def test_report_with_issues(self):
        report = RuntimeCheckReport(
            database="test_db",
            odoo_version="18.0",
            issues=[
                RuntimeIssue(
                    category="broken_view",
                    severity="high",
                    table="ir_ui_view",
                    record_id=1,
                    record_identifier="studio.view_1",
                    description="XPath does not match parent",
                    fix_suggestion="Update the xpath",
                ),
                RuntimeIssue(
                    category="invalid_domain",
                    severity="medium",
                    table="ir_act_window",
                    record_id=2,
                    record_identifier="studio.action_1",
                    description="Domain references nonexistent field",
                ),
            ],
            views_checked=10,
        )
        result = format_runtime_check(report)
        assert "Broken View (1)" in result
        assert "Invalid Domain (1)" in result
        assert "studio.view_1" in result
        assert "Fix:" in result
        assert "Total: 2 issues" in result


# ---------------------------------------------------------------------------
# format_studio_simplifications
# ---------------------------------------------------------------------------


class TestFormatStudioSimplifications:
    def test_empty_simplifications(self):
        report = StudioAnalysisReport(
            database="test_db",
            from_version="18.0",
            to_version="19.0",
        )
        result = format_studio_simplifications(report)
        assert "test_db" in result
        assert "No simplification opportunities found" in result

    def test_with_simplifications(self):
        report = StudioAnalysisReport(
            database="test_db",
            from_version="18.0",
            to_version="19.0",
            simplifications=[
                ViewSimplification(
                    view_id="studio.view_1",
                    view_model="sale.order",
                    simplification_type="redundant_xpath",
                    description="XPath used 3 times",
                    current_fragment="//field[@name='name']",
                    can_auto_fix=True,
                ),
                ViewSimplification(
                    view_id="studio.view_2",
                    view_model="res.partner",
                    simplification_type="dead_xpath",
                    description="XPath does not match",
                    current_fragment="//field[@name='gone']",
                ),
            ],
        )
        result = format_studio_simplifications(report)
        assert "Redundant Xpath (1)" in result
        assert "Dead Xpath (1)" in result
        assert "auto-fixable" in result
        assert "Total: 2 opportunities (1 auto-fixable)" in result


# ---------------------------------------------------------------------------
# format_business_summary
# ---------------------------------------------------------------------------


class TestFormatBusinessSummary:
    def test_full_summary(self):
        from sudoo.intelligence.summarizer import BusinessSummary

        summary = BusinessSummary(
            target_type="method",
            target_key="sale.order.action_confirm",
            goal="Confirms the sale order by validating and marking it as sold.",
            details=["Validates required fields", "Triggers stock reservation"],
            rationale="Central workflow action in the sale module.",
            odoo_patterns=["workflow state machine"],
            content_hash="abc123",
            source_version="18.0",
        )
        result = format_business_summary(summary)
        assert "sale.order.action_confirm" in result
        assert "method" in result
        assert "18.0" in result
        assert "Goal" in result
        assert "Confirms the sale order" in result
        assert "Details" in result
        assert "Validates required fields" in result
        assert "Rationale" in result
        assert "Central workflow" in result
        assert "Odoo Patterns" in result
        assert "workflow state machine" in result

    def test_minimal_summary(self):
        from sudoo.intelligence.summarizer import BusinessSummary

        summary = BusinessSummary(
            target_type="field",
            target_key="sale.order.name",
            goal="Standard Char field.",
        )
        result = format_business_summary(summary)
        assert "sale.order.name" in result
        assert "Goal" in result
        assert "Details" not in result  # empty details omitted


# ---------------------------------------------------------------------------
# format_compound_summary
# ---------------------------------------------------------------------------


class TestFormatCompoundSummary:
    def test_compound_summary(self):
        from sudoo.intelligence.summarizer import BusinessSummary, ChainLink, CompoundSummary

        compound = CompoundSummary(
            target_type="method",
            target_key="sale.order.action_confirm",
            chain=[
                ChainLink(
                    summary=BusinessSummary(
                        target_type="method",
                        target_key="sale.order.action_confirm",
                        goal="Base confirmation logic.",
                        content_hash="h1",
                    ),
                    relation="base",
                    source_module="sale",
                ),
                ChainLink(
                    summary=BusinessSummary(
                        target_type="method",
                        target_key="sale.order.action_confirm",
                        goal="Adds manager approval step.",
                        content_hash="h2",
                    ),
                    relation="super_override",
                    source_module="sale_custom",
                ),
            ],
            composed_goal="Full confirm with approval.",
            composed_details=["Base validates", "Extension adds approval"],
            composed_rationale="Complete workflow.",
            chain_narrative="The base confirms, then the extension adds approval.",
        )
        result = format_compound_summary(compound)
        assert "sale.order.action_confirm" in result
        assert "Chain" in result
        assert "base" in result.lower()
        assert "super_override" in result
        assert "sale_custom" in result
        assert "Narrative" in result
        assert "approval" in result

    def test_empty_compound(self):
        from sudoo.intelligence.summarizer import CompoundSummary

        compound = CompoundSummary(target_type="method", target_key="test")
        result = format_compound_summary(compound)
        assert "test" in result


# ---------------------------------------------------------------------------
# format_module_summaries
# ---------------------------------------------------------------------------


class TestFormatModuleSummaries:
    def test_module_summaries(self):
        from sudoo.intelligence.summarizer import BusinessSummary

        summaries = [
            BusinessSummary(
                target_type="model",
                target_key="sale.order",
                goal="Manages sale orders.",
                details=["Tracks order state", "Computes totals"],
            ),
            BusinessSummary(
                target_type="method",
                target_key="sale.order.action_confirm",
                goal="Confirms the order.",
            ),
            BusinessSummary(
                target_type="view",
                target_key="sale.view_order_form",
                goal="Main sale order form.",
            ),
        ]
        result = format_module_summaries("sale_custom", summaries)
        assert "sale_custom" in result
        assert "Models (1)" in result
        assert "Methods (1)" in result
        assert "Views (1)" in result
        assert "Manages sale orders" in result

    def test_empty_summaries(self):
        result = format_module_summaries("empty_module", [])
        assert "empty_module" in result
        assert "No summaries generated" in result


# ---------------------------------------------------------------------------
# format_diff_summaries
# ---------------------------------------------------------------------------


class TestFormatDiffSummaries:
    def test_diff_summaries(self):
        from sudoo.intelligence.summarizer import BusinessSummary

        old_sum = BusinessSummary(
            target_type="method",
            target_key="sale.order.action_confirm",
            goal="Simple confirmation.",
        )
        new_sum = BusinessSummary(
            target_type="method",
            target_key="sale.order.action_confirm",
            goal="Confirmation with validation.",
        )
        changes = [
            ("sale.order.action_confirm()", old_sum, new_sum),
            (
                "sale.order.new_method()",
                None,
                BusinessSummary(
                    target_type="method",
                    target_key="new_method",
                    goal="New feature.",
                ),
            ),
            (
                "sale.order.old_method()",
                BusinessSummary(
                    target_type="method",
                    target_key="old_method",
                    goal="Old feature.",
                ),
                None,
            ),
        ]
        result = format_diff_summaries("sale.order", "18.0", "19.0", changes)
        assert "sale.order" in result
        assert "18.0" in result
        assert "19.0" in result
        assert "Before" in result
        assert "After" in result
        assert "Added" in result
        assert "Removed" in result

    def test_empty_changes(self):
        result = format_diff_summaries("sale.order", "18.0", "19.0", [])
        assert "No business logic changes" in result


# ---------------------------------------------------------------------------
# format_snapshot_health
# ---------------------------------------------------------------------------


class TestSnapshotHealthFormatter:
    def test_format_healthy_snapshot(self):
        result = format_snapshot_health(
            version="18.0",
            cache_file=Path("/tmp/cache/18.0.json"),
            format_version=2,
            file_age_days=3.5,
            file_size_mb=42.1,
            model_count=500,
            total_fields=15000,
            view_count=2000,
            controller_count=100,
            data_record_count=500,
            module_count=80,
            empty_models=[],
            top_models=[
                ("sale.order", 120),
                ("account.move", 110),
                ("stock.move", 90),
                ("purchase.order", 85),
                ("mrp.production", 80),
            ],
            empty_arch_views=0,
            orphaned_inherits=0,
            source_available=True,
            source_path="/opt/odoo/18.0",
        )
        assert "Snapshot Health: 18.0" in result
        assert "500" in result  # model count
        assert "All models have fields" in result
        assert "sale.order" in result
        assert "v2" in result

    def test_format_unhealthy_snapshot(self):
        result = format_snapshot_health(
            version="17.0",
            cache_file=Path("/tmp/cache/17.0.json"),
            format_version=1,
            file_age_days=90.0,
            file_size_mb=10.0,
            model_count=300,
            total_fields=8000,
            view_count=1500,
            controller_count=50,
            data_record_count=200,
            module_count=60,
            empty_models=["res.fake", "account.broken", "sale.bad"],
            top_models=[("sale.order", 100)],
            empty_arch_views=10,
            orphaned_inherits=5,
            source_available=False,
            source_path="",
        )
        assert "3 models with 0 fields" in result
        assert "10 views with empty arch" in result
        assert "5 orphaned inherit views" in result
        assert "v1 (legacy)" in result


# format_migration_plan
# ---------------------------------------------------------------------------


class TestMigrationPlanFormatter:
    def test_format_with_actions(self):
        from sudoo.mcp.formatters import format_migration_plan

        actions = [
            {
                "severity": "critical",
                "category": "field_rename",
                "summary": "sale.order.line.tax_id renamed to tax_ids",
                "locations": ["models/sale.py:45"],
                "action": "Update all references from tax_id to tax_ids",
                "script_hint": "code-only",
            },
            {
                "severity": "info",
                "category": "element_rename",
                "summary": "<tree> should be <list>",
                "locations": ["views/order_list.xml:10"],
                "action": "Rename <tree> to <list>",
                "script_hint": "none",
            },
        ]
        result = format_migration_plan("my_module", "17.0", "18.0", actions)
        assert "Migration Plan: `my_module`" in result
        assert "tax_id" in result
        assert "Critical" in result
        assert "models/sale.py:45" in result
        assert "Total: 2 actions" in result

    def test_format_no_actions(self):
        from sudoo.mcp.formatters import format_migration_plan

        result = format_migration_plan("clean_module", "18.0", "19.0", [])
        assert "No migration actions detected" in result

    def test_format_severity_grouping(self):
        from sudoo.mcp.formatters import format_migration_plan

        actions = [
            {
                "severity": "warning",
                "category": "field_attribute_change",
                "summary": "field attrs changed",
                "locations": [],
                "action": "Review field",
                "script_hint": "code-only",
            },
            {
                "severity": "critical",
                "category": "field_removal",
                "summary": "field removed",
                "locations": ["models/res_partner.py:12"],
                "action": "Remove field usage",
                "script_hint": "post-migrate",
            },
        ]
        result = format_migration_plan("test_module", "16.0", "17.0", actions)
        # critical should appear before warning in output
        assert result.index("Critical") < result.index("Warning")
        assert "Total: 2 actions" in result
        assert "1 critical" in result
        assert "1 warning" in result

    def test_format_script_hint_none_not_shown(self):
        from sudoo.mcp.formatters import format_migration_plan

        actions = [
            {
                "severity": "info",
                "category": "element_rename",
                "summary": "<tree> renamed to <list>",
                "locations": [],
                "action": "Rename element",
                "script_hint": "none",
            },
        ]
        result = format_migration_plan("mod", "18.0", "19.0", actions)
        assert "Migration script:" not in result

    def test_format_next_steps_footer(self):
        from sudoo.mcp.formatters import format_migration_plan

        result = format_migration_plan("mod", "18.0", "19.0", [])
        assert "generate_migration_script" in result
        assert "diff_model" in result
