"""Analyze custom modules for migration impacts."""

from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from sudoo.intelligence.module_parser import ModuleInfo, parse_module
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

        if self.knowledge and self.knowledge.gap_note:
            console.print(f"[yellow]{self.knowledge.gap_note}[/yellow]\n")
        if not self.impacts:
            console.print("Nothing found in the change list. Run odoo_check_module for the new version as well.")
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


def _print_impact(console, impact: MigrationImpact) -> None:
    """Print a single impact."""
    prefix = "[auto]" if impact.auto_fixable else "[manual]"
    location = f" ({impact.file}:{impact.line})" if impact.file else ""
    console.print(f"  {prefix} [{impact.category}] {impact.description}{location}")
    if impact.fix_description:
        console.print(f"    Fix: {impact.fix_description}")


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
        """Find what stands in a view and is no longer accepted somewhere between the two versions."""
        for view in module.views:
            try:
                arch = etree.fromstring(f"<data>{view.arch}</data>")
            except etree.XMLSyntaxError:
                continue
            for change in kb.view_changes:
                if change.xpath and arch.xpath(change.xpath):
                    report.impacts.append(
                        MigrationImpact(
                            category="view_change",
                            severity="high",
                            description=f"View '{view.xml_id}' still has {change.old}, now it is {change.new}",
                            file=view.source_file,
                            auto_fixable=change.type == "element_rename",
                            fix_description=change.note,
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
