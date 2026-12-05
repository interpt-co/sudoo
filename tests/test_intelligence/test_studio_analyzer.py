"""Tests for Studio migration analyzer."""

import pytest

from sudoo.intelligence.db_introspect import (
    StudioAutomation,
    StudioCustomizations,
    StudioFieldDef,
    StudioFilter,
    StudioMailTemplate,
    StudioRecordRule,
    StudioServerAction,
    StudioViewDef,
    StudioWindowAction,
)
from sudoo.intelligence.deep_diff import DeepDiffEngine
from sudoo.intelligence.module_parser import FieldDef, MethodDef, ViewDef
from sudoo.intelligence.snapshot import ModelSnapshot, VersionSnapshot
from sudoo.intelligence.studio_analyzer import StudioAnalysisReport, StudioAnalyzer
from sudoo.intelligence.view_resolver import ViewResolver

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_model(name, fields=None, methods=None, inherit_chain=None):
    source_modules = ["_test"] if (fields or methods) else []
    return ModelSnapshot(
        name=name,
        fields=fields or {},
        methods=methods or {},
        inherit_chain=inherit_chain or [],
        inherits_map={},
        source_modules=source_modules,
    )


def _make_snapshot(version, models=None, views=None):
    views = views or {}
    views_list = list(views.values()) if views else []
    snap = VersionSnapshot(
        version=version,
        models=models or {},
        views=views,
    )
    snap.view_resolver = ViewResolver(views_list)
    return snap


@pytest.fixture
def from_snapshot():
    """v18 snapshot."""
    return _make_snapshot(
        "18.0",
        models={
            "sale.order": _make_model(
                "sale.order",
                fields={
                    "name": FieldDef(name="name", field_type="Char"),
                    "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                    "date_order": FieldDef(name="date_order", field_type="Datetime"),
                    "state": FieldDef(name="state", field_type="Selection"),
                    "old_field": FieldDef(name="old_field", field_type="Float"),
                },
                methods={
                    "action_confirm": MethodDef(name="action_confirm"),
                    "action_cancel": MethodDef(name="action_cancel"),
                },
            ),
            "res.partner": _make_model(
                "res.partner",
                fields={
                    "name": FieldDef(name="name", field_type="Char"),
                    "country_id": FieldDef(name="country_id", field_type="Many2one", comodel_name="res.country"),
                },
            ),
            "res.country": _make_model(
                "res.country",
                fields={
                    "code": FieldDef(name="code", field_type="Char"),
                },
            ),
        },
        views={
            "sale.view_order_form": ViewDef(
                xml_id="sale.view_order_form",
                model="sale.order",
                view_type="form",
                arch='<form><sheet><field name="name"/><field name="partner_id"/><field name="old_field"/></sheet></form>',
                field_references=["name", "partner_id", "old_field"],
            ),
            "sale.view_that_was_removed": ViewDef(
                xml_id="sale.view_that_was_removed",
                model="sale.order",
                view_type="form",
                arch='<form><field name="name"/></form>',
            ),
        },
    )


@pytest.fixture
def to_snapshot():
    """v19 snapshot — some fields removed, some renamed."""
    return _make_snapshot(
        "19.0",
        models={
            "sale.order": _make_model(
                "sale.order",
                fields={
                    "name": FieldDef(name="name", field_type="Char"),
                    "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                    "date": FieldDef(name="date", field_type="Datetime"),  # date_order renamed to date
                    "state": FieldDef(name="state", field_type="Selection"),
                    # old_field is removed
                    "new_field": FieldDef(name="new_field", field_type="Float"),
                },
                methods={
                    "action_confirm": MethodDef(name="action_confirm"),
                    # action_cancel removed
                },
            ),
            "res.partner": _make_model(
                "res.partner",
                fields={
                    "name": FieldDef(name="name", field_type="Char"),
                    "country_id": FieldDef(name="country_id", field_type="Many2one", comodel_name="res.country"),
                },
            ),
            "res.country": _make_model(
                "res.country",
                fields={
                    "code": FieldDef(name="code", field_type="Char"),
                },
            ),
        },
        views={
            "sale.view_order_form": ViewDef(
                xml_id="sale.view_order_form",
                model="sale.order",
                view_type="form",
                arch='<form><sheet><field name="name"/><field name="partner_id"/><field name="new_field"/></sheet></form>',
                field_references=["name", "partner_id", "new_field"],
            ),
        },
    )


