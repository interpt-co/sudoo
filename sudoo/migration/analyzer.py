"""Analyze custom modules for migration impacts."""

from dataclasses import dataclass, field
from pathlib import Path

from sudoo.intelligence.module_parser import ModuleInfo, parse_module
from sudoo.intelligence.view_analyzer import analyze_view_arch
from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges


@dataclass
class MigrationImpact:
    """A single migration impact."""

    category: str  # "field_rename", "field_removal", "view_change", "method_rename", etc.
    severity: str  # "high", "medium", "low"
    description: str
    file: str = ""
    line: int = 0
    auto_fixable: bool = False
    fix_description: str = ""
    # Structured metadata for script generation (model, old_name, new_name, xml_id, etc.)
    extras: dict = field(default_factory=dict)


@dataclass
class MigrationReport:
    """Complete migration analysis report."""

    module_name: str
    from_version: str
    to_version: str
    impacts: list[MigrationImpact] = field(default_factory=list)
    module_info: ModuleInfo | None = None
    knowledge: VersionChanges | None = None

    def print_report(self, console) -> None:
        """Print the migration report."""
        console.print(f"\n[bold]Migration Analysis: {self.module_name}[/bold]")
        console.print(f"[dim]{self.from_version} -> {self.to_version}[/dim]\n")

        # The list is short, so an empty report is not a proof.
        advice = f"Your assistant finds more with the tool odoo_check_module, for version {self.to_version}."
        if not self.impacts:
            console.print(f"Nothing in this module is in the list of known changes. {advice}")
            return

        # Group by severity
        high = [i for i in self.impacts if i.severity == "high"]
        medium = [i for i in self.impacts if i.severity == "medium"]
        low = [i for i in self.impacts if i.severity == "low"]

        if high:
            console.print(f"[bold red]HIGH severity ({len(high)}):[/bold red]")
            for impact in high:
                _print_impact(console, impact)

        if medium:
            console.print(f"\n[bold yellow]MEDIUM severity ({len(medium)}):[/bold yellow]")
            for impact in medium:
                _print_impact(console, impact)

        if low:
            console.print(f"\n[bold blue]LOW severity ({len(low)}):[/bold blue]")
            for impact in low:
                _print_impact(console, impact)

        auto_fixable = sum(1 for i in self.impacts if i.auto_fixable)
        console.print(f"\n[dim]Total: {len(self.impacts)} impacts ({auto_fixable} auto-fixable)[/dim]")
        console.print(f"These are the changes that are in the list of known changes. {advice}")


def _print_impact(console, impact: MigrationImpact) -> None:
    """Print a single impact."""
    prefix = "[auto]" if impact.auto_fixable else "[manual]"
    location = f" ({impact.file}:{impact.line})" if impact.file else ""
    console.print(f"  {prefix} [{impact.category}] {impact.description}{location}", markup=False)
    if impact.fix_description:
        console.print(f"    Fix: {impact.fix_description}", markup=False)


