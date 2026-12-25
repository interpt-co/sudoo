"""Load and merge YAML knowledge files."""

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from sudoo.config import get_config
from sudoo.exceptions import KnowledgeError

_VERSION = re.compile(r"\d+\.0")


@dataclass
class FieldRename:
    model: str
    old: str
    new: str
    note: str = ""
    confidence: float | None = None


@dataclass
class FieldRemoval:
    model: str
    field: str
    note: str = ""


@dataclass
class FieldValueChange:
    model: str
    field: str
    old_value: str
    new_value: str


@dataclass
class ModelRename:
    old: str
    new: str


@dataclass
class ViewChange:
    type: str
    old: str = ""
    new: str = ""
    element: str = ""
    attribute: str = ""
    note: str = ""
    # What stands in a file that still has the old form, such as `attrs=`. An upgrade plan looks for it in the
    # files of a module, and leaves a change without it out.
    code: list[str] = field(default_factory=list)


@dataclass
class MethodRename:
    model: str
    old: str
    new: str
    confidence: float | None = None


@dataclass
class JsChange:
    type: str
    module: str = ""
    from_bundle: str = ""
    to_bundle: str = ""
    old: str = ""
    new: str = ""


@dataclass
class FieldAttributeChange:
    """A change to a field's attributes (required, readonly, store, domain, etc.)."""

    model: str
    field: str
    attribute: str  # "required", "readonly", "store", "domain", etc.
    old_value: str
    new_value: str


@dataclass
class SelectionChange:
    """A change to selection field options."""

    model: str
    field: str
    added_keys: list[str] = field(default_factory=list)
    removed_keys: list[str] = field(default_factory=list)


@dataclass
class MethodSignatureChange:
    """A change to a method's signature."""

    model: str
    method: str
    params_added: list[str] = field(default_factory=list)
    params_removed: list[str] = field(default_factory=list)
    decorators_changed: bool = False


@dataclass
class ControllerChange:
    """A change to a controller route."""

    controller: str
    method: str
    route_changed: bool = False
    auth_changed: bool = False
    params_changed: bool = False


@dataclass
class ViewArchChange:
    """A structural change in a view arch."""

    xml_id: str
    model: str
    change_type: str
    description: str


@dataclass
class ModuleMerge:
    """A module that was merged into another module."""

    old: str  # module that was removed/merged
    new: str  # module it was merged into
    note: str = ""


@dataclass
class Gotcha:
    """A non-obvious migration gotcha that the diff engine cannot detect."""

    severity: str  # "critical", "warning", "info"
    area: str  # module or functional area
    description: str  # what changed and why it's non-obvious
    migration: str  # what to do about it
    models: list[str] = field(default_factory=list)
    since: str = ""  # version where this applies
    code: list[str] = field(default_factory=list)  # as for ViewChange