@pytest.fixture
def version_diff(from_snapshot, to_snapshot):
    engine = DeepDiffEngine()
    return engine.diff(from_snapshot, to_snapshot)


@pytest.fixture
def analyzer():
    return StudioAnalyzer()


# ---------------------------------------------------------------------------
# View analysis
# ---------------------------------------------------------------------------


class TestAnalyzeViews:
    def test_broken_field_ref_in_view(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """View referencing a removed field should produce an impact."""
        studio = StudioCustomizations(
            database="test_db",
            views=[
                StudioViewDef(
                    db_id=1,
                    name="studio_view",
                    model="sale.order",
                    view_type="form",
                    arch_db='<data><xpath expr="//field[@name=\'name\']" position="after"><field name="old_field"/></xpath></data>',
                    inherit_xml_id="sale.view_order_form",
                    xml_id="studio.test_view",
                    xpath_expressions=["//field[@name='name']"],
                    field_references=["old_field"],
                    position_operations=[("//field[@name='name']", "after")],
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        # old_field was removed in v19 — should be detected
        field_impacts = [i for i in report.impacts if i.category == "broken_field_ref"]
        assert len(field_impacts) >= 1
        assert any("old_field" in i.description for i in field_impacts)

    def test_parent_view_removed(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """View inheriting a removed parent should produce critical impact."""
        studio = StudioCustomizations(
            database="test_db",
            views=[
                StudioViewDef(
                    db_id=2,
                    name="orphan_view",
                    model="sale.order",
                    view_type="form",
                    arch_db="<data/>",
                    inherit_xml_id="sale.view_that_was_removed",
                    xml_id="studio.orphan_view",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        parent_impacts = [i for i in report.impacts if i.category == "parent_view_removed"]
        assert len(parent_impacts) == 1
        assert parent_impacts[0].severity == "critical"

    def test_broken_xpath(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """View with xpath that doesn't match target should produce high impact."""
        studio = StudioCustomizations(
            database="test_db",
            views=[
                StudioViewDef(
                    db_id=3,
                    name="broken_xpath_view",
                    model="sale.order",
                    view_type="form",
                    arch_db='<data><xpath expr="//field[@name=\'old_field\']" position="after"><field name="x_test"/></xpath></data>',
                    inherit_xml_id="sale.view_order_form",
                    xml_id="studio.broken_xpath",
                    xpath_expressions=["//field[@name='old_field']"],
                    field_references=["x_test"],
                    position_operations=[("//field[@name='old_field']", "after")],
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        xpath_impacts = [i for i in report.impacts if i.category == "broken_xpath"]
        assert len(xpath_impacts) >= 1
        assert xpath_impacts[0].severity == "high"


# ---------------------------------------------------------------------------
# Field analysis
# ---------------------------------------------------------------------------


class TestAnalyzeFields:
    def test_broken_related_path(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Related field path with missing segment should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            fields=[
                StudioFieldDef(
                    name="x_studio_old_ref",
                    model="sale.order",
                    field_type="Float",
                    related="old_field",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        # old_field doesn't exist in v19
        related_impacts = [i for i in report.impacts if i.category == "broken_field_ref"]
        assert len(related_impacts) >= 1

    def test_valid_related_path(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Related field path that's valid should not produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            fields=[
                StudioFieldDef(
                    name="x_studio_partner_name",
                    model="sale.order",
                    field_type="Char",
                    related="partner_id.name",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        assert len(report.impacts) == 0

    def test_broken_relation_comodel(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Field with removed comodel should produce impact."""
        # Create a snapshot where the comodel is removed
        to_snap_no_country = _make_snapshot(
            "19.0",
            models={
                "sale.order": _make_model(
                    "sale.order",
                    fields={
                        "name": FieldDef(name="name", field_type="Char"),
                    },
                ),
                "res.partner": _make_model(
                    "res.partner",
                    fields={
                        "name": FieldDef(name="name", field_type="Char"),
                    },
                ),
                # res.country is removed
            },
        )
        diff = DeepDiffEngine().diff(from_snapshot, to_snap_no_country)
        studio = StudioCustomizations(
            database="test_db",
            fields=[
                StudioFieldDef(
                    name="x_studio_country",
                    model="sale.order",
                    field_type="Many2one",
                    relation="res.country",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snap_no_country, diff)
        comodel_impacts = [i for i in report.impacts if "res.country" in i.description]
        assert len(comodel_impacts) >= 1

    def test_broken_domain_in_field(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Field with domain referencing removed field should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            fields=[
                StudioFieldDef(
                    name="x_studio_filtered",
                    model="sale.order",
                    field_type="Many2one",
                    relation="res.partner",
                    domain="[('nonexistent_field', '=', True)]",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        domain_impacts = [i for i in report.impacts if i.category == "broken_domain"]
        assert len(domain_impacts) >= 1


# ---------------------------------------------------------------------------
# Server action analysis
# ---------------------------------------------------------------------------


class TestAnalyzeServerActions:
    def test_broken_field_ref_in_code(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Server action code referencing removed field should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            server_actions=[
                StudioServerAction(
                    db_id=1,
                    name="Test Action",
                    model_name="sale.order",
                    state="code",
                    code="record.write({'old_field': 0.0})",
                    xml_id="studio.test_action",
                    field_references=["old_field"],
                    method_calls=["write"],
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        code_impacts = [i for i in report.impacts if i.category == "broken_code"]
        assert len(code_impacts) >= 1
        assert any("old_field" in i.description for i in code_impacts)

    def test_broken_method_call(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Server action calling removed method should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            server_actions=[
                StudioServerAction(
                    db_id=2,
                    name="Cancel Action",
                    model_name="sale.order",
                    state="code",
                    code="record.action_cancel()",
                    xml_id="studio.cancel_action",
                    field_references=[],
                    method_calls=["action_cancel"],
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        method_impacts = [i for i in report.impacts if "action_cancel" in i.description]
        assert len(method_impacts) >= 1

    def test_broken_env_ref(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Server action referencing removed model via env should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            server_actions=[
                StudioServerAction(
                    db_id=3,
                    name="Env Action",
                    model_name="sale.order",
                    state="code",
                    code="self.env['nonexistent.model']",
                    xml_id="studio.env_action",
                    field_references=[],
                    method_calls=[],
                    env_refs=["nonexistent.model"],
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        env_impacts = [i for i in report.impacts if "nonexistent.model" in i.description]
        assert len(env_impacts) >= 1


# ---------------------------------------------------------------------------
# Automation analysis
# ---------------------------------------------------------------------------


class TestAnalyzeAutomations:
    def test_broken_trigger_field(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Automation with removed trigger field should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            automations=[
                StudioAutomation(
                    db_id=1,
                    name="Auto Test",
                    model_name="sale.order",
                    trigger="on_write",
                    trigger_field_names=["date_order"],  # renamed to 'date' in v19
                    xml_id="studio.auto_test",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        trigger_impacts = [i for i in report.impacts if i.category == "broken_trigger"]
        assert len(trigger_impacts) >= 1
        assert any("date_order" in i.description for i in trigger_impacts)

    def test_valid_trigger_field(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Automation with valid trigger field should not produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            automations=[
                StudioAutomation(
                    db_id=2,
                    name="Auto Valid",
                    model_name="sale.order",
                    trigger="on_write",
                    trigger_field_names=["state"],
                    xml_id="studio.auto_valid",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        trigger_impacts = [i for i in report.impacts if i.category == "broken_trigger"]
        assert len(trigger_impacts) == 0


# ---------------------------------------------------------------------------
# Window action analysis
# ---------------------------------------------------------------------------


class TestAnalyzeWindowActions:
    def test_broken_domain_in_action(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Window action with domain referencing removed field should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            window_actions=[
                StudioWindowAction(
                    db_id=1,
                    name="Test Action",
                    res_model="sale.order",
                    domain="[('old_field', '>', 0)]",
                    xml_id="studio.win_action",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        domain_impacts = [i for i in report.impacts if i.category == "broken_domain"]
        assert len(domain_impacts) >= 1


# ---------------------------------------------------------------------------
# Record rule analysis
# ---------------------------------------------------------------------------


class TestAnalyzeRecordRules:
    def test_broken_domain_in_rule(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Record rule with domain referencing removed field should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            record_rules=[
                StudioRecordRule(
                    db_id=1,
                    name="Test Rule",
                    model_name="sale.order",
                    domain_force="[('old_field', '!=', False)]",
                    xml_id="studio.test_rule",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        domain_impacts = [i for i in report.impacts if i.category == "broken_domain"]
        assert len(domain_impacts) >= 1


# ---------------------------------------------------------------------------
# Filter analysis
# ---------------------------------------------------------------------------


class TestAnalyzeFilters:
    def test_broken_domain_in_filter(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Filter with domain referencing removed field should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            filters=[
                StudioFilter(
                    db_id=1,
                    name="Test Filter",
                    model_id="sale.order",
                    domain="[('date_order', '!=', False)]",
                    xml_id="studio.test_filter",
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        domain_impacts = [i for i in report.impacts if i.category == "broken_domain"]
        assert len(domain_impacts) >= 1


# ---------------------------------------------------------------------------
# Mail template analysis
# ---------------------------------------------------------------------------


class TestAnalyzeMailTemplates:
    def test_broken_template_ref(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Template referencing removed field should produce impact."""
        studio = StudioCustomizations(
            database="test_db",
            mail_templates=[
                StudioMailTemplate(
                    db_id=1,
                    name="Test Template",
                    model="sale.order",
                    body_html="{{object.old_field}}",
                    xml_id="studio.test_template",
                    field_references=["old_field"],
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        template_impacts = [i for i in report.impacts if i.category == "broken_template"]
        assert len(template_impacts) >= 1
        assert template_impacts[0].severity == "low"


# ---------------------------------------------------------------------------
# View simplifications
# ---------------------------------------------------------------------------


class TestViewSimplifications:
    def test_redundant_xpath(self, analyzer, from_snapshot, to_snapshot, version_diff):
        """Duplicate xpaths should be detected as simplification opportunity."""
        studio = StudioCustomizations(
            database="test_db",
            views=[
                StudioViewDef(
                    db_id=10,
                    name="redundant_view",
                    model="sale.order",
                    view_type="form",
                    arch_db="<data/>",
                    inherit_xml_id="sale.view_order_form",
                    xml_id="studio.redundant",
                    xpath_expressions=["//field[@name='name']", "//field[@name='name']"],
                ),
            ],
        )
        report = analyzer.analyze(studio, from_snapshot, to_snapshot, version_diff)
        redundant = [s for s in report.simplifications if s.simplification_type == "redundant_xpath"]
        assert len(redundant) >= 1


# ---------------------------------------------------------------------------
# Report properties
# ---------------------------------------------------------------------------


class TestStudioAnalysisReport:
    def test_severity_counts(self):
        report = StudioAnalysisReport(
            database="test",
            from_version="18.0",
            to_version="19.0",
            impacts=[
                _make_impact("critical"),
                _make_impact("critical"),
                _make_impact("high"),
                _make_impact("medium"),
                _make_impact("low"),
                _make_impact("low"),
            ],
        )
        assert report.critical_count == 2
        assert report.high_count == 1
        assert report.medium_count == 1
        assert report.low_count == 2

    def test_handled_count(self):
        from sudoo.intelligence.studio_analyzer import StudioImpact

        report = StudioAnalysisReport(
            database="test",
            from_version="18.0",
            to_version="19.0",
            impacts=[
                StudioImpact(
                    category="test",
                    severity="low",
                    record_type="field",
                    record_id="x",
                    description="test",
                    handled_by_upgrade=True,
                ),
                StudioImpact(
                    category="test",
                    severity="low",
                    record_type="field",
                    record_id="y",
                    description="test",
                    handled_by_upgrade=False,
                ),
            ],
        )
        assert report.handled_count == 1


def _make_impact(severity):
    from sudoo.intelligence.studio_analyzer import StudioImpact

    return StudioImpact(
        category="test",
        severity=severity,
        record_type="field",
        record_id="test",
        description="test impact",
    )
