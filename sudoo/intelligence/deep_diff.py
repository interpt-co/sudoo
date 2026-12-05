"""Deep diff engine: comprehensive comparison of two VersionSnapshots.

Compares models, fields, methods, views, controllers, and data records across
two Odoo version snapshots. Produces fine-grained diffs at the attribute level
for fields, parameter level for methods, and structural level for view archs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from lxml import etree

if TYPE_CHECKING:
    from sudoo.intelligence.module_parser import (
        ControllerDef,
        DataRecordDef,
        FieldDef,
        MethodDef,
        RouteDef,
        ViewDef,
    )
    from sudoo.intelligence.snapshot import ModelSnapshot, VersionSnapshot

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Diff data types
# ---------------------------------------------------------------------------


@dataclass
class SelectionDiff:
    """Changes to selection field options."""

    added_keys: list[str] = field(default_factory=list)
    removed_keys: list[str] = field(default_factory=list)


@dataclass
class FieldAttrDiff:
    """All attribute-level changes for a single field."""

    field_name: str
    type_changed: tuple[str, str] | None = None
    comodel_changed: tuple[str, str] | None = None
    string_changed: tuple[str, str] | None = None
    required_changed: tuple[bool, bool] | None = None
    readonly_changed: tuple[bool, bool] | None = None
    store_changed: tuple[bool | None, bool | None] | None = None
    compute_changed: tuple[str, str] | None = None
    related_changed: tuple[str, str] | None = None
    domain_changed: tuple[str, str] | None = None
    inverse_name_changed: tuple[str, str] | None = None
    selection_keys_changed: SelectionDiff | None = None
    depends_changed: tuple[list[str], list[str]] | None = None
    other_attrs_changed: dict[str, tuple] = field(default_factory=dict)

    @property
    def has_changes(self) -> bool:
        return any(
            [
                self.type_changed,
                self.comodel_changed,
                self.string_changed,
                self.required_changed,
                self.readonly_changed,
                self.store_changed,
                self.compute_changed,
                self.related_changed,
                self.domain_changed,
                self.inverse_name_changed,
                self.selection_keys_changed,
                self.depends_changed,
                self.other_attrs_changed,
            ]
        )


@dataclass
class FieldRenameDiff:
    old: str
    new: str
    confidence: float = 0.0


@dataclass
class FieldDiffs:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    renamed: list[FieldRenameDiff] = field(default_factory=list)
    modified: dict[str, FieldAttrDiff] = field(default_factory=dict)


@dataclass
class MethodDiff:
    """Changes to a single method."""

    name: str
    signature_changed: bool = False
    params_added: list[str] = field(default_factory=list)
    params_removed: list[str] = field(default_factory=list)
    params_reordered: bool = False
    decorators_changed: bool = False
    decorators_added: list[str] = field(default_factory=list)
    decorators_removed: list[str] = field(default_factory=list)
    super_call_added: bool = False
    super_call_removed: bool = False
    depends_changed: tuple[list[str], list[str]] | None = None
    body_changed: bool = False

    @property
    def has_changes(self) -> bool:
        return any(
            [
                self.signature_changed,
                self.params_added,
                self.params_removed,
                self.params_reordered,
                self.decorators_changed,
                self.decorators_added,
                self.decorators_removed,
                self.super_call_added,
                self.super_call_removed,
                self.depends_changed,
                self.body_changed,
            ]
        )


@dataclass
class MethodRenameDiff:
    old: str
    new: str


@dataclass
class MethodDiffs:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    renamed: list[MethodRenameDiff] = field(default_factory=list)
    modified: dict[str, MethodDiff] = field(default_factory=dict)


@dataclass
class ModelRenameDiff:
    old: str
    new: str


@dataclass
class ModelDiff:
    name: str
    field_diffs: FieldDiffs = field(default_factory=FieldDiffs)
    method_diffs: MethodDiffs = field(default_factory=MethodDiffs)
    inherit_changed: tuple[list[str], list[str]] | None = None
    inherits_changed: tuple[dict, dict] | None = None


@dataclass
class ModelDiffs:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    renamed: list[ModelRenameDiff] = field(default_factory=list)
    modified: dict[str, ModelDiff] = field(default_factory=dict)


@dataclass
class ArchChange:
    change_type: str  # "element_added", "element_removed", "attr_changed", "text_changed"
    xpath: str = ""
    element_tag: str = ""
    old_value: str = ""
    new_value: str = ""


@dataclass
class ViewDiff:
    xml_id: str
    model_changed: tuple[str, str] | None = None
    type_changed: tuple[str, str] | None = None
    inherit_id_changed: tuple[str, str] | None = None
    fields_added: list[str] = field(default_factory=list)
    fields_removed: list[str] = field(default_factory=list)
    arch_changed: bool = False
    arch_structural_changes: list[ArchChange] = field(default_factory=list)


@dataclass
class ViewDiffs:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    modified: dict[str, ViewDiff] = field(default_factory=dict)


@dataclass
class RouteDiff:
    controller: str
    method: str
    route_changed: tuple[list[str], list[str]] | None = None
    auth_changed: tuple[str, str] | None = None
    methods_changed: tuple[list[str], list[str]] | None = None
    params_changed: bool = False
    params_added: list[str] = field(default_factory=list)
    params_removed: list[str] = field(default_factory=list)


@dataclass
class ControllerDiffs:
    added_routes: list[RouteDiff] = field(default_factory=list)
    removed_routes: list[RouteDiff] = field(default_factory=list)
    modified_routes: dict[str, RouteDiff] = field(default_factory=dict)


@dataclass
class DataRecordDiff:
    xml_id: str
    model: str
    fields_added: list[str] = field(default_factory=list)
    fields_removed: list[str] = field(default_factory=list)
    fields_changed: dict[str, tuple[str, str]] = field(default_factory=dict)
    noupdate_changed: tuple[bool, bool] | None = None


@dataclass
class DataRecordDiffs:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    modified: dict[str, DataRecordDiff] = field(default_factory=dict)


@dataclass
class VersionDiff:
    from_version: str
    to_version: str
    model_diffs: ModelDiffs = field(default_factory=ModelDiffs)
    view_diffs: ViewDiffs = field(default_factory=ViewDiffs)
    controller_diffs: ControllerDiffs = field(default_factory=ControllerDiffs)
    data_record_diffs: DataRecordDiffs = field(default_factory=DataRecordDiffs)


# ---------------------------------------------------------------------------
# Deep diff engine
# ---------------------------------------------------------------------------


class DeepDiffEngine:
    """Compare two VersionSnapshots across all dimensions."""

    def diff(self, old: VersionSnapshot, new: VersionSnapshot) -> VersionDiff:
        """Produce comprehensive diff between two snapshots."""
        result = VersionDiff(
            from_version=old.version,
            to_version=new.version,
        )

        result.model_diffs = self._diff_models(old.models, new.models)
        result.view_diffs = self._diff_views(old.views, new.views)
        result.controller_diffs = self._diff_controllers(old.controllers, new.controllers)
        result.data_record_diffs = self._diff_data_records(old.data_records, new.data_records)

        return result

    # ---- Models ----

    def _diff_models(
        self,
        old: dict[str, ModelSnapshot],
        new: dict[str, ModelSnapshot],
    ) -> ModelDiffs:
        """Compare all models."""
        old_names = set(old.keys())
        new_names = set(new.keys())

        result = ModelDiffs(
            added=sorted(new_names - old_names),
            removed=sorted(old_names - new_names),
        )

        # Compare common models
        for name in sorted(old_names & new_names):
            model_diff = self._diff_single_model(old[name], new[name])
            if model_diff:
                result.modified[name] = model_diff

        return result

    def _diff_single_model(self, old: ModelSnapshot, new: ModelSnapshot) -> ModelDiff | None:
        """Compare a single model's fields, methods, inheritance."""
        diff = ModelDiff(name=old.name)
        has_changes = False

        # Field diffs
        diff.field_diffs = self._diff_fields(old.fields, new.fields, old.methods, new.methods)
        if diff.field_diffs.added or diff.field_diffs.removed or diff.field_diffs.modified:
            has_changes = True

        # Method diffs
        diff.method_diffs = self._diff_methods(old.methods, new.methods)
        if diff.method_diffs.added or diff.method_diffs.removed or diff.method_diffs.modified:
            has_changes = True

        # Inheritance chain changes
        if sorted(set(old.inherit_chain)) != sorted(set(new.inherit_chain)):
            diff.inherit_changed = (old.inherit_chain, new.inherit_chain)
            has_changes = True

        # _inherits changes
        if old.inherits_map != new.inherits_map:
            diff.inherits_changed = (old.inherits_map, new.inherits_map)
            has_changes = True

        return diff if has_changes else None

    # ---- Fields ----

    def _diff_fields(
        self,
        old_fields: dict[str, FieldDef],
        new_fields: dict[str, FieldDef],
        old_methods: dict[str, MethodDef],
        new_methods: dict[str, MethodDef],
    ) -> FieldDiffs:
        """Compare all fields of a model."""
        old_names = set(old_fields.keys())
        new_names = set(new_fields.keys())

        result = FieldDiffs(
            added=sorted(new_names - old_names),
            removed=sorted(old_names - new_names),
        )

        # Infer likely field renames between removed and added fields of compatible type/comodel
        if result.removed and result.added:
            from difflib import SequenceMatcher

            matched_added: set[str] = set()
            for rname in result.removed:
                old_f = old_fields[rname]
                best_target: str | None = None
                best_score = 0.0
                for aname in result.added:
                    if aname in matched_added:
                        continue
                    new_f = new_fields[aname]
                    if old_f.field_type != new_f.field_type:
                        continue
                    if (old_f.comodel_name or "") != (new_f.comodel_name or ""):
                        continue
                    ratio = SequenceMatcher(None, rname, aname).ratio()
                    if rname in aname or aname in rname:
                        ratio = max(ratio, 0.85)
                    if ratio >= 0.72 and ratio > best_score:
                        best_score = ratio
                        best_target = aname
                if best_target is not None:
                    matched_added.add(best_target)
                    result.renamed.append(FieldRenameDiff(old=rname, new=best_target, confidence=round(best_score, 2)))

        # Compare common fields at attribute level
        for name in sorted(old_names & new_names):
            attr_diff = self._diff_field_attrs(old_fields[name], new_fields[name], old_methods, new_methods)
            if attr_diff and attr_diff.has_changes:
                result.modified[name] = attr_diff

        return result

    def _diff_field_attrs(
        self,
        old: FieldDef,
        new: FieldDef,
        old_methods: dict[str, MethodDef],
        new_methods: dict[str, MethodDef],
    ) -> FieldAttrDiff | None:
        """Compare all attributes of a field."""
        diff = FieldAttrDiff(field_name=old.name)

        if old.field_type != new.field_type:
            diff.type_changed = (old.field_type, new.field_type)

        if old.comodel_name != new.comodel_name:
            diff.comodel_changed = (old.comodel_name, new.comodel_name)

        if old.string != new.string:
            diff.string_changed = (old.string, new.string)

        if old.required != new.required:
            diff.required_changed = (old.required, new.required)

        if old.readonly != new.readonly:
            diff.readonly_changed = (old.readonly, new.readonly)

        if old.store != new.store:
            diff.store_changed = (old.store, new.store)

        if old.compute != new.compute:
            diff.compute_changed = (old.compute, new.compute)

        if old.related != new.related:
            diff.related_changed = (old.related, new.related)

        if old.domain != new.domain:
            diff.domain_changed = (old.domain, new.domain)

        if old.inverse_name != new.inverse_name:
            diff.inverse_name_changed = (old.inverse_name, new.inverse_name)

        # Selection keys
        sel_diff = self._diff_selection_keys(old.selection_keys, new.selection_keys)
        if sel_diff:
            diff.selection_keys_changed = sel_diff

        # @api.depends changes (from compute method)
        depends_diff = self._diff_field_depends(old, new, old_methods, new_methods)
        if depends_diff:
            diff.depends_changed = depends_diff

        return diff if diff.has_changes else None

    def _diff_selection_keys(self, old: list[str], new: list[str]) -> SelectionDiff | None:
        """Compare selection field options."""
        old_set = set(old)
        new_set = set(new)

        if old_set == new_set:
            return None

        added = sorted(new_set - old_set)
        removed = sorted(old_set - new_set)

        if added or removed:
            return SelectionDiff(added_keys=added, removed_keys=removed)
        return None

    def _diff_field_depends(
        self,
        old_field: FieldDef,
        new_field: FieldDef,
        old_methods: dict[str, MethodDef],
        new_methods: dict[str, MethodDef],
    ) -> tuple[list[str], list[str]] | None:
        """Compare @api.depends for a computed field."""
        # Find compute method names
        old_compute = old_field.compute
        new_compute = new_field.compute

        if not old_compute and not new_compute:
            return None

        # Try finding the depends from the decorator_args
        old_deps: list[str] = []
        new_deps: list[str] = []

        # Look up by explicit compute name or _compute_<field> convention
        for compute_name in [old_compute, f"_compute_{old_field.name}"]:
            if compute_name in old_methods:
                old_deps = old_methods[compute_name].decorator_args.get("depends", [])
                if old_deps:
                    break

        for compute_name in [new_compute, f"_compute_{new_field.name}"]:
            if compute_name in new_methods:
                new_deps = new_methods[compute_name].decorator_args.get("depends", [])
                if new_deps:
                    break

        if sorted(old_deps) != sorted(new_deps):
            return (old_deps, new_deps)
        return None

    # ---- Methods ----

    def _diff_methods(
        self,
        old: dict[str, MethodDef],
        new: dict[str, MethodDef],
    ) -> MethodDiffs:
        """Compare all methods including signatures."""
        old_names = set(old.keys())
        new_names = set(new.keys())

        result = MethodDiffs(
            added=sorted(new_names - old_names),
            removed=sorted(old_names - new_names),
        )

        # Compare common methods
        for name in sorted(old_names & new_names):
            method_diff = self._diff_single_method(old[name], new[name])
            if method_diff and method_diff.has_changes:
                result.modified[name] = method_diff

        return result

    def _diff_single_method(self, old: MethodDef, new: MethodDef) -> MethodDiff | None:
        """Compare method parameters, decorators, super() calls, body."""
        diff = MethodDiff(name=old.name)

        # Parameter comparison
        old_param_names = [p.name for p in old.parameters]
        new_param_names = [p.name for p in new.parameters]

        if old_param_names != new_param_names:
            diff.signature_changed = True
            old_set = set(old_param_names)
            new_set = set(new_param_names)
            diff.params_added = sorted(new_set - old_set)
            diff.params_removed = sorted(old_set - new_set)

            # Check reordering (same params but different order)
            if old_set == new_set and old_param_names != new_param_names:
                diff.params_reordered = True

        # Decorator comparison
        old_dec_names = sorted({d.name for d in old.decorators})
        new_dec_names = sorted({d.name for d in new.decorators})
        if old_dec_names != new_dec_names:
            diff.decorators_changed = True
            old_dec_set = set(old_dec_names)
            new_dec_set = set(new_dec_names)
            diff.decorators_added = sorted(new_dec_set - old_dec_set)
            diff.decorators_removed = sorted(old_dec_set - new_dec_set)

        # Also check decorator args (even if names are the same)
        if not diff.decorators_changed:
            old_dec_raws = sorted(d.raw for d in old.decorators)
            new_dec_raws = sorted(d.raw for d in new.decorators)
            if old_dec_raws != new_dec_raws:
                diff.decorators_changed = True

        # super() call changes
        if not old.calls_super and new.calls_super:
            diff.super_call_added = True
        elif old.calls_super and not new.calls_super:
            diff.super_call_removed = True

        # @api.depends changes
        old_deps = old.decorator_args.get("depends", [])
        new_deps = new.decorator_args.get("depends", [])
        if sorted(old_deps) != sorted(new_deps):
            diff.depends_changed = (old_deps, new_deps)

        # Body changed (source comparison)
        if old.source and new.source and old.source.strip() != new.source.strip():
            diff.body_changed = True

        return diff if diff.has_changes else None

    # ---- Views ----

    def _diff_views(
        self,
        old: dict[str, ViewDef],
        new: dict[str, ViewDef],
    ) -> ViewDiffs:
        """Compare views by xml_id."""

        old_ids = set(old.keys())
        new_ids = set(new.keys())

        result = ViewDiffs(
            added=sorted(new_ids - old_ids),
            removed=sorted(old_ids - new_ids),
        )

        for xml_id in sorted(old_ids & new_ids):
            view_diff = self._diff_single_view(xml_id, old[xml_id], new[xml_id])
            if view_diff:
                result.modified[xml_id] = view_diff

        return result

    def _diff_single_view(self, xml_id: str, old: ViewDef, new: ViewDef) -> ViewDiff | None:
        """Compare a single view."""
        diff = ViewDiff(xml_id=xml_id)
        has_changes = False

        if old.model != new.model:
            diff.model_changed = (old.model, new.model)
            has_changes = True

        if old.view_type != new.view_type:
            diff.type_changed = (old.view_type, new.view_type)
            has_changes = True

        if old.inherit_id != new.inherit_id:
            diff.inherit_id_changed = (old.inherit_id, new.inherit_id)
            has_changes = True

        # Field reference changes
        old_fields = set(old.field_references)
        new_fields = set(new.field_references)
        diff.fields_added = sorted(new_fields - old_fields)
        diff.fields_removed = sorted(old_fields - new_fields)
        if diff.fields_added or diff.fields_removed:
            has_changes = True

        # Arch structural diff
        if old.arch != new.arch:
            diff.arch_changed = True
            has_changes = True
            diff.arch_structural_changes = self._diff_arch(old.arch, new.arch)

        return diff if has_changes else None

    def _diff_arch(self, old_arch: str, new_arch: str) -> list[ArchChange]:
        """Structural diff of view arch XML."""
        changes: list[ArchChange] = []

        try:
            old_tree = etree.fromstring(old_arch.encode() if isinstance(old_arch, str) else old_arch)
            new_tree = etree.fromstring(new_arch.encode() if isinstance(new_arch, str) else new_arch)
        except etree.XMLSyntaxError:
            # Try wrapping
            try:
                old_tree = etree.fromstring(f"<data>{old_arch}</data>".encode())
                new_tree = etree.fromstring(f"<data>{new_arch}</data>".encode())
            except etree.XMLSyntaxError:
                return changes

        self._compare_elements(old_tree, new_tree, "", changes)
        return changes

    def _compare_elements(
        self,
        old_elem: etree._Element,
        new_elem: etree._Element,
        parent_xpath: str,
        changes: list[ArchChange],
    ) -> None:
        """Recursively compare two XML elements."""
        tag = old_elem.tag if isinstance(old_elem.tag, str) else ""
        xpath = f"{parent_xpath}/{tag}" if parent_xpath else f"/{tag}"

        # Compare attributes
        old_attrs = dict(old_elem.attrib)
        new_attrs = dict(new_elem.attrib)
        for key in set(old_attrs) | set(new_attrs):
            old_val = old_attrs.get(key, "")
            new_val = new_attrs.get(key, "")
            if old_val != new_val:
                changes.append(
                    ArchChange(
                        change_type="attr_changed",
                        xpath=xpath,
                        element_tag=tag,
                        old_value=f"{key}={old_val!r}" if old_val else f"-{key}",
                        new_value=f"{key}={new_val!r}" if new_val else f"-{key}",
                    )
                )

        # Compare text
        old_text = (old_elem.text or "").strip()
        new_text = (new_elem.text or "").strip()
        if old_text != new_text:
            changes.append(
                ArchChange(
                    change_type="text_changed",
                    xpath=xpath,
                    element_tag=tag,
                    old_value=old_text[:100],
                    new_value=new_text[:100],
                )
            )

        # Compare children by matching tags
        old_children = list(old_elem)
        new_children = list(new_elem)

        # Build tag-based index for matching
        old_by_key = {}
        for i, child in enumerate(old_children):
            key = _element_key(child, i)
            old_by_key[key] = child

        new_by_key = {}
        for i, child in enumerate(new_children):
            key = _element_key(child, i)
            new_by_key[key] = child

        old_keys = set(old_by_key.keys())
        new_keys = set(new_by_key.keys())

        # Removed elements
        for key in sorted(old_keys - new_keys):
            child = old_by_key[key]
            child_tag = child.tag if isinstance(child.tag, str) else ""
            changes.append(
                ArchChange(
                    change_type="element_removed",
                    xpath=f"{xpath}/{child_tag}",
                    element_tag=child_tag,
                    old_value=_element_summary(child),
                )
            )

        # Added elements
        for key in sorted(new_keys - old_keys):
            child = new_by_key[key]
            child_tag = child.tag if isinstance(child.tag, str) else ""
            changes.append(
                ArchChange(
                    change_type="element_added",
                    xpath=f"{xpath}/{child_tag}",
                    element_tag=child_tag,
                    new_value=_element_summary(child),
                )
            )

        # Recurse into common elements
        for key in sorted(old_keys & new_keys):
            self._compare_elements(old_by_key[key], new_by_key[key], xpath, changes)

    # ---- Controllers ----

    def _diff_controllers(
        self,
        old: dict[str, ControllerDef],
        new: dict[str, ControllerDef],
    ) -> ControllerDiffs:
        """Compare controllers and routes."""
        result = ControllerDiffs()

        old_names = set(old.keys())
        new_names = set(new.keys())

        # Completely new controllers -> all routes are added
        for ctrl_name in sorted(new_names - old_names):
            for route_name, route_def in new[ctrl_name].routes.items():
                result.added_routes.append(
                    RouteDiff(
                        controller=ctrl_name,
                        method=route_name,
                        route_changed=([], route_def.route),
                        auth_changed=("", route_def.auth),
                    )
                )

        # Removed controllers -> all routes are removed
        for ctrl_name in sorted(old_names - new_names):
            for route_name, route_def in old[ctrl_name].routes.items():
                result.removed_routes.append(
                    RouteDiff(
                        controller=ctrl_name,
                        method=route_name,
                        route_changed=(route_def.route, []),
                    )
                )

        # Common controllers -> compare routes
        for ctrl_name in sorted(old_names & new_names):
            old_ctrl = old[ctrl_name]
            new_ctrl = new[ctrl_name]

            old_routes = set(old_ctrl.routes.keys())
            new_routes = set(new_ctrl.routes.keys())

            for route_name in sorted(new_routes - old_routes):
                rd = new_ctrl.routes[route_name]
                result.added_routes.append(
                    RouteDiff(
                        controller=ctrl_name,
                        method=route_name,
                        route_changed=([], rd.route),
                    )
                )

            for route_name in sorted(old_routes - new_routes):
                rd = old_ctrl.routes[route_name]
                result.removed_routes.append(
                    RouteDiff(
                        controller=ctrl_name,
                        method=route_name,
                        route_changed=(rd.route, []),
                    )
                )

            for route_name in sorted(old_routes & new_routes):
                rd = self._diff_route(
                    ctrl_name,
                    route_name,
                    old_ctrl.routes[route_name],
                    new_ctrl.routes[route_name],
                )
                if rd:
                    key = f"{ctrl_name}.{route_name}"
                    result.modified_routes[key] = rd

        return result

    def _diff_route(
        self,
        ctrl_name: str,
        method_name: str,
        old: RouteDef,
        new: RouteDef,
    ) -> RouteDiff | None:
        """Compare two routes."""

        diff = RouteDiff(controller=ctrl_name, method=method_name)
        has_changes = False

        if old.route != new.route:
            diff.route_changed = (old.route, new.route)
            has_changes = True

        if old.auth != new.auth:
            diff.auth_changed = (old.auth, new.auth)
            has_changes = True

        if sorted(old.methods) != sorted(new.methods):
            diff.methods_changed = (old.methods, new.methods)
            has_changes = True

        # Parameter comparison
        old_params = {p.name for p in old.parameters}
        new_params = {p.name for p in new.parameters}
        if old_params != new_params:
            diff.params_changed = True
            diff.params_added = sorted(new_params - old_params)
            diff.params_removed = sorted(old_params - new_params)
            has_changes = True

        return diff if has_changes else None

    # ---- Data Records ----

    def _diff_data_records(
        self,
        old: dict[str, DataRecordDef],
        new: dict[str, DataRecordDef],
    ) -> DataRecordDiffs:
        """Compare data records by xml_id."""

        old_ids = set(old.keys())
        new_ids = set(new.keys())

        result = DataRecordDiffs(
            added=sorted(new_ids - old_ids),
            removed=sorted(old_ids - new_ids),
        )

        for xml_id in sorted(old_ids & new_ids):
            dr_diff = self._diff_single_record(xml_id, old[xml_id], new[xml_id])
            if dr_diff:
                result.modified[xml_id] = dr_diff

        return result

    def _diff_single_record(self, xml_id: str, old: DataRecordDef, new: DataRecordDef) -> DataRecordDiff | None:
        """Compare a single data record."""
        diff = DataRecordDiff(xml_id=xml_id, model=old.model)
        has_changes = False

        old_fields = set(old.fields.keys())
        new_fields = set(new.fields.keys())

        diff.fields_added = sorted(new_fields - old_fields)
        diff.fields_removed = sorted(old_fields - new_fields)
        if diff.fields_added or diff.fields_removed:
            has_changes = True

        for fname in sorted(old_fields & new_fields):
            if old.fields[fname] != new.fields[fname]:
                diff.fields_changed[fname] = (old.fields[fname], new.fields[fname])
                has_changes = True

        if old.noupdate != new.noupdate:
            diff.noupdate_changed = (old.noupdate, new.noupdate)
            has_changes = True

        return diff if has_changes else None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _element_key(elem: etree._Element, index: int) -> str:
    """Create a matching key for an XML element (tag + identifying attrs)."""
    tag = elem.tag if isinstance(elem.tag, str) else ""
    # Use identifying attributes for matching
    name = elem.get("name", "")
    id_val = elem.get("id", "")
    if name:
        return f"{tag}[@name={name!r}]"
    if id_val:
        return f"{tag}[@id={id_val!r}]"
    # Fallback to tag + position
    return f"{tag}[{index}]"


def _element_summary(elem: etree._Element) -> str:
    """Create a short summary of an element."""
    tag = elem.tag if isinstance(elem.tag, str) else ""
    attrs = " ".join(f'{k}="{v}"' for k, v in elem.attrib.items())
    return f"<{tag} {attrs}>" if attrs else f"<{tag}>"