@dataclass
class VersionChanges:
    """All known changes between two Odoo versions."""

    from_version: str = ""
    to_version: str = ""
    field_renames: list[FieldRename] = field(default_factory=list)
    field_removals: list[FieldRemoval] = field(default_factory=list)
    field_value_changes: list[FieldValueChange] = field(default_factory=list)
    model_renames: list[ModelRename] = field(default_factory=list)
    view_changes: list[ViewChange] = field(default_factory=list)
    method_renames: list[MethodRename] = field(default_factory=list)
    js_changes: list[JsChange] = field(default_factory=list)
    field_attribute_changes: list[FieldAttributeChange] = field(default_factory=list)
    selection_changes: list[SelectionChange] = field(default_factory=list)
    method_signature_changes: list[MethodSignatureChange] = field(default_factory=list)
    controller_changes: list[ControllerChange] = field(default_factory=list)
    view_arch_changes: list[ViewArchChange] = field(default_factory=list)
    module_merges: list[ModuleMerge] = field(default_factory=list)
    gotchas: list[Gotcha] = field(default_factory=list)
    # Steps between the two versions that have no change list.
    missing_steps: list[tuple[str, str]] = field(default_factory=list)

    @property
    def gap_note(self) -> str:
        """What to tell when a step has no change list, or ""."""
        if not self.missing_steps:
            return ""
        steps = ", ".join(f"{old} to {new}" for old, new in self.missing_steps)
        return (
            f"sudoo has no change list for {steps}, so it cannot say what has to change. Your assistant can compare "
            "the versions with the tool odoo_diff. You can also add a list of your own with `sudoo kb update --file`."
        )

    def print_summary(self, console) -> None:
        """Print a summary of changes to the console."""
        console.print(f"\n[bold]Changes from {self.from_version} to {self.to_version}:[/bold]\n")

        if self.model_renames:
            console.print(f"[cyan]Model renames ({len(self.model_renames)}):[/cyan]")
            for r in self.model_renames:
                console.print(f"  {r.old} -> {r.new}", markup=False)

        if self.field_renames:
            console.print(f"\n[cyan]Field renames ({len(self.field_renames)}):[/cyan]")
            for r in self.field_renames:
                note = f" ({r.note})" if r.note else ""
                console.print(f"  {r.model}.{r.old} -> {r.new}{note}", markup=False)

        if self.field_removals:
            console.print(f"\n[cyan]Field removals ({len(self.field_removals)}):[/cyan]")
            for r in self.field_removals:
                note = f" ({r.note})" if r.note else ""
                console.print(f"  {r.model}.{r.field}{note}", markup=False)

        if self.field_value_changes:
            console.print(f"\n[cyan]Field value changes ({len(self.field_value_changes)}):[/cyan]")
            for c in self.field_value_changes:
                console.print(f"  {c.model}.{c.field}: '{c.old_value}' -> '{c.new_value}'", markup=False)

        if self.field_attribute_changes:
            console.print(f"\n[cyan]Field attribute changes ({len(self.field_attribute_changes)}):[/cyan]")
            for c in self.field_attribute_changes:
                console.print(f"  {c.model}.{c.field}.{c.attribute}: '{c.old_value}' -> '{c.new_value}'", markup=False)

        if self.selection_changes:
            console.print(f"\n[cyan]Selection changes ({len(self.selection_changes)}):[/cyan]")
            for c in self.selection_changes:
                parts = []
                if c.added_keys:
                    parts.append(f"+{c.added_keys}")
                if c.removed_keys:
                    parts.append(f"-{c.removed_keys}")
                console.print(f"  {c.model}.{c.field}: {', '.join(parts)}", markup=False)

        if self.view_changes:
            console.print(f"\n[cyan]View changes ({len(self.view_changes)}):[/cyan]")
            for c in self.view_changes:
                if c.old and c.new:
                    console.print(f"  [{c.type}] {c.old} -> {c.new}", markup=False)
                elif c.element and c.attribute:
                    console.print(f"  [{c.type}] {c.element}: removed '{c.attribute}'", markup=False)

        if self.view_arch_changes:
            console.print(f"\n[cyan]View arch changes ({len(self.view_arch_changes)}):[/cyan]")
            for c in self.view_arch_changes:
                console.print(f"  [{c.change_type}] {c.xml_id}: {c.description}", markup=False)

        if self.method_renames:
            console.print(f"\n[cyan]Method renames ({len(self.method_renames)}):[/cyan]")
            for r in self.method_renames:
                console.print(f"  {r.model}.{r.old}() -> {r.new}()", markup=False)

        if self.method_signature_changes:
            console.print(f"\n[cyan]Method signature changes ({len(self.method_signature_changes)}):[/cyan]")
            for c in self.method_signature_changes:
                parts = []
                if c.params_added:
                    parts.append(f"+params: {c.params_added}")
                if c.params_removed:
                    parts.append(f"-params: {c.params_removed}")
                if c.decorators_changed:
                    parts.append("decorators changed")
                console.print(f"  {c.model}.{c.method}(): {', '.join(parts)}", markup=False)

        if self.controller_changes:
            console.print(f"\n[cyan]Controller changes ({len(self.controller_changes)}):[/cyan]")
            for c in self.controller_changes:
                parts = []
                if c.route_changed:
                    parts.append("route")
                if c.auth_changed:
                    parts.append("auth")
                if c.params_changed:
                    parts.append("params")
                console.print(f"  {c.controller}.{c.method}: {', '.join(parts)} changed", markup=False)

        if self.js_changes:
            console.print(f"\n[cyan]JS/OWL changes ({len(self.js_changes)}):[/cyan]")
            for c in self.js_changes:
                if c.type == "asset_bundle_move":
                    console.print(f"  [{c.type}] {c.module}: {c.from_bundle} -> {c.to_bundle}", markup=False)
                elif c.old and c.new:
                    console.print(f"  [{c.type}] {c.old} -> {c.new}", markup=False)

        if self.gotchas:
            console.print(f"\n[cyan]Migration gotchas ({len(self.gotchas)}):[/cyan]")
            for g in self.gotchas:
                console.print(f"  [{g.severity}] {g.area}: {g.description}", markup=False)

        total = (
            len(self.model_renames)
            + len(self.field_renames)
            + len(self.field_removals)
            + len(self.field_value_changes)
            + len(self.field_attribute_changes)
            + len(self.selection_changes)
            + len(self.view_changes)
            + len(self.view_arch_changes)
            + len(self.method_renames)
            + len(self.method_signature_changes)
            + len(self.controller_changes)
            + len(self.js_changes)
            + len(self.gotchas)
        )
        console.print(f"\n[dim]Total: {total} known changes[/dim]")

    def merge(self, other: "VersionChanges") -> None:
        """Merge another VersionChanges into this one."""
        self.field_renames.extend(other.field_renames)
        self.field_removals.extend(other.field_removals)
        self.field_value_changes.extend(other.field_value_changes)
        self.model_renames.extend(other.model_renames)
        self.view_changes.extend(other.view_changes)
        self.method_renames.extend(other.method_renames)
        self.js_changes.extend(other.js_changes)
        self.field_attribute_changes.extend(other.field_attribute_changes)
        self.selection_changes.extend(other.selection_changes)
        self.method_signature_changes.extend(other.method_signature_changes)
        self.controller_changes.extend(other.controller_changes)
        self.view_arch_changes.extend(other.view_arch_changes)
        self.module_merges.extend(other.module_merges)
        self.gotchas.extend(other.gotchas)


