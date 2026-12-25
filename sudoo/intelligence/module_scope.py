"""What a custom module can rely on once Odoo installs it.

The module check compares a module with the snapshot of one Odoo version. The snapshot holds what
Odoo ships, for every module at once. Two things are missing there, and this file adds them:

- what the module itself defines, and what its dependencies define when they stand in the same
  folder (`ModuleSource`);
- which Odoo modules are really there at install time, following `depends` (`ModuleScope`).

A dependency found in neither place stays in `ModuleScope.unseen`, and a file that cannot be read in
`ModuleSource.unreadable`. They can add any field or view, so nothing that is missing may be called an
error then, only something that could not be checked.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from sudoo.intelligence.module_source import ModelClass, ModuleSource, model_of_ref
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.playbooks import _ver_num
from sudoo.knowledge.renamed_fields import renamed_field_hint

# Fields Odoo gives to every model. `__last_update` exists up to 16.0.
AUTOMATIC_FIELDS = ("id", "display_name", "create_uid", "create_date", "write_uid", "write_date", "__last_update")

# Fields that Odoo adds in code, where an index of the source does not see them.
_ADDED_IN_CODE = {"ir.rule": ["global"]}
# Odoo up to 18.0 makes these fields on the user form for every group.
_RE_GENERATED_FIELD = re.compile(r"(in_group|sel_groups)_[\d_]+")


@dataclass
class KnownModel:
    """The fields of a model for one module, mapped to the model they point to ("" when not known)."""

    fields: dict[str, str]
    # The methods that compute a field.
    computes: set[str] = field(default_factory=lambda: {"_compute_display_name"})
    # False when a parent model could not be found or read: the list of fields may then be too short.
    complete: bool = True

    def add(self, inherited: dict[str, str]) -> None:
        """Add the fields of a model this one builds on. What the model says itself comes first."""
        for name, comodel in inherited.items():
            self.fields[name] = self.fields.get(name) or comodel


@dataclass
class Missing:
    """How sure the check is that something is missing, and what to tell about it."""

    severity: str
    reason: str
    fix: str


class ModuleScope:
    """The models and fields a module finds when Odoo installs it with its dependencies."""

    def __init__(self, module: ModuleSource, db: V4SnapshotDB) -> None:
        self.db = db
        self.module = module
        self.sources: list[ModuleSource] = []
        self.unseen: list[str] = []
        self._models: dict[str, KnownModel | None] = {}
        self._need_this: set[str] = set()  # custom modules in the same folder that depend on this one

        self._odoo_modules = db.module_depends()
        self._seen_modules = {module.name}
        # Without a readable manifest nothing is known about the dependencies, so all of Odoo counts as there.
        self._installed = set(self._odoo_modules if module.manifest_error else ())
        self._install("base", module.path.parent)
        self._add_source(module)
        self.installed = frozenset(self._installed)

    def _add_source(self, source: ModuleSource) -> None:
        """Add a module after its dependencies, which is the order Odoo loads them in."""
        for name in source.depends:
            self._install(name, source.path.parent)
        self.sources.append(source)

    def _install(self, name: str, folder: Path) -> None:
        if name in self._seen_modules:
            return
        self._seen_modules.add(name)
        if name in self._odoo_modules:
            self._installed.add(name)
            for dependency in self._odoo_modules[name]:
                self._install(dependency, folder)
            return
        beside = ModuleSource(folder / name) if re.fullmatch(r"\w+", name) else None
        if beside is not None and beside.manifest:
            self._add_source(beside)
        else:
            self.unseen.append(name)

    def installed_with(self, name: str) -> frozenset[str]:
        """The Odoo modules that are there when one more is installed."""
        return self.installed | (self.db.expand_installed_modules([name]) or frozenset())

    @cached_property
    def _comes_along(self) -> dict[str, set[str]]:
        """The modules that Odoo installs by itself with the module that is checked, and what those need.

        Each has the countries of the companies for which Odoo does that. No country means for every company.
        """
        rules = self.db.self_installing()
        if _ver_num(self.db.version) < 18.0:  # Odoo did not look at the countries yet
            rules = [(name, needs, []) for name, needs, _ in rules]

        def grow(there: frozenset[str], country: str = "") -> frozenset[str]:
            wanted = [(name, needs) for name, needs, only_in in rules if not only_in or country in only_in]
            while new := [name for name, needs in wanted if name not in there and there.issuperset(needs)]:
                there |= self.db.expand_installed_modules(new) or frozenset(new)
            return there

        everywhere = grow(self.installed)
        found: dict[str, set[str]] = {name: set() for name in everywhere - self.installed}
        for country in sorted({country for _, _, only_in in rules for country in only_in}):
            for name in grow(everywhere, country) - everywhere:
                found.setdefault(name, set()).add(country.upper())
        return found

    def nearest(self, homes: Iterable[str]) -> list[str]:
        """Modules that would solve something, the best advice first.

        A module that depends on the right one solves it too, but brings more along. So the modules that
        Odoo always installs by itself go first, and then the ones that need the fewest other modules.
        """
        return sorted(
            dict.fromkeys(homes),
            key=lambda m: (self._comes_along.get(m) != set(), len(self.installed_with(m) - self.installed)),
        )

    @cached_property
    def beside(self) -> list[ModuleSource]:
        """The custom modules in the same folder that `depends` does not bring in, the best advice first as well."""
        folders = sorted(path.parent for path in self.module.path.parent.glob("*/__manifest__.py"))
        names = self._seen_modules | self._odoo_modules.keys()
        sources = {folder.name: ModuleSource(folder) for folder in folders if folder.name not in names}
        needs = {name: self._needs(name, sources) for name in sources}
        self._need_this = {name for name in sources if self.module.name in needs[name]}
        return sorted(sources.values(), key=lambda source: (source.name in self._need_this, len(needs[source.name])))

    def _needs(self, name: str, sources: dict[str, ModuleSource]) -> set[str]:
        """Every module that a custom module in the same folder needs, directly or through another one."""
        needed: set[str] = set()
        todo = [name]
        while todo:
            current = todo.pop()
            depends = sources[current].depends if current in sources else self._odoo_modules.get(current, [])
            todo += [module for module in depends if module not in needed]
            needed.update(depends)
        return needed

    # ------------------------------------------------------------------
    # Models and fields
    # ------------------------------------------------------------------

    def model(self, name: str) -> KnownModel | None:
        """The fields of a model with everything it inherits, or None when the model is not there."""
        if name not in self._models:
            self._models[name] = self._read_model(name)
        return self._models[name]

    def model_of_ref(self, ref: str) -> str:
        """The model behind an external id such as `sale.model_sale_order`, or ""."""
        name = model_of_ref(ref)
        own = (cls.name for src in self.sources for cls in src.model_classes if cls.named)
        return self.db.model_with_underscores(name) or next((m for m in own if m.replace(".", "_") == name), "")

    def _defines(self, name: str) -> bool:
        return any(src.defines_model(name) for src in self.sources)

    def _family(self, name: str) -> list[str]:
        """A model and every model it takes fields from, the nearest ones first and `base`, as for all models, last."""
        family, todo = [], [name]
        while todo:
            current = todo.pop(0)
            if current in family:
                continue
            family.append(current)
            parents = self.db.model_parents(current)
            todo += [parent for parent, module in parents if not module or module in self.installed]
            for cls in self._classes_of(current):
                todo += [*cls.inherit, *cls.inherits]
        return [*(current for current in family if current != "base"), "base"]

    def _classes_of(self, model: str) -> list[ModelClass]:
        """The classes of the custom modules that define or change a model, in the order Odoo loads them."""
        return [cls for src in self.sources for cls in src.model_classes if cls.named and cls.name == model]

    def _read_model(self, name: str) -> KnownModel | None:
        if not self.installed.intersection(self.db.model_modules(name)) and not self._defines(name):
            return None
        known = KnownModel({})
        for current in self._family(name):
            field_rows = [r for r in self.db.model_field_rows(current) if r["source_module"] in self.installed]
            rows = [(r["field_name"], r["comodel_name"]) for r in field_rows]
            known.computes.update(r["compute"] for r in field_rows)
            for src in self.sources:
                rows += src.record_fields(current).items()
            for cls in self._classes_of(current):
                rows += cls.fields.items()
                known.computes |= cls.computes
                known.complete &= cls.complete
            if current != "base" and not self.db.model_modules(current) and not self._defines(current):
                known.complete = False
            # The last definition decides, and one that names no model leaves the earlier one as it is.
            defined: dict[str, str] = {}
            for field_name, comodel in rows:
                defined[field_name] = comodel or defined.get(field_name, "")
            known.add(defined)
        known.add({**dict.fromkeys(AUTOMATIC_FIELDS, ""), "create_uid": "res.users", "write_uid": "res.users"})
        known.add(dict.fromkeys(_ADDED_IN_CODE.get(name, ()), ""))
        return known

    # ------------------------------------------------------------------
    # What to say about something that is not there
    # ------------------------------------------------------------------

    def missing_model(self, name: str) -> Missing:
        return self.missing(
            name, self.db.model_modules(name), lambda source: source.mentions(name) and source.defines_model(name)
        )

    def missing_field(self, model: str, field_name: str) -> Missing:
        if gone := self.renamed(model, field_name):
            return gone
        family = self._family(model)
        homes = [home for current in family for home in self._field_homes(current, field_name)]
        return self.missing(
            field_name,
            [home for home in homes if home not in self.installed],
            lambda source: (
                source.mentions(field_name) and any(source.defines_field(current, field_name) for current in family)
            ),
        )

    def renamed(self, model: str, field_name: str) -> Missing | None:
        """What to say about a field that Odoo renamed or removed, or None. A module can add such a field again."""
        known = self.model(model)
        if known and field_name in known.fields:
            return None
        family = self._family(model)
        hints = (renamed_field_hint(name, field_name, _ver_num(self.db.version)) for name in family)
        found = next(filter(None, hints), None)
        if found is None or any(self._field_homes(name, field_name) for name in family):
            return None
        hint, enterprise = found
        doubt = self._doubt if enterprise else ""
        severity = "warning" if doubt else "critical"
        return Missing(severity, f"it does not exist in Odoo {self.db.version}{doubt}", hint)

    def _field_homes(self, model: str, field_name: str, seen: tuple[str, ...] = ()) -> list[str]:
        """The Odoo modules that give a model this field, on the model itself or through a model it builds on.

        A field can come from a mixin. When the model gets the mixin from a module that is not there yet, that
        module is the right one, and not the module that has the mixin.
        """
        rows = self.db.model_field_rows(model)
        homes = [r["source_module"] for r in rows if r["field_name"] == field_name]
        for parent, module in self.db.model_parents(model):
            if parent in seen:
                continue
            inner = self._field_homes(parent, field_name, (*seen, model))
            if inner and module not in self.installed:
                brought = self.installed_with(module)
                inner = [module if home in brought else home for home in inner]
            homes += inner
        return homes

    def missing_group(self, xml_id: str) -> Missing | None:
        """What to say about a user group, or None when it is there."""
        homes = [xml_id.partition(".")[0]] if self.db.has_group(xml_id) else []
        if self.installed.intersection(homes) or any(xml_id in src.group_files for src in self.sources):
            return None
        return self.missing(xml_id, homes, lambda source: xml_id in source.group_files)

    def first_missing_field(self, model: str, path: list[str]) -> tuple[str, str] | None:
        """Follow field names from a model, as in `order_id.partner_id.name`.

        Returns the model and the name of the first field that is not there, or None when all of them
        are, or when the path leads somewhere the check cannot see.
        """
        for name in path:
            known = self.model(model)
            if known is None or not known.complete:
                return None
            if name not in known.fields and not _RE_GENERATED_FIELD.fullmatch(name):
                return model, name
            model = known.fields.get(name, "")
        return None

    def comodel(self, model: str, field_name: str) -> str:
        """The model a relational field points to, or "" when that is not known."""
        known = self.model(model)
        return known.fields.get(field_name, "") if known else ""

    def missing(self, name: str, homes: Iterable[str], brings: Callable[[ModuleSource], bool] | None = None) -> Missing:
        """Judge something that is not there.

        `homes` are the Odoo modules that would bring it in, and `brings` tells whether a custom module would.
        """
        version, doubt = self.db.version, self._doubt
        severity = "warning" if doubt else "critical"
        beside = next((source.name for source in self.beside if brings and brings(source)), "") if not homes else ""
        if beside in self._need_this:
            return Missing(
                severity,
                f"it comes from the module `{beside}` in the same folder, which needs this one, so it loads later{doubt}",
                f"Define it here, or move the part that uses it to '{beside}'.",
            )
        if beside:
            return Missing(
                severity,
                f"it comes from the module `{beside}` in the same folder, which is not in `depends`{doubt}",
                f"Add '{beside}' to 'depends' in __manifest__.py.",
            )
        if self.db.outdated_note:
            return Missing("warning", f"it was not found in the local Odoo {version} data", self.db.outdated_note)
        if homes:
            home = self.nearest(homes)[0]
            if (countries := self._comes_along.get(home)) is not None:
                only = f"only for a company in {_first_of(sorted(countries), 8)}"
                return Missing(
                    "warning",
                    f"it comes from the Odoo module `{home}`, which Odoo installs by itself "
                    + (only if countries else "but may load after this one"),
                    f"Add '{home}' to 'depends' in __manifest__.py, so that it is always there first.",
                )
            return Missing(
                severity,
                f"it comes from the Odoo module `{home}`, which is not in `depends`{doubt}",
                f"Add '{home}' to 'depends' in __manifest__.py, or stop using it.",
            )
        if name.startswith(("x_", "studio_customization.")):
            return Missing(
                "warning",
                "it looks like something made in the database (with Studio), which this check cannot see",
                "Make sure it exists in every database that gets this module.",
            )
        if doubt:
            return Missing("warning", f"it was not found in Odoo {version}{doubt}", "")
        enterprise = "If Odoo Enterprise adds it, put that module in 'depends'." if self.db.is_community else ""
        return Missing("critical", f"it does not exist in {self.db.label}", enterprise)

    @cached_property
    def _doubt(self) -> str:
        """Why something that was not found can still be there, or "" when there is no reason to think so."""
        unnamed = [cls.node.name for src in self.sources for cls in src.model_classes if not cls.named]
        reasons = []
        if self.unseen:
            reasons.append(f"cannot see {', '.join(f'`{name}`' for name in self.unseen)}")
        if hidden := [f"{_first_of(src.unreadable, 1)} of `{src.name}`" for src in self.sources if src.unreadable]:
            reasons.append(f"cannot read {_first_of(hidden, 2)}")
        if not reasons and unnamed:
            reasons.append(f"cannot tell which model the class `{unnamed[0]}` changes")
        return f". This check {' and '.join(reasons)}, so it may still be there" if reasons else ""


def _first_of(names: list[str], limit: int) -> str:
    """The first names of a list, with how many more there are."""
    more = f" (and {len(names) - limit} more)" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more
