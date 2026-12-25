"""What changed between two Odoo versions, from the change lists in `data/` and those a user imported.

Every step has one file, `<from>_to_<to>.yaml`. The guide, `odoo_diff`, `odoo_check_module` and
`sudoo migrate` all read their version facts from here. CONTRIBUTING.md explains the format.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, fields, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

import yaml

from sudoo.config import get_config
from sudoo.exceptions import KnowledgeError
from sudoo.knowledge.rules import GotchaRule

BUNDLED_DATA_DIR = Path(__file__).parent / "data"
_IMPORTED = ".imported.yaml"

_VERSION = re.compile(r"\d+\.0")


@dataclass
class FieldRename:
    model: str
    old: str
    new: str
    note: str = ""
    confidence: float | None = None
    enterprise: str = ""  # the module of Odoo Enterprise that still has a field with the old name


@dataclass
class FieldRemoval:
    model: str
    field: str
    note: str = ""
    enterprise: str = ""  # the module of Odoo Enterprise that still has the field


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
    note: str = ""
    since: str = ""


@dataclass
class ModelRemoval:
    model: str
    note: str = ""
    since: str = ""


@dataclass
class ViewChange:
    type: str
    old: str = ""
    new: str = ""
    element: str = ""
    attribute: str = ""
    note: str = ""
    severity: str = "warning"
    code: list[str] = field(default_factory=list)  # what stands in a file that still has the old form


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
class ModuleMerge:
    """A module that was merged into another module."""

    old: str  # module that was removed/merged
    new: str  # module it was merged into
    note: str = ""
    since: str = ""


@dataclass
class ModuleRemoval:
    """A module that no longer exists and has no module in its place."""

    module: str
    note: str = ""
    since: str = ""


@dataclass
class FieldReturn:
    """A field that an earlier step removed and this one has again."""

    model: str
    field: str


@dataclass
class ModuleReturn:
    """A module that an earlier step removed and this one has again."""

    module: str


@dataclass
class Gotcha:
    """One known change in plain words, with what to do about it."""

    severity: str  # "critical", "warning", "info"
    area: str  # module or functional area
    description: str
    migration: str  # what to do about it
    models: list[str] = field(default_factory=list)
    since: str = ""  # version where this applies
    code: list[str] = field(default_factory=list)  # what stands in a file that still has the old form
    maybe: list[str] = field(default_factory=list)  # what can be the old form, and right code as well
    xpath: str = ""  # finds the old form in the XML of a view


@dataclass
class VersionChanges:
    """All known changes between two Odoo versions."""

    from_version: str = ""
    to_version: str = ""
    field_renames: list[FieldRename] = field(default_factory=list)
    field_removals: list[FieldRemoval] = field(default_factory=list)
    field_value_changes: list[FieldValueChange] = field(default_factory=list)
    model_renames: list[ModelRename] = field(default_factory=list)
    model_removals: list[ModelRemoval] = field(default_factory=list)
    view_changes: list[ViewChange] = field(default_factory=list)
    method_renames: list[MethodRename] = field(default_factory=list)
    js_changes: list[JsChange] = field(default_factory=list)
    module_merges: list[ModuleMerge] = field(default_factory=list)
    module_removals: list[ModuleRemoval] = field(default_factory=list)
    field_returns: list[FieldReturn] = field(default_factory=list)
    module_returns: list[ModuleReturn] = field(default_factory=list)
    rules: list[GotchaRule] = field(default_factory=list)
    # Rules, models and modules again, each in plain words with what to do about it.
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
            f"sudoo has no change list for {steps}, so changes of that step are missing here. "
            "Compare the versions with odoo_diff, and read the release notes of Odoo."
        )

    def print_summary(self, console) -> None:
        """Print a summary of changes to the console."""
        console.print(f"\n[bold]Changes from {self.from_version} to {self.to_version}:[/bold]")
        sections = {
            "Model renames": [f"{r.old} -> {r.new}{_in_brackets(r.note)}" for r in self.model_renames],
            "Model removals": [f"{r.model}{_in_brackets(r.note)}" for r in self.model_removals],
            "Field renames": [f"{r.model}.{r.old} -> {r.new}{_in_brackets(r.note)}" for r in self.field_renames],
            "Field removals": [f"{r.model}.{r.field}{_in_brackets(r.note)}" for r in self.field_removals],
            "Field value changes": [
                f"{c.model}.{c.field}: '{c.old_value}' -> '{c.new_value}'" for c in self.field_value_changes
            ],
            "Method renames": [f"{r.model}.{r.old}() -> {r.new}()" for r in self.method_renames],
            "Modules merged into another one": [
                f"{m.old} -> {m.new}{_in_brackets(m.note)}" for m in self.module_merges
            ],
            "Modules that are gone": [f"{m.module}{_in_brackets(m.note)}" for m in self.module_removals],
            "Changed rules": [f"[{r.severity}] {r.title}. {r.do}" for r in self.rules],
        }
        for title, lines in sections.items():
            if lines:
                console.print(f"\n[cyan]{title} ({len(lines)}):[/cyan]")
                for line in lines:
                    console.print(f"  {line}", markup=False)

    def follow(self, later: VersionChanges) -> None:
        """Bring what is known so far up to a later step.

        What got a new name can get another one, or go away after all, and what was gone can be there again.
        """
        self.field_renames, gone_fields = _led_on(
            self.field_renames,
            lambda r: (r.model, r.new),
            {(r.model, r.old): r for r in later.field_renames},
            {(r.model, r.field): r for r in later.field_removals},
        )
        self.field_removals += [FieldRemoval(r.model, r.old, last.note, r.enterprise) for r, last in gone_fields]
        self.model_renames, gone_models = _led_on(
            self.model_renames,
            lambda r: r.new,
            {r.old: r for r in later.model_renames},
            {r.model: r for r in later.model_removals},
        )
        self.model_removals += [ModelRemoval(r.old, last.note, last.since) for r, last in gone_models]
        self.module_merges, gone_modules = _led_on(
            self.module_merges,
            lambda m: m.new,
            {m.old: m for m in later.module_merges},
            {m.module: m for m in later.module_removals},
        )
        self.module_removals += [ModuleRemoval(m.old, last.note, last.since) for m, last in gone_modules]

        fields_back = {(r.model, r.field) for r in later.field_returns}
        self.field_renames = [r for r in self.field_renames if (r.model, r.old) not in fields_back]
        self.field_removals = [r for r in self.field_removals if (r.model, r.field) not in fields_back]
        modules_back = {r.module for r in later.module_returns}
        self.module_merges = [m for m in self.module_merges if m.old not in modules_back]
        self.module_removals = [m for m in self.module_removals if m.module not in modules_back]

    def merge(self, other: VersionChanges) -> None:
        """Merge another VersionChanges into this one."""
        for name in _LISTS:
            getattr(self, name).extend(getattr(other, name))


_LISTS = tuple(f.name for f in fields(VersionChanges) if f.name not in ("from_version", "to_version"))

# Section of a file: (what an entry becomes, the keys that can name several at once)
_SECTIONS: dict[str, tuple[type, tuple[str, ...]]] = {
    "field_renames": (FieldRename, ("model",)),
    "field_removals": (FieldRemoval, ("model", "field")),
    "field_value_changes": (FieldValueChange, ("model",)),
    "model_renames": (ModelRename, ("old",)),
    "model_removals": (ModelRemoval, ("model",)),
    "view_changes": (ViewChange, ()),
    "method_renames": (MethodRename, ("model",)),
    "js_changes": (JsChange, ()),
    "module_merges": (ModuleMerge, ("old",)),
    "module_removals": (ModuleRemoval, ("module",)),
    "field_returns": (FieldReturn, ("model", "field")),
    "module_returns": (ModuleReturn, ("module",)),
    "gotchas": (Gotcha, ()),
}
_TEXT_VALUES = ("old_value", "new_value")  # YAML reads True as a boolean
_LOOK = "Look with odoo_search what is there now."


def _led_on(
    renames: list[Any], new_name: Callable[[Any], Any], renamed: dict[Any, Any], removed: dict[Any, Any]
) -> tuple[list[Any], list[tuple[Any, Any]]]:
    """The renames with the name that is right after a later step, and those of which that step removed the new name."""
    kept, gone = [], []
    for rename in renames:
        name = new_name(rename)
        if name in removed:
            gone.append((rename, removed[name]))
        elif later := renamed.get(name):
            kept.append(replace(rename, new=later.new, note=later.note or rename.note))
        else:
            kept.append(rename)
    return kept, gone


def _in_brackets(note: str) -> str:
    return f" ({note})" if note else ""


def _each(entries: Iterable[dict[str, Any]], keys: tuple[str, ...]) -> Iterator[dict[str, Any]]:
    """One row per name where an entry names several models, fields or modules at once."""
    for entry in entries:
        rows = [entry]
        for key in keys:
            rows = [{**row, key: name} for row in rows for name in _as_list(row.get(key))]
        yield from rows


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _build(cls: type, row: dict[str, Any], since: str) -> Any:
    values = {key: str(value) if key in _TEXT_VALUES else value for key, value in row.items()}
    if any(f.name == "since" for f in fields(cls)):
        values = {"since": since, **values}
    return cls(**values)


def _rule(entry: dict[str, Any], since: str) -> GotchaRule:
    lists: dict[str, Any] = {
        key: tuple(entry.get(key) or ()) for key in ("topics", "models", "keywords", "code", "maybe")
    }
    texts = {key: entry.get(key, "") for key in ("summary", "wrong", "right", "do", "before")}
    return GotchaRule(
        id=entry["id"],
        title=entry["title"],
        severity=entry["severity"],
        min_version=since,
        max_version=entry.get("until", "99.0"),
        xpath=entry.get("view", {}).get("xpath", ""),
        **lists,
        **texts,
    )


def _parse_yaml(data: dict) -> VersionChanges:
    """Parse a change list into VersionChanges."""
    version_info = data.get("version") or {}
    since = str(version_info.get("to", ""))
    changes = VersionChanges(from_version=str(version_info.get("from", "")), to_version=since)
    if unknown := set(data) - {"version", "changes", *_SECTIONS}:
        raise KnowledgeError(f"Unknown sections: {', '.join(sorted(unknown))}")
    for name, (cls, keys) in _SECTIONS.items():
        getattr(changes, name).extend(_build(cls, row, since) for row in _each(data.get(name) or [], keys))

    for entry in data.get("changes") or []:
        rule = _rule(entry, since)
        changes.rules.append(rule)
        if "view" in entry:
            shown = {key: value for key, value in entry["view"].items() if key != "xpath"}
            changes.view_changes.append(ViewChange(**shown, note=rule.do, severity=rule.severity, code=list(rule.code)))
    return changes


def _in_words(changes: VersionChanges) -> Iterator[Gotcha]:
    for r in changes.rules:
        yield Gotcha(
            severity="info" if r.severity == "tip" else r.severity,
            area=r.topics[0],
            description=f"{r.title}. {r.summary}",
            migration=r.do,
            models=list(r.models),
            since=r.min_version,
            code=list(r.code),
            maybe=list(r.maybe),
            xpath=r.xpath,
        )
    gone = [
        *(
            (m.old, f"became {m.new} in", m.since, f"Use `{m.new}`.{f' {m.note}.' if m.note else ''}")
            for m in changes.model_renames
        ),
        *((m.model, "is gone since", m.since, m.note or _LOOK) for m in changes.model_removals),
    ]
    for model, what, since, instead in gone:
        # In quotes, alone between two tags, or as the external id of the model.
        written = [f"'{model}'", f'"{model}"', f">{model}<", f"model_{model.replace('.', '_')}"]
        yield Gotcha("critical", "models", f"The model {model} {what} {since}.", instead, [model], since, written)
    for m in changed_modules(changes):
        in_a_manifest = [f"'{m.name}'", f'"{m.name}"']
        text = f"The module {m.name} {m.what}."
        yield Gotcha(m.severity, "modules", text, m.instead, [], m.since, in_a_manifest)


class ModuleChange(NamedTuple):
    """A module that is not there any more under its name."""

    name: str
    severity: str
    what: str  # what happened to it, and since when
    since: str
    instead: str  # what to do in `depends`


def changed_modules(changes: VersionChanges) -> Iterator[ModuleChange]:
    for m in changes.module_merges:
        note = f" {m.note}." if m.note else ""
        text = f"Depend on `{m.new}` in the manifest.{note}"
        yield ModuleChange(m.old, "critical", f"is part of {m.new} since {m.since}", m.since, text)
    # Odoo Enterprise or somebody else can still have a module that is gone here, but not one that Odoo renamed.
    for r in changes.module_removals:
        without = "Look for another module that does the same, and take this one out of `depends`."
        text = f"{r.note}." if r.note else without
        yield ModuleChange(r.module, "warning", f"is gone since {r.since}", r.since, text)


def _read_file(path: Path) -> VersionChanges:
    try:
        data = yaml.load(path.read_bytes(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        return _parse_yaml(data or {})
    except Exception as e:
        raise KnowledgeError(f"{path} is not a change list that sudoo can read: {e}") from e


@lru_cache(maxsize=32)
def _read_step(path: Path, _changed_at: int) -> VersionChanges:
    return _read_file(path)


def read_step(path: Path) -> VersionChanges:
    """The changes in one file, read once. Callers must not change the result."""
    return _read_step(path, path.stat().st_mtime_ns)


def bundled_steps() -> list[VersionChanges]:
    """The change lists that come with sudoo, oldest version first."""
    return [read_step(path) for path in sorted(BUNDLED_DATA_DIR.glob("*_to_*.yaml"))]


def bundled_rules() -> tuple[GotchaRule, ...]:
    return tuple(rule for step in bundled_steps() for rule in step.rules)


class KnowledgeLoader:
    """The change lists that come with sudoo, and those of the user."""

    def __init__(self) -> None:
        self._user_data_dir = get_config().kb_path

    def _user_file(self, from_version: str, to_version: str) -> Path:
        # sudoo up to 1.1.1 wrote guessed lists into the same folder, as <from>_to_<to>.yaml. Those are not read.
        return self._user_data_dir / f"{from_version}_to_{to_version}{_IMPORTED}"

    def load(self, from_version: str, to_version: str) -> VersionChanges:
        """The changes of every step between two versions (17.0 to 19.0 is 17.0 to 18.0 and 18.0 to 19.0)."""
        try:
            first, last = (int(float(version)) for version in (from_version, to_version))
        except ValueError as e:
            raise KnowledgeError(f"Write Odoo versions as 19.0, not as {from_version} and {to_version}.") from e
        if first >= last:
            raise KnowledgeError(f"{to_version} is not newer than {from_version}, so there is no upgrade to look up.")
        combined = VersionChanges(from_version=from_version, to_version=to_version)
        for major in range(first, last):
            old, new = f"{major}.0", f"{major + 1}.0"
            files = [BUNDLED_DATA_DIR / f"{old}_to_{new}.yaml", self._user_file(old, new)]
            found = [read_step(path) for path in files if path.is_file()]
            for changes in found:
                combined.follow(changes)
                combined.merge(changes)
            if not found:
                combined.missing_steps.append((old, new))
        combined.rules = [rule for rule in combined.rules if rule.applies_to(f"{last}.0")]
        combined.gotchas.extend(_in_words(combined))
        return combined

    def import_file(self, file_path: Path) -> tuple[str, str]:
        """Add a change list of the user. Returns the two versions it is about."""
        changes = _read_file(file_path)
        old, new = changes.from_version, changes.to_version
        if not all(map(_VERSION.fullmatch, (old, new))) or float(new) - float(old) != 1:
            raise KnowledgeError(
                f"{file_path} does not name two Odoo versions that follow each other. It has to start with, for "
                'example, `version: {from: "18.0", to: "19.0"}`.'
            )
        self._user_data_dir.mkdir(parents=True, exist_ok=True)
        self._user_file(old, new).write_bytes(file_path.read_bytes())
        return old, new

    def list_transitions(self) -> list[tuple[str, str]]:
        """List all available version transitions."""
        files = [*BUNDLED_DATA_DIR.glob("*_to_*.yaml"), *self._user_data_dir.glob(f"*_to_*{_IMPORTED}")]
        names = (path.name.removesuffix(_IMPORTED).removesuffix(".yaml") for path in files)
        return sorted({(old, new) for old, _, new in (name.partition("_to_") for name in names)})