def _parse_yaml(data: dict) -> VersionChanges:
    """Parse a YAML knowledge file into VersionChanges."""
    version_info = data.get("version", {})
    changes = VersionChanges(
        from_version=str(version_info.get("from", "")),
        to_version=str(version_info.get("to", "")),
    )

    for item in data.get("field_renames", []):
        confidence = item.get("confidence")
        if confidence is not None:
            confidence = float(confidence)
        changes.field_renames.append(
            FieldRename(
                model=item["model"],
                old=item["old"],
                new=item["new"],
                note=item.get("note", ""),
                confidence=confidence,
            )
        )

    for item in data.get("field_removals", []):
        changes.field_removals.append(FieldRemoval(model=item["model"], field=item["field"], note=item.get("note", "")))

    for item in data.get("field_value_changes", []):
        changes.field_value_changes.append(
            FieldValueChange(
                model=item["model"],
                field=item["field"],
                old_value=str(item["old_value"]),
                new_value=str(item["new_value"]),
            )
        )

    for item in data.get("model_renames", []):
        changes.model_renames.append(ModelRename(old=item["old"], new=item["new"]))

    for item in data.get("view_changes", []):
        changes.view_changes.append(
            ViewChange(
                type=item["type"],
                old=item.get("old", ""),
                new=item.get("new", ""),
                element=item.get("element", ""),
                attribute=item.get("attribute", ""),
                note=item.get("note", ""),
                code=item.get("code", []),
            )
        )

    for item in data.get("method_renames", []):
        confidence = item.get("confidence")
        if confidence is not None:
            confidence = float(confidence)
        changes.method_renames.append(
            MethodRename(
                model=item["model"],
                old=item["old"],
                new=item["new"],
                confidence=confidence,
            )
        )

    for item in data.get("js_changes", []):
        changes.js_changes.append(
            JsChange(
                type=item["type"],
                module=item.get("module", ""),
                from_bundle=item.get("from_bundle", ""),
                to_bundle=item.get("to_bundle", ""),
                old=item.get("old", ""),
                new=item.get("new", ""),
            )
        )

    # New change types
    for item in data.get("field_attribute_changes", []):
        changes.field_attribute_changes.append(
            FieldAttributeChange(
                model=item["model"],
                field=item["field"],
                attribute=item["attribute"],
                old_value=str(item["old_value"]),
                new_value=str(item["new_value"]),
            )
        )

    for item in data.get("selection_changes", []):
        changes.selection_changes.append(
            SelectionChange(
                model=item["model"],
                field=item["field"],
                added_keys=item.get("added_keys", []),
                removed_keys=item.get("removed_keys", []),
            )
        )

    for item in data.get("method_signature_changes", []):
        changes.method_signature_changes.append(
            MethodSignatureChange(
                model=item["model"],
                method=item["method"],
                params_added=item.get("params_added", []),
                params_removed=item.get("params_removed", []),
                decorators_changed=item.get("decorators_changed", False),
            )
        )

    for item in data.get("controller_changes", []):
        changes.controller_changes.append(
            ControllerChange(
                controller=item["controller"],
                method=item["method"],
                route_changed=item.get("route_changed", False),
                auth_changed=item.get("auth_changed", False),
                params_changed=item.get("params_changed", False),
            )
        )

    for item in data.get("view_arch_changes", []):
        changes.view_arch_changes.append(
            ViewArchChange(
                xml_id=item["xml_id"],
                model=item.get("model", ""),
                change_type=item["change_type"],
                description=item.get("description", ""),
            )
        )

    for item in data.get("module_merges", []):
        changes.module_merges.append(
            ModuleMerge(
                old=item["old"],
                new=item["new"],
                note=item.get("note", ""),
            )
        )

    for item in data.get("gotchas", []):
        changes.gotchas.append(
            Gotcha(
                severity=item["severity"],
                area=item["area"],
                description=item["description"],
                migration=item["migration"],
                models=item.get("models", []),
                since=item.get("since", ""),
                code=item.get("code", []),
            )
        )

    return changes