class MigrationAnalyzer:
    """Analyze a module for migration impacts."""

    def __init__(self) -> None:
        self._kb_loader = KnowledgeLoader()

    def analyze(self, module_path: Path, from_version: str, to_version: str) -> MigrationReport:
        """Analyze a module for migration impacts between versions."""
        # Parse the module
        module_info = parse_module(module_path)

        # Load knowledge base
        knowledge = self._kb_loader.load(from_version, to_version)

        report = MigrationReport(
            module_name=module_info.name,
            from_version=from_version,
            to_version=to_version,
            module_info=module_info,
            knowledge=knowledge,
        )

        # Check field renames
        self._check_field_renames(report, module_info, knowledge)

        # Check field removals
        self._check_field_removals(report, module_info, knowledge)

        # Check view changes
        self._check_view_changes(report, module_info, knowledge)

        # Check method renames
        self._check_method_renames(report, module_info, knowledge)

        # Check manifest version
        self._check_manifest_version(report, module_info, to_version)

        # Check new change types
        self._check_field_attribute_changes(report, module_info, knowledge)
        self._check_selection_changes(report, module_info, knowledge)
        self._check_method_signature_changes(report, module_info, knowledge)
        self._check_controller_changes(report, module_info, knowledge)
        self._check_view_arch_changes(report, module_info, knowledge)

        return report

    def _check_field_renames(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module references renamed fields."""
        for rename in kb.field_renames:
            for model_name, model_def in module.models.items():
                # Check if the model inherits the affected model
                if rename.model not in (model_name, *model_def.inherit):
                    continue

                # Check if any field references the old field name
                for field_name, field_def in model_def.fields.items():
                    if field_def.related and rename.old in field_def.related:
                        report.impacts.append(
                            MigrationImpact(
                                category="field_rename",
                                severity="high",
                                description=f"Field '{rename.model}.{rename.old}' renamed to '{rename.new}', "
                                f"referenced in related field '{field_name}'",
                                file=model_def.source_file,
                                auto_fixable=True,
                                fix_description=f"Update related reference from '{rename.old}' to '{rename.new}'",
                                extras={"model": rename.model, "old_name": rename.old, "new_name": rename.new},
                            )
                        )

    def _check_field_removals(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module references removed fields."""
        for removal in kb.field_removals:
            for model_name, model_def in module.models.items():
                if removal.model not in (model_name, *model_def.inherit):
                    continue

                for field_name, field_def in model_def.fields.items():
                    if field_def.related and removal.field in field_def.related:
                        report.impacts.append(
                            MigrationImpact(
                                category="field_removal",
                                severity="high",
                                description=f"Field '{removal.model}.{removal.field}' was removed, "
                                f"referenced in related field '{field_name}'",
                                file=model_def.source_file,
                                auto_fixable=False,
                                fix_description=f"Remove or replace reference to '{removal.field}'",
                                extras={"model": removal.model, "field": removal.field},
                            )
                        )

            # Check views for references to removed fields
            for view in module.views:
                if view.model == removal.model and removal.field in view.arch:
                    report.impacts.append(
                        MigrationImpact(
                            category="field_removal",
                            severity="high",
                            description=f"View '{view.xml_id}' references removed field '{removal.field}'",
                            file=view.source_file,
                            auto_fixable=False,
                            fix_description=f"Remove field '{removal.field}' from view",
                        )
                    )

    def _check_view_changes(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check for deprecated view elements."""
        for view in module.views:
            if not view.arch:
                continue

            analysis = analyze_view_arch(view.arch, xml_id=view.xml_id, model=view.model)

            if analysis.uses_tree_tag:
                report.impacts.append(
                    MigrationImpact(
                        category="view_change",
                        severity="medium",
                        description=f"View '{view.xml_id}' uses deprecated <tree> tag",
                        file=view.source_file,
                        auto_fixable=True,
                        fix_description="Replace <tree> with <list>",
                    )
                )

            if analysis.uses_expand_attr:
                report.impacts.append(
                    MigrationImpact(
                        category="view_change",
                        severity="low",
                        description=f"View '{view.xml_id}' uses deprecated 'expand' attribute",
                        file=view.source_file,
                        auto_fixable=True,
                        fix_description="Remove 'expand' attribute from search group",
                    )
                )

            for dep in analysis.deprecated_elements:
                report.impacts.append(
                    MigrationImpact(
                        category="view_change",
                        severity="medium",
                        description=f"View '{view.xml_id}' uses deprecated element: {dep}",
                        file=view.source_file,
                        auto_fixable=False,
                    )
                )

    def _check_method_renames(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module calls renamed methods."""
        for rename in kb.method_renames:
            for model_name, model_def in module.models.items():
                if rename.model not in (model_name, *model_def.inherit):
                    continue

                # Check if any method body might call the old method
                if rename.old in model_def.methods:
                    report.impacts.append(
                        MigrationImpact(
                            category="method_rename",
                            severity="medium",
                            description=f"Method '{rename.model}.{rename.old}()' renamed to '{rename.new}()'",
                            file=model_def.source_file,
                            auto_fixable=True,
                            fix_description=f"Rename method call from '{rename.old}' to '{rename.new}'",
                        )
                    )

    def _check_manifest_version(self, report: MigrationReport, module: ModuleInfo, to_version: str) -> None:
        """Check if manifest version needs updating."""
        current = module.manifest.version
        target_major = to_version.split(".")[0]

        if current and not current.startswith(f"{target_major}."):
            report.impacts.append(
                MigrationImpact(
                    category="manifest",
                    severity="medium",
                    description=f"Module version '{current}' needs to be updated for {to_version}",
                    auto_fixable=True,
                    fix_description=f"Update version to '{target_major}.0.1.0.0' in __manifest__.py",
                )
            )

    def _check_field_attribute_changes(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module is affected by field attribute changes."""
        for change in kb.field_attribute_changes:
            for model_name, model_def in module.models.items():
                if change.model not in (model_name, *model_def.inherit):
                    continue

                # If the module defines or uses this field, it may be affected
                if change.field in model_def.fields:
                    report.impacts.append(
                        MigrationImpact(
                            category="field_attribute_change",
                            severity="medium",
                            description=(
                                f"Field '{change.model}.{change.field}' attribute '{change.attribute}' "
                                f"changed from '{change.old_value}' to '{change.new_value}'"
                            ),
                            file=model_def.source_file,
                            auto_fixable=False,
                            fix_description=f"Review field '{change.field}' for attribute change",
                        )
                    )

    def _check_selection_changes(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module references changed selection values."""
        for change in kb.selection_changes:
            for model_name, model_def in module.models.items():
                if change.model not in (model_name, *model_def.inherit):
                    continue

                # Check if the module defines or extends this selection field
                if change.field in model_def.fields:
                    field_def = model_def.fields[change.field]
                    # Check if any of the module's selection keys were removed
                    if change.removed_keys and field_def.selection_keys:
                        affected = set(field_def.selection_keys) & set(change.removed_keys)
                        if affected:
                            report.impacts.append(
                                MigrationImpact(
                                    category="selection_change",
                                    severity="high",
                                    description=(
                                        f"Selection field '{change.model}.{change.field}' "
                                        f"removed keys: {sorted(affected)}"
                                    ),
                                    file=model_def.source_file,
                                    auto_fixable=False,
                                    fix_description="Update selection values to match new version",
                                )
                            )

    def _check_method_signature_changes(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module overrides methods with changed signatures."""
        for change in kb.method_signature_changes:
            for model_name, model_def in module.models.items():
                if change.model not in (model_name, *model_def.inherit):
                    continue

                if change.method in model_def.methods:
                    parts = []
                    if change.params_added:
                        parts.append(f"added params: {change.params_added}")
                    if change.params_removed:
                        parts.append(f"removed params: {change.params_removed}")
                    if change.decorators_changed:
                        parts.append("decorators changed")

                    report.impacts.append(
                        MigrationImpact(
                            category="method_signature_change",
                            severity="high",
                            description=(
                                f"Method '{change.model}.{change.method}()' signature changed: {'; '.join(parts)}"
                            ),
                            file=model_def.source_file,
                            auto_fixable=False,
                            fix_description=f"Update method '{change.method}' signature",
                        )
                    )

    def _check_controller_changes(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module inherits from changed controllers."""
        for change in kb.controller_changes:
            for ctrl_name, ctrl_def in module.controllers.items():
                # Check if this controller inherits from the changed controller
                # or has the same name
                if ctrl_name != change.controller and ctrl_def.inherit != change.controller:
                    continue

                if change.method in ctrl_def.routes:
                    parts = []
                    if change.route_changed:
                        parts.append("route")
                    if change.auth_changed:
                        parts.append("auth")
                    if change.params_changed:
                        parts.append("params")

                    report.impacts.append(
                        MigrationImpact(
                            category="controller_change",
                            severity="medium",
                            description=(
                                f"Controller '{change.controller}.{change.method}' changed: {', '.join(parts)}"
                            ),
                            file=ctrl_def.source_file,
                            auto_fixable=False,
                            fix_description=f"Review controller method '{change.method}'",
                        )
                    )

    def _check_view_arch_changes(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Check if the module's inherited views are affected by arch changes."""
        for change in kb.view_arch_changes:
            for view in module.views:
                # Check if this view inherits from the changed view
                if view.inherit_id == change.xml_id:
                    report.impacts.append(
                        MigrationImpact(
                            category="view_arch_change",
                            severity="medium",
                            description=(
                                f"View '{view.xml_id}' inherits from '{change.xml_id}' "
                                f"which has arch changes: {change.description}"
                            ),
                            file=view.source_file,
                            auto_fixable=False,
                            fix_description="Review inherited view for compatibility",
                        )
                    )
