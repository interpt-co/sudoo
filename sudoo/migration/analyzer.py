"""Analyze custom modules for migration impacts."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from sudoo.intelligence.module_parser import ModelDef, ModuleInfo, parse_module
from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges, changed_modules
from sudoo.knowledge.old_forms import find_old_forms, line_list, read_module

_LEVEL = {"critical": "high", "warning": "medium", "info": "low"}
_FIELD_IN_XPATH = re.compile(r"""field\[@name=['"](\w+)['"]\]""")


def next_step(to_version: str) -> str:
    """What this analysis leaves out, and where to look for it."""
    return (
        "This list has the known changes that break most modules, not every change. Before you upgrade, run "
        f"odoo_check_module for {to_version}, which compares the module with Odoo {to_version} itself, and test it."
    )


@dataclass
class MigrationImpact:
    """A single migration impact."""

    category: str  # "known_change", "dependency", "field_rename", "field_removal", "method_rename", "manifest"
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
            console.print(f"Nothing found. {next_step(self.to_version)}", markup=False)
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
        console.print(next_step(self.to_version), markup=False)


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

        files = read_module(module_path)
        self._check_known_changes(report, files, knowledge)
        self._check_dependencies(report, module_info, knowledge)
        self._check_fields(report, module_info, files, knowledge)

        # Check method renames
        self._check_method_renames(report, module_info, knowledge)

        # Check manifest version
        self._check_manifest_version(report, module_info, to_version)

        return report

    def _check_known_changes(self, report: MigrationReport, files: dict[str, str], kb: VersionChanges) -> None:
        """Find the code that is written in the way of the old version."""
        told: dict[str, set[tuple[str, int]]] = {}  # where a change of a model is reported already
        for change, places in find_old_forms(files, [c for c in kb.gotchas if c.area != "modules"]):
            known = (
                set().union(*(told.get(model, set()) for model in change.models)) if change.area == "models" else set()
            )
            for place in places:
                lines = [line for line in place.lines if (place.path, line) not in known]
                if not lines:
                    continue
                for model in change.models:
                    told.setdefault(model, set()).update((place.path, line) for line in lines)
                doubt = "" if place.certain else "This can be the old form or right code, so look at it. "
                more = f" Also on line {line_list(lines[1:])}." if lines[1:] else ""
                report.impacts.append(
                    MigrationImpact(
                        category="known_change",
                        severity=_LEVEL.get(change.severity, "low") if place.certain else "medium",
                        description=f"{doubt}{change.description}{more}",
                        file=place.path,
                        line=lines[0],
                        fix_description=change.migration,
                    )
                )

    def _check_dependencies(self, report: MigrationReport, module: ModuleInfo, kb: VersionChanges) -> None:
        """Find modules in `depends` that Odoo merged, renamed or dropped."""
        for change in changed_modules(kb):
            if change.name in module.manifest.depends:
                report.impacts.append(
                    MigrationImpact(
                        category="dependency",
                        severity=_LEVEL[change.severity],
                        description=f"The module `{change.name}` in `depends` {change.what}",
                        file="__manifest__.py",
                        line=1,
                        fix_description=change.instead,
                    )
                )

    def _check_fields(
        self, report: MigrationReport, module: ModuleInfo, files: dict[str, str], kb: VersionChanges
    ) -> None:
        """Find fields that got another name or are gone, where the module says of which model they are."""
        own = {(model.name, name) for model in module.models.values() for name in model.fields}
        new_name = {(r.model, r.old): r for r in kb.field_renames if (r.model, r.old) not in own}
        gone = {(r.model, r.field): r for r in kb.field_removals if (r.model, r.field) not in own}

        def tell(model: str, name: str, where: str, file: str, line: int, in_code: bool) -> None:
            if rename := new_name.get((model, name)):
                report.impacts.append(
                    MigrationImpact(
                        category="field_rename" if in_code else "field_in_xml",
                        severity="high",
                        description=f"Field '{model}.{name}' renamed to '{rename.new}', {where}",
                        file=file,
                        line=line,
                        auto_fixable=in_code,
                        fix_description=f"Write '{rename.new}' instead of '{name}'.{_sentence(rename.note)}",
                        extras={"model": model, "old_name": name, "new_name": rename.new},
                    )
                )
            elif removal := gone.get((model, name)):
                report.impacts.append(
                    MigrationImpact(
                        category="field_removal" if in_code else "field_in_xml",
                        severity="high",
                        description=f"Field '{model}.{name}' was removed, {where}",
                        file=file,
                        line=line,
                        fix_description=removal.note or f"Remove or replace the reference to '{name}'",
                        extras={"model": model, "field": name},
                    )
                )

        for model_def in module.models.values():
            for field_name, field_def in model_def.fields.items():
                for model, name in _related_fields(module, model_def, field_def.related):
                    tell(model, name, f"referenced in related field '{field_name}'", model_def.source_file, 0, True)
        for path, text in files.items():
            if path.endswith(".xml") and "static/" not in path:
                for model, name, line in _xml_fields(text):
                    tell(model, name, "used in this file", path, line, False)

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


def _sentence(note: str) -> str:
    return f" {note}." if note else ""


def _related_fields(module: ModuleInfo, model_def: ModelDef, related: str) -> Iterator[tuple[str, str]]:
    """The fields on a path such as `order_id.partner_id`, each with its model, as far as the module says it."""
    models = {model_def.name, *model_def.inherit}
    for name in related.split(".") if related else ():
        yield from ((model, name) for model in sorted(models))
        classes = (cls for cls in module.models.values() if models & {cls.name, *cls.inherit})
        linked = next((cls.fields[name].comodel_name for cls in classes if name in cls.fields), "")
        if not linked:
            return
        models = {linked}


def _xml_fields(text: str) -> Iterator[tuple[str, str, int]]:
    """The fields that records set and views show, with their model and line."""
    try:
        root = etree.fromstring(text.encode())
    except etree.XMLSyntaxError:
        return
    for record in root.iter("record"):
        model = record.get("model") or ""
        fields = {node.get("name") or "": node for node in record.findall("field")}
        yield from ((model, name, node.sourceline or 1) for name, node in fields.items())
        if model == "ir.ui.view" and "model" in fields and "arch" in fields:
            shown = (fields["model"].text or "").strip()
            yield from ((shown, name, line) for name, line in _shown_fields(fields["arch"]))


def _shown_fields(part: etree._Element) -> Iterator[tuple[str, int]]:
    """The fields of the model of a view. What stands inside a field is about the model behind that field."""
    for node in part.iterchildren(etree.Element):
        inside = True
        if node.tag == "field":
            yield node.get("name") or "", node.sourceline or 1
            inside = node.get("position") in ("after", "before", "replace")
        elif node.tag == "xpath":
            path = node.get("expr") or ""
            if named := _FIELD_IN_XPATH.search(path):
                yield named[1], node.sourceline or 1
                inside = "/" not in path[named.end() :]
        if inside:
            yield from _shown_fields(node)