class KnowledgeLoader:
    """Load and manage the version knowledge base."""

    def __init__(self) -> None:
        self._bundled_data_dir = Path(__file__).parent / "data"
        config = get_config()
        self._user_data_dir = config.kb_path

    def _get_data_dirs(self) -> list[Path]:
        """Get all data directories (bundled + user)."""
        dirs = [self._bundled_data_dir]
        if self._user_data_dir.is_dir():
            dirs.append(self._user_data_dir)
        return dirs

    def _find_files(self, from_version: str, to_version: str) -> list[Path]:
        """Find all knowledge files for a version transition."""
        pattern = f"{from_version}_to_{to_version}.yaml"
        files = []
        for data_dir in self._get_data_dirs():
            candidate = data_dir / pattern
            if candidate.is_file():
                files.append(candidate)
        return files

    def load(self, from_version: str, to_version: str) -> VersionChanges:
        """Load knowledge for a version transition."""
        # Parse version ranges (e.g., 17.0 to 19.0 -> load 17.0_to_18.0 + 18.0_to_19.0)
        from_major = int(from_version.split(".")[0])
        to_major = int(to_version.split(".")[0])

        combined = VersionChanges(from_version=from_version, to_version=to_version)

        for major in range(from_major, to_major):
            step_from = f"{major}.0"
            step_to = f"{major + 1}.0"
            files = self._find_files(step_from, step_to)
            if not files:
                combined.missing_steps.append((step_from, step_to))

            for file_path in files:
                try:
                    with open(file_path) as f:
                        data = yaml.safe_load(f)
                    if data:
                        step_changes = _parse_yaml(data)
                        combined.merge(step_changes)
                except Exception as e:
                    raise KnowledgeError(f"Failed to load {file_path}: {e}") from e

        # Only merge pre-18 common patterns (<tree> -> <list>, search group expand) when upgrading from < 18.0
        try:
            from_num = float(from_version)
        except ValueError:
            from_num = 0.0
        if from_num < 18.0:
            for data_dir in self._get_data_dirs():
                common = data_dir / "common_patterns.yaml"
                if common.is_file():
                    try:
                        with open(common) as f:
                            data = yaml.safe_load(f)
                        if data:
                            common_changes = _parse_yaml(data)
                            combined.merge(common_changes)
                    except Exception:
                        pass  # Common patterns are optional

        # Deduplicate view_changes while preserving order
        seen_vc: set[tuple[str, str, str, str, str]] = set()
        deduped_vc: list[ViewChange] = []
        for vc in combined.view_changes:
            sig = (vc.type, vc.old, vc.new, vc.element, vc.attribute)
            if sig not in seen_vc:
                seen_vc.add(sig)
                deduped_vc.append(vc)
        combined.view_changes = deduped_vc

        return combined

    def import_file(self, file_path: Path) -> tuple[str, str]:
        """Add a change list of the user. Returns the two versions it is about."""
        content = file_path.read_bytes()
        try:
            changes = _parse_yaml(yaml.safe_load(content))
        except yaml.YAMLError as e:
            raise KnowledgeError(f"{file_path} is not valid YAML: {e}") from e
        except KeyError as e:
            raise KnowledgeError(f"{file_path} is not a change list: one of its entries has no {e}") from e
        except (AttributeError, TypeError, ValueError) as e:  # an empty file, or a list where names belong
            raise KnowledgeError(f"{file_path} is not a change list. Compare it with one of sudoo's own: {e}") from e
        step = changes.from_version, changes.to_version
        if not all(map(_VERSION.fullmatch, step)) or float(step[1]) - float(step[0]) != 1:
            raise KnowledgeError(
                f"{file_path} does not name two Odoo versions that follow each other. It has to start with, for "
                'example, `version: {from: "18.0", to: "19.0"}`.'
            )
        self._user_data_dir.mkdir(parents=True, exist_ok=True)
        # `load` looks for this name, whatever the name of the given file is.
        (self._user_data_dir / f"{step[0]}_to_{step[1]}.yaml").write_bytes(content)
        return step

    def list_transitions(self) -> list[tuple[str, str]]:
        """List all available version transitions."""
        transitions = set()
        for data_dir in self._get_data_dirs():
            if not data_dir.is_dir():
                continue
            for file_path in data_dir.glob("*_to_*.yaml"):
                name = file_path.stem
                if name == "common_patterns":
                    continue
                parts = name.split("_to_")
                if len(parts) == 2:
                    transitions.add((parts[0], parts[1]))

        return sorted(transitions)
