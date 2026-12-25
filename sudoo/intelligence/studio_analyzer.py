"""Studio migration analysis: cross-reference Studio records against version diffs.

Detects what Studio customizations will break during an Odoo version upgrade
by checking them against the deep diff engine and knowledge base.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from lxml import etree

from sudoo.intelligence.db_introspect import (
    StudioCustomizations,
    parse_domain_expression,
    parse_python_code_refs,
)
from sudoo.intelligence.view_inheritance import find_nodes

if TYPE_CHECKING:
    from sudoo.intelligence.db_introspect import (
        StudioAutomation,
        StudioFieldDef,
        StudioFilter,
        StudioMailTemplate,
        StudioRecordRule,
        StudioServerAction,
        StudioViewDef,
        StudioWindowAction,
    )
    from sudoo.intelligence.deep_diff import VersionDiff
    from sudoo.intelligence.snapshot import ModelSnapshot, VersionSnapshot
    from sudoo.knowledge.loader import VersionChanges

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class StudioImpact:
    """A single migration impact detected in a Studio record."""

    category: str  # broken_xpath, broken_field_ref, broken_domain, broken_code, broken_trigger, etc.
    severity: str  # critical, high, medium, low
    record_type: str  # view, field, server_action, automation, window_action, record_rule, filter, mail_template
    record_id: str  # xml_id or descriptive identifier
    description: str
    affected_model: str = ""
    root_cause: str = ""
    fix_suggestion: str = ""
    handled_by_upgrade: bool = False


@dataclass
class ViewSimplification:
    """A view simplification opportunity."""

    view_id: str
    view_model: str
    simplification_type: str  # redundant_xpath, dead_xpath, empty_operation, unnecessary_wrapper, mergeable_xpaths
    description: str
    current_fragment: str = ""
    suggested_fragment: str = ""
    can_auto_fix: bool = False


@dataclass
class StudioAnalysisReport:
    """Complete Studio analysis report."""

    database: str
    from_version: str
    to_version: str
    impacts: list[StudioImpact] = field(default_factory=list)
    simplifications: list[ViewSimplification] = field(default_factory=list)
    total_studio_records: int = 0

    @property
    def critical_count(self) -> int:
        return sum(1 for i in self.impacts if i.severity == "critical")

    @property
    def high_count(self) -> int:
        return sum(1 for i in self.impacts if i.severity == "high")

    @property
    def medium_count(self) -> int:
        return sum(1 for i in self.impacts if i.severity == "medium")

    @property
    def low_count(self) -> int:
        return sum(1 for i in self.impacts if i.severity == "low")

    @property
    def handled_count(self) -> int:
        return sum(1 for i in self.impacts if i.handled_by_upgrade)


# ---------------------------------------------------------------------------
# Studio Analyzer
# ---------------------------------------------------------------------------


class StudioAnalyzer:
    """Analyze Studio customizations against version changes."""

    def analyze(
        self,
        studio: StudioCustomizations,
        from_snapshot: VersionSnapshot,
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None = None,
    ) -> StudioAnalysisReport:
        """Run full analysis of Studio records against version changes.

        Args:
            studio: Extracted Studio customizations from the database.
            from_snapshot: Source version snapshot.
            to_snapshot: Target version snapshot.
            version_diff: Computed diff between snapshots.
            knowledge: Optional knowledge base with known version changes.

        Returns:
            StudioAnalysisReport with all detected impacts and simplifications.
        """
        report = StudioAnalysisReport(
            database=studio.database,
            from_version=from_snapshot.version,
            to_version=to_snapshot.version,
            total_studio_records=studio.total_records,
        )

        impacts: list[StudioImpact] = []

        self._analyze_views(studio.views, from_snapshot, to_snapshot, version_diff, knowledge, impacts)
        self._analyze_fields(studio.fields, from_snapshot, to_snapshot, version_diff, knowledge, impacts)
        self._analyze_server_actions(studio.server_actions, to_snapshot, version_diff, knowledge, impacts)
        self._analyze_automations(studio.automations, to_snapshot, version_diff, knowledge, impacts)
        self._analyze_window_actions(studio.window_actions, to_snapshot, version_diff, knowledge, impacts)
        self._analyze_record_rules(studio.record_rules, to_snapshot, version_diff, knowledge, impacts)
        self._analyze_filters(studio.filters, to_snapshot, version_diff, knowledge, impacts)
        self._analyze_mail_templates(studio.mail_templates, to_snapshot, version_diff, knowledge, impacts)

        report.impacts = impacts

        # Generate view simplification recommendations
        report.simplifications = self._generate_view_simplifications(studio.views, from_snapshot)

        return report

    # ---- Views ----

    def _analyze_views(
        self,
        views: list[StudioViewDef],
        from_snapshot: VersionSnapshot,
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio views for broken xpaths and field references."""
        for view in views:
            view_id = view.xml_id or f"view#{view.db_id}"

            # Check if parent view still exists
            if view.inherit_xml_id:
                if view.inherit_xml_id not in to_snapshot.views:
                    # Check if the parent was removed
                    if view.inherit_xml_id in from_snapshot.views:
                        impacts.append(
                            StudioImpact(
                                category="parent_view_removed",
                                severity="critical",
                                record_type="view",
                                record_id=view_id,
                                description=f"Parent view `{view.inherit_xml_id}` was removed in {to_snapshot.version}",
                                affected_model=view.model,
                                root_cause=f"View `{view.inherit_xml_id}` no longer exists",
                                fix_suggestion="Remove this Studio view or re-target it to an existing parent view",
                            )
                        )
                        continue  # No point checking xpaths if parent is gone

                # Validate xpaths against resolved target arch
                if to_snapshot.view_resolver and view.inherit_xml_id in to_snapshot.views:
                    try:
                        resolved_arch = to_snapshot.view_resolver.resolve(view.inherit_xml_id)
                        if resolved_arch:
                            self._validate_xpaths(view, view_id, resolved_arch, to_snapshot, impacts)
                    except Exception:
                        pass  # Don't crash on resolution errors

            # Check field references against target model
            if view.model and view.field_references:
                target_model = to_snapshot.get_model(view.model)
                if target_model is None:
                    # Model was removed
                    if from_snapshot.get_model(view.model) is not None:
                        impacts.append(
                            StudioImpact(
                                category="broken_field_ref",
                                severity="critical",
                                record_type="view",
                                record_id=view_id,
                                description=f"Model `{view.model}` was removed in {to_snapshot.version}",
                                affected_model=view.model,
                                root_cause="Model no longer exists",
                                fix_suggestion="Remove this Studio view",
                            )
                        )
                else:
                    for field_name in view.field_references:
                        if field_name not in target_model.fields:
                            handled = self._is_handled_by_upgrade(view.model, field_name, knowledge)
                            impacts.append(
                                StudioImpact(
                                    category="broken_field_ref",
                                    severity="medium",
                                    record_type="view",
                                    record_id=view_id,
                                    description=f"Field `{view.model}.{field_name}` not found in {to_snapshot.version}",
                                    affected_model=view.model,
                                    root_cause=f"Field `{field_name}` was removed or renamed",
                                    fix_suggestion="Update the view to use the new field name",
                                    handled_by_upgrade=handled,
                                )
                            )

    def _validate_xpaths(
        self,
        view: StudioViewDef,
        view_id: str,
        resolved_arch: str,
        to_snapshot: VersionSnapshot,
        impacts: list[StudioImpact],
    ) -> None:
        """Validate xpath expressions against the resolved target view arch."""
        try:
            tree = etree.fromstring(resolved_arch.encode() if isinstance(resolved_arch, str) else resolved_arch)
        except etree.XMLSyntaxError:
            try:
                tree = etree.fromstring(f"<data>{resolved_arch}</data>".encode())
            except etree.XMLSyntaxError:
                return

        for xpath_expr in view.xpath_expressions:
            if not self._validate_xpath_against_arch(xpath_expr, tree):
                impacts.append(
                    StudioImpact(
                        category="broken_xpath",
                        severity="high",
                        record_type="view",
                        record_id=view_id,
                        description=f"XPath `{xpath_expr}` does not match any element in target view",
                        affected_model=view.model,
                        root_cause="Target view structure changed",
                        fix_suggestion=f"Update the xpath expression to match the new view structure in {to_snapshot.version}",
                    )
                )

    def _validate_xpath_against_arch(self, xpath_expr: str, tree: etree._Element) -> bool:
        """Check if an xpath expression matches any element in the tree."""
        try:
            result = find_nodes(tree, xpath_expr)
            return bool(result)
        except etree.XPathError:
            return False

    # ---- Fields ----

    def _analyze_fields(
        self,
        fields: list[StudioFieldDef],
        from_snapshot: VersionSnapshot,
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio fields for broken related paths and compute references."""
        for field_def in fields:
            field_id = f"{field_def.model}.{field_def.name}"

            # Check related field path
            if field_def.related:
                path_impacts = self._check_field_path(field_def.model, field_def.related, to_snapshot, knowledge)
                for impact in path_impacts:
                    impact.record_type = "field"
                    impact.record_id = field_id
                    impacts.append(impact)

            # Check compute code
            if field_def.compute:
                field_refs, method_calls, env_refs = parse_python_code_refs(field_def.compute)
                target_model = to_snapshot.get_model(field_def.model)
                if target_model:
                    for ref in field_refs:
                        if ref not in target_model.fields:
                            handled = self._is_handled_by_upgrade(field_def.model, ref, knowledge)
                            impacts.append(
                                StudioImpact(
                                    category="broken_code",
                                    severity="medium",
                                    record_type="field",
                                    record_id=field_id,
                                    description=f"Compute code references field `{ref}` not found in target",
                                    affected_model=field_def.model,
                                    root_cause=f"Field `{ref}` was removed or renamed",
                                    fix_suggestion="Update compute code to use the new field name",
                                    handled_by_upgrade=handled,
                                )
                            )

            # Check relation (comodel) exists
            if field_def.relation:
                if to_snapshot.get_model(field_def.relation) is None:
                    if from_snapshot.get_model(field_def.relation) is not None:
                        impacts.append(
                            StudioImpact(
                                category="broken_field_ref",
                                severity="high",
                                record_type="field",
                                record_id=field_id,
                                description=f"Comodel `{field_def.relation}` was removed in {to_snapshot.version}",
                                affected_model=field_def.model,
                                root_cause=f"Model `{field_def.relation}` no longer exists",
                                fix_suggestion="Update the field to reference the new model name",
                            )
                        )

            # Check domain field references
            if field_def.domain:
                domain_leaves = parse_domain_expression(field_def.domain)
                comodel = field_def.relation
                if comodel and domain_leaves:
                    target_comodel = to_snapshot.get_model(comodel)
                    if target_comodel:
                        for field_name, _, _ in domain_leaves:
                            base_field = field_name.split(".")[0]
                            if base_field not in target_comodel.fields:
                                handled = self._is_handled_by_upgrade(comodel, base_field, knowledge)
                                impacts.append(
                                    StudioImpact(
                                        category="broken_domain",
                                        severity="medium",
                                        record_type="field",
                                        record_id=field_id,
                                        description=f"Domain references field `{comodel}.{base_field}` not found in target",
                                        affected_model=field_def.model,
                                        root_cause=f"Field `{base_field}` was removed or renamed in `{comodel}`",
                                        fix_suggestion="Update the domain to use the new field name",
                                        handled_by_upgrade=handled,
                                    )
                                )

    # ---- Server Actions ----

    def _analyze_server_actions(
        self,
        actions: list[StudioServerAction],
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio server actions for broken code references."""
        for action in actions:
            action_id = action.xml_id or f"action#{action.db_id}"

            # Check if model exists
            if action.model_name:
                target_model = to_snapshot.get_model(action.model_name)
                if target_model is None:
                    impacts.append(
                        StudioImpact(
                            category="broken_code",
                            severity="high",
                            record_type="server_action",
                            record_id=action_id,
                            description=f"Model `{action.model_name}` not found in {to_snapshot.version}",
                            affected_model=action.model_name,
                            root_cause="Model was removed or renamed",
                            fix_suggestion="Update the server action to use the new model name",
                        )
                    )
                    continue

                # Check field references in code
                for ref in action.field_references:
                    if ref not in target_model.fields:
                        handled = self._is_handled_by_upgrade(action.model_name, ref, knowledge)
                        impacts.append(
                            StudioImpact(
                                category="broken_code",
                                severity="high",
                                record_type="server_action",
                                record_id=action_id,
                                description=f"Code references field `{action.model_name}.{ref}` not found in target",
                                affected_model=action.model_name,
                                root_cause=f"Field `{ref}` was removed or renamed",
                                fix_suggestion="Update the Python code to use the new field name",
                                handled_by_upgrade=handled,
                            )
                        )

                # Check method calls
                for method in action.method_calls:
                    if method not in target_model.methods and method not in target_model.fields:
                        impacts.append(
                            StudioImpact(
                                category="broken_code",
                                severity="high",
                                record_type="server_action",
                                record_id=action_id,
                                description=f"Code calls method `{action.model_name}.{method}()` not found in target",
                                affected_model=action.model_name,
                                root_cause=f"Method `{method}` was removed or renamed",
                                fix_suggestion="Update the Python code to use the new method name",
                            )
                        )

            # Check env model references
            for env_model in action.env_refs:
                if to_snapshot.get_model(env_model) is None:
                    impacts.append(
                        StudioImpact(
                            category="broken_code",
                            severity="medium",
                            record_type="server_action",
                            record_id=action_id,
                            description=f"Code references model `{env_model}` via env[] not found in target",
                            affected_model=action.model_name,
                            root_cause=f"Model `{env_model}` was removed or renamed",
                            fix_suggestion="Update the env[] reference to use the new model name",
                        )
                    )

    # ---- Automations ----

    def _analyze_automations(
        self,
        automations: list[StudioAutomation],
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio automations for broken trigger fields and domains."""
        for auto in automations:
            auto_id = auto.xml_id or f"automation#{auto.db_id}"

            if not auto.model_name:
                continue

            target_model = to_snapshot.get_model(auto.model_name)
            if target_model is None:
                impacts.append(
                    StudioImpact(
                        category="broken_trigger",
                        severity="high",
                        record_type="automation",
                        record_id=auto_id,
                        description=f"Model `{auto.model_name}` not found in {to_snapshot.version}",
                        affected_model=auto.model_name,
                        root_cause="Model was removed or renamed",
                        fix_suggestion="Update the automation to use the new model name",
                    )
                )
                continue

            # Check trigger field names
            for field_name in auto.trigger_field_names:
                if field_name not in target_model.fields:
                    handled = self._is_handled_by_upgrade(auto.model_name, field_name, knowledge)
                    impacts.append(
                        StudioImpact(
                            category="broken_trigger",
                            severity="high",
                            record_type="automation",
                            record_id=auto_id,
                            description=f"Trigger field `{auto.model_name}.{field_name}` not found in target",
                            affected_model=auto.model_name,
                            root_cause=f"Field `{field_name}` was removed or renamed",
                            fix_suggestion="Update the automation trigger to use the new field name",
                            handled_by_upgrade=handled,
                        )
                    )

            # Check filter domain
            self._check_domain_fields(
                auto.filter_domain,
                auto.model_name,
                target_model,
                auto_id,
                "automation",
                knowledge,
                impacts,
            )
            self._check_domain_fields(
                auto.filter_pre_domain,
                auto.model_name,
                target_model,
                auto_id,
                "automation",
                knowledge,
                impacts,
            )

    # ---- Window Actions ----

    def _analyze_window_actions(
        self,
        actions: list[StudioWindowAction],
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio window actions for broken domains."""
        for action in actions:
            action_id = action.xml_id or f"window_action#{action.db_id}"

            if action.res_model:
                target_model = to_snapshot.get_model(action.res_model)
                if target_model is None:
                    impacts.append(
                        StudioImpact(
                            category="broken_action",
                            severity="medium",
                            record_type="window_action",
                            record_id=action_id,
                            description=f"Model `{action.res_model}` not found in {to_snapshot.version}",
                            affected_model=action.res_model,
                            root_cause="Model was removed or renamed",
                            fix_suggestion="Update the window action to use the new model name",
                        )
                    )
                    continue

                self._check_domain_fields(
                    action.domain,
                    action.res_model,
                    target_model,
                    action_id,
                    "window_action",
                    knowledge,
                    impacts,
                )

    # ---- Record Rules ----

    def _analyze_record_rules(
        self,
        rules: list[StudioRecordRule],
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio record rules for broken domain references."""
        for rule in rules:
            rule_id = rule.xml_id or f"rule#{rule.db_id}"

            if not rule.model_name:
                continue

            target_model = to_snapshot.get_model(rule.model_name)
            if target_model is None:
                impacts.append(
                    StudioImpact(
                        category="broken_domain",
                        severity="medium",
                        record_type="record_rule",
                        record_id=rule_id,
                        description=f"Model `{rule.model_name}` not found in {to_snapshot.version}",
                        affected_model=rule.model_name,
                        root_cause="Model was removed or renamed",
                        fix_suggestion="Update the record rule to use the new model name",
                    )
                )
                continue

            self._check_domain_fields(
                rule.domain_force,
                rule.model_name,
                target_model,
                rule_id,
                "record_rule",
                knowledge,
                impacts,
            )

    # ---- Filters ----

    def _analyze_filters(
        self,
        filters: list[StudioFilter],
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio filters for broken domain field references."""
        for f in filters:
            filter_id = f.xml_id or f"filter#{f.db_id}"

            if not f.model_id:
                continue

            target_model = to_snapshot.get_model(f.model_id)
            if target_model is None:
                continue  # Model-less filters may be OK

            self._check_domain_fields(
                f.domain,
                f.model_id,
                target_model,
                filter_id,
                "filter",
                knowledge,
                impacts,
            )

    # ---- Mail Templates ----

    def _analyze_mail_templates(
        self,
        templates: list[StudioMailTemplate],
        to_snapshot: VersionSnapshot,
        version_diff: VersionDiff,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Analyze Studio mail templates for broken field references."""
        for tmpl in templates:
            tmpl_id = tmpl.xml_id or f"template#{tmpl.db_id}"

            if not tmpl.model or not tmpl.field_references:
                continue

            target_model = to_snapshot.get_model(tmpl.model)
            if target_model is None:
                continue

            for ref in tmpl.field_references:
                # Check first segment of dotted path
                base_field = ref.split(".")[0]
                if base_field not in target_model.fields:
                    handled = self._is_handled_by_upgrade(tmpl.model, base_field, knowledge)
                    impacts.append(
                        StudioImpact(
                            category="broken_template",
                            severity="low",
                            record_type="mail_template",
                            record_id=tmpl_id,
                            description=f"Template references field `{tmpl.model}.{ref}` not found in target",
                            affected_model=tmpl.model,
                            root_cause=f"Field `{base_field}` was removed or renamed",
                            fix_suggestion="Update the template to use the new field name",
                            handled_by_upgrade=handled,
                        )
                    )

    # ---- View Simplifications ----

    def _generate_view_simplifications(
        self,
        views: list[StudioViewDef],
        from_snapshot: VersionSnapshot,
    ) -> list[ViewSimplification]:
        """Detect view simplification opportunities."""
        simplifications: list[ViewSimplification] = []

        for view in views:
            view_id = view.xml_id or f"view#{view.db_id}"

            # Detect dead xpaths (targets that don't exist in current version)
            if view.inherit_xml_id and from_snapshot.view_resolver:
                try:
                    resolved = from_snapshot.view_resolver.resolve(view.inherit_xml_id)
                    if resolved:
                        try:
                            tree = etree.fromstring(resolved.encode() if isinstance(resolved, str) else resolved)
                        except etree.XMLSyntaxError:
                            tree = None

                        if tree is not None:
                            for xpath_expr in view.xpath_expressions:
                                if not self._validate_xpath_against_arch(xpath_expr, tree):
                                    simplifications.append(
                                        ViewSimplification(
                                            view_id=view_id,
                                            view_model=view.model,
                                            simplification_type="dead_xpath",
                                            description=f"XPath `{xpath_expr}` does not match any element in current parent view",
                                            current_fragment=xpath_expr,
                                        )
                                    )
                except Exception:
                    pass

            # Detect redundant xpaths (multiple xpaths targeting the same element)
            seen_targets: dict[str, int] = {}
            for xpath_expr in view.xpath_expressions:
                seen_targets[xpath_expr] = seen_targets.get(xpath_expr, 0) + 1
            for xpath_expr, count in seen_targets.items():
                if count > 1:
                    simplifications.append(
                        ViewSimplification(
                            view_id=view_id,
                            view_model=view.model,
                            simplification_type="redundant_xpath",
                            description=f"XPath `{xpath_expr}` is used {count} times — consider merging operations",
                            current_fragment=xpath_expr,
                            can_auto_fix=True,
                        )
                    )

        return simplifications

    # ---- Helpers ----

    def _check_domain_fields(
        self,
        domain_str: str,
        model_name: str,
        target_model: ModelSnapshot,
        record_id: str,
        record_type: str,
        knowledge: VersionChanges | None,
        impacts: list[StudioImpact],
    ) -> None:
        """Check domain expression field references against target model."""
        if not domain_str:
            return

        leaves = parse_domain_expression(domain_str)
        for field_name, _, _ in leaves:
            base_field = field_name.split(".")[0]
            if base_field not in target_model.fields:
                handled = self._is_handled_by_upgrade(model_name, base_field, knowledge)
                impacts.append(
                    StudioImpact(
                        category="broken_domain",
                        severity="medium",
                        record_type=record_type,
                        record_id=record_id,
                        description=f"Domain references field `{model_name}.{base_field}` not found in target",
                        affected_model=model_name,
                        root_cause=f"Field `{base_field}` was removed or renamed",
                        fix_suggestion="Update the domain to use the new field name",
                        handled_by_upgrade=handled,
                    )
                )

    def _check_field_path(
        self,
        model: str,
        dotted_path: str,
        snapshot: VersionSnapshot,
        knowledge: VersionChanges | None,
    ) -> list[StudioImpact]:
        """Walk a dotted field path segment by segment and check each against the snapshot."""
        impacts: list[StudioImpact] = []
        segments = dotted_path.split(".")
        current_model_name = model

        for i, segment in enumerate(segments):
            current_model = snapshot.get_model(current_model_name)
            if current_model is None:
                impacts.append(
                    StudioImpact(
                        category="broken_field_ref",
                        severity="high",
                        record_type="field",
                        record_id="",
                        description=f"Related path `{dotted_path}`: model `{current_model_name}` not found at segment `{segment}`",
                        affected_model=model,
                        root_cause=f"Model `{current_model_name}` was removed or renamed",
                        fix_suggestion="Update the related path to use the new model name",
                    )
                )
                break

            if segment not in current_model.fields:
                handled = self._is_handled_by_upgrade(current_model_name, segment, knowledge)
                impacts.append(
                    StudioImpact(
                        category="broken_field_ref",
                        severity="high",
                        record_type="field",
                        record_id="",
                        description=f"Related path `{dotted_path}`: field `{current_model_name}.{segment}` not found in target",
                        affected_model=model,
                        root_cause=f"Field `{segment}` was removed or renamed in `{current_model_name}`",
                        fix_suggestion="Update the related path to use the new field name",
                        handled_by_upgrade=handled,
                    )
                )
                break

            # Follow the relation to the next model
            field_def = current_model.fields[segment]
            if i < len(segments) - 1:
                # Need to traverse to the next model
                if field_def.comodel_name:
                    current_model_name = field_def.comodel_name
                else:
                    # Field exists but isn't relational — path is broken
                    impacts.append(
                        StudioImpact(
                            category="broken_field_ref",
                            severity="high",
                            record_type="field",
                            record_id="",
                            description=f"Related path `{dotted_path}`: field `{current_model_name}.{segment}` is not relational but path continues",
                            affected_model=model,
                            root_cause=f"Field `{segment}` is type `{field_def.field_type}`, cannot traverse further",
                            fix_suggestion="Update the related path — the field is no longer relational",
                        )
                    )
                    break

        return impacts

    def _is_handled_by_upgrade(
        self,
        model: str,
        field_name: str,
        knowledge: VersionChanges | None,
    ) -> bool:
        """Check if a field change is handled by standard upgrade scripts.

        A change is marked as handled ONLY when the standard upgrade completely
        resolves the issue. For Studio records, this is rare — standard scripts
        rename columns but don't update related path strings, domain strings,
        or xpath expressions.
        """
        if not knowledge:
            return False

        # Check if this field rename is documented in the knowledge base
        for rename in knowledge.field_renames:
            if rename.model == model and rename.old == field_name:
                # Standard upgrade renames the column, but for Studio records,
                # the related path / domain string is NOT updated.
                # So this is NOT handled_by_upgrade for Studio.
                return False

        return False
