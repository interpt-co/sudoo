"""What a custom module can rely on once Odoo installs it.

The module check compares a module with the snapshot of one Odoo version. The snapshot holds what
Odoo ships, for every module at once. Two things are missing there, and this file adds them:

- what the module itself defines, and what its dependencies define when they stand in the same
  folder (`ModuleSource`);
- which Odoo modules are really there at install time, following `depends` (`ModuleScope`).

A dependency found in neither place stays in `ModuleScope.unseen`. It can add any field or view,
so nothing that is missing may be called an error then, only something that could not be checked.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from lxml import etree

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.playbooks import _ver_num
from sudoo.knowledge.renamed_fields import renamed_field_hint

# Fields Odoo gives to every model. `__last_update` exists up to 16.0.
AUTOMATIC_FIELDS = ("id", "display_name", "create_uid", "create_date", "write_uid", "write_date", "__last_update")

# Fields that Odoo adds in code, where an index of the source does not see them.
_ADDED_IN_CODE = {"ir.rule": ["global"]}
# Odoo up to 18.0 makes these fields on the user form for every group.
_RE_GENERATED_FIELD = re.compile(r"(in_group|sel_groups)_[\d_]+")

DATA_ROOT_TAGS = ("odoo", "openerp", "data")
_NOT_MODEL_CODE = ("tests/", "migrations/", "upgrades/", "static/")


@dataclass
class SourceFile:
    """One file of a module. `tree` is None when the file could not be parsed."""

    rel: str
    tree: ast.Module | etree._Element | None
    text: str = ""
    error: str = ""
    line: int = 1


@dataclass
class ModelClass:
    """One model class statement, with its fields mapped to the model they point to."""

    name: str
    node: ast.ClassDef
    inherit: list[str] = field(default_factory=list)
    inherits: dict[str, str] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)
    computes: set[str] = field(default_factory=set)
    kind: str = "Model"  # Model | TransientModel | AbstractModel

    @property
    def defines_model(self) -> bool:
        return self.name not in self.inherit


@dataclass
class KnownModel:
    """The fields of a model for one module, mapped to the model they point to ("" when not known)."""

    fields: dict[str, str]
    # The methods that compute a field.
    computes: set[str] = field(default_factory=lambda: {"_compute_display_name"})
    # False when a parent model could not be found: the list of fields may then be too short.
    complete: bool = True


@dataclass
class Missing:
    """How sure the check is that something is missing, and what to tell about it."""

    severity: str
    reason: str
    fix: str


class ModuleSource:
    """A module as it stands on disk. Every file is read and parsed once."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.name = path.name
        self.manifest: dict = {}
        self.manifest_error = ""
        manifest_file = path / "__manifest__.py"
        if not manifest_file.is_file():
            self.manifest_error = "Missing __manifest__.py file."
            return
        try:
            manifest = ast.literal_eval(manifest_file.read_text(encoding="utf-8"))
        except Exception as exc:
            self.manifest_error = f"Failed to parse __manifest__.py: {exc}"
            return
        if isinstance(manifest, dict):
            self.manifest = manifest
        else:
            self.manifest_error = "__manifest__.py must evaluate to a dict."

    def _manifest_list(self, *keys: str) -> list[str]:
        return [str(x) for key in keys for x in (self.manifest.get(key) or [])]

    @property
    def depends(self) -> list[str]:
        return self._manifest_list("depends")

    @property
    def data_files(self) -> list[str]:
        return self._manifest_list("init_xml", "update_xml", "data")

    @property
    def loaded_files(self) -> list[str]:
        """Data and demo files in the order Odoo loads them."""
        return list(dict.fromkeys([*self.data_files, *self._manifest_list("demo_xml", "demo")]))

    @cached_property
    def python_files(self) -> list[SourceFile]:
        files = []
        for py_file in sorted(self.path.glob("**/*.py")):
            if py_file.name == "__manifest__.py":
                continue
            rel = py_file.relative_to(self.path).as_posix()
            text = py_file.read_text(encoding="utf-8", errors="replace")
            try:
                files.append(SourceFile(rel, ast.parse(text, filename=rel), text))
            except SyntaxError as exc:
                files.append(SourceFile(rel, None, text, f"Python syntax error: {exc.msg}", exc.lineno or 1))
        return files

    @cached_property
    def xml_files(self) -> list[SourceFile]:
        """All XML files that can be data of the module, the loaded ones first and in load order."""
        found = {p.relative_to(self.path).as_posix(): p for p in sorted(self.path.glob("**/*.xml"))}
        order = [rel for rel in self.loaded_files if rel in found]
        order += [rel for rel in found if rel not in order]
        files = []
        for rel in order:
            if rel.startswith("static/") or (rel.startswith("tests/") and rel not in self.loaded_files):
                continue
            try:
                files.append(SourceFile(rel, etree.parse(str(found[rel])).getroot()))
            except etree.XMLSyntaxError as exc:
                files.append(SourceFile(rel, None, error=f"XML syntax error: {exc}", line=exc.lineno or 1))
        return files

    @cached_property
    def model_classes(self) -> list[ModelClass]:
        return [
            cls
            for src in self.python_files
            if src.tree is not None and not src.rel.startswith(_NOT_MODEL_CODE)
            for cls in read_model_classes(src.tree)
        ]

    @cached_property
    def _model_records(self) -> tuple[set[str], dict[str, dict[str, str]]]:
        """Models and fields created with XML records, as a Studio export does.

        A field record points to its model by external id (`model_sale_order`), so the fields are kept
        under the model name with underscores.
        """
        models: set[str] = set()
        fields: dict[str, dict[str, str]] = {}
        for src in self.xml_files:
            if src.tree is None:
                continue
            for rec in src.tree.iter("record"):
                values = {f.get("name"): (f.get("ref") or f.text or "").strip() for f in rec.findall("field")}
                if rec.get("model") == "ir.model" and values.get("model"):
                    models.add(values["model"])
                elif rec.get("model") == "ir.model.fields" and values.get("name"):
                    owner = values.get("model") or model_of_ref(values.get("model_id", ""))
                    fields.setdefault(owner.replace(".", "_"), {})[values["name"]] = values.get("relation", "")
        return models, fields

    @property
    def record_models(self) -> set[str]:
        return self._model_records[0]

    def record_fields(self, model: str) -> dict[str, str]:
        return self._model_records[1].get(model.replace(".", "_"), {})

    @cached_property
    def group_files(self) -> dict[str, str]:
        """External id of every user group the module defines, with the file that defines it."""
        files: dict[str, str] = {}
        for src in self.xml_files:
            for rec in src.tree.iter("record") if src.tree is not None else ():
                xml_id = qualify(rec.get("id") or "", self.name)
                # A record of another module is a change to a group that is there already.
                if rec.get("model") == "res.groups" and xml_id.startswith(f"{self.name}."):
                    files.setdefault(xml_id, src.rel)
        return files


def qualify(xml_id: str, module: str) -> str:
    """Complete a short external id with the module name, as Odoo does."""
    return xml_id if not xml_id or "." in xml_id else f"{module}.{xml_id}"


def model_of_ref(ref: str) -> str:
    """The model behind `sale.model_sale_order`, with underscores: dots cannot be told apart from them."""
    short = ref.split(".")[-1]
    return short[len("model_") :] if short.startswith("model_") else ref


def read_model_classes(tree: ast.Module) -> list[ModelClass]:
    """The Odoo model classes of a Python file."""
    classes = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        name = None
        inherit: list[str] = []
        inherits: dict[str, str] = {}
        fields: dict[str, str] = {}
        computes: set[str] = set()
        for target, value, _ in class_values(node):
            if target == "_name" and isinstance(value, ast.Constant) and isinstance(value.value, str):
                name = value.value
            elif target == "_inherit":
                items = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
                inherit = [e.value for e in items if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            elif target == "_inherits" and isinstance(value, ast.Dict):
                inherits = {
                    k.value: v.value
                    for k, v in zip(value.keys, value.values)
                    if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
                }
            elif not target.startswith("_") or ast.unparse(value).startswith("fields."):
                fields[target] = _comodel(value)
                computes.add(_text_argument(value, "compute"))
                if isinstance(value, ast.Call) and any(a.arg == "delegate" for a in value.keywords):
                    inherits[fields[target]] = target
        if name is None and not inherit:
            continue
        bases = " ".join(ast.unparse(base) for base in node.bases)
        # Built on a class of its own: that one tells what it is, so nothing is expected here.
        kinds = ("TransientModel", "AbstractModel", "Model")
        classes.append(
            ModelClass(
                name=name or (inherit[0] if len(inherit) == 1 else node.name),
                node=node,
                inherit=inherit,
                inherits=inherits,
                fields={**dict.fromkeys(inherits.values(), ""), **fields},
                computes=computes,
                kind=next((k for k in kinds if k in bases), "AbstractModel"),
            )
        )
    return classes


def class_values(node: ast.ClassDef) -> list[tuple[str, ast.expr, int]]:
    """The `name = value` and `name: Type = value` statements of a class body, with their line."""
    values = []
    for item in node.body:
        if isinstance(item, ast.Assign):
            values += [(t.id, item.value, item.lineno) for t in item.targets if isinstance(t, ast.Name)]
        elif isinstance(item, ast.AnnAssign) and item.value is not None and isinstance(item.target, ast.Name):
            values.append((item.target.id, item.value, item.lineno))
    return values


def _comodel(value: ast.expr) -> str:
    """The model a relational field points to, or "" for other fields and when it is not written out."""
    if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Attribute):
        return ""
    if value.func.attr not in ("Many2one", "One2many", "Many2many"):
        return ""
    if value.args and isinstance(value.args[0], ast.Constant):
        return str(value.args[0].value)
    return _text_argument(value, "comodel_name")


def _text_argument(value: ast.expr, name: str) -> str:
    """The text given for a named argument of a call, or ""."""
    arguments = value.keywords if isinstance(value, ast.Call) else []
    return next((str(a.value.value) for a in arguments if a.arg == name and isinstance(a.value, ast.Constant)), "")


class ModuleScope:
    """The models and fields a module finds when Odoo installs it with its dependencies."""

    def __init__(self, module: ModuleSource, db: V4SnapshotDB) -> None:
        self.db = db
        self.module = module
        self.sources: list[ModuleSource] = []
        self.unseen: list[str] = []
        self._models: dict[str, KnownModel | None] = {}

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

    def _comes_along(self, name: str) -> bool:
        """Whether Odoo installs a module by itself together with the module that is checked."""
        together_with = self.db.installs_with(name)
        return bool(together_with) and all(m in self.installed or self._comes_along(m) for m in together_with)

    # ------------------------------------------------------------------
    # Models and fields
    # ------------------------------------------------------------------

    def model(self, name: str) -> KnownModel | None:
        """The fields of a model with everything it inherits, or None when the model is not there."""
        if name not in self._models:
            self._models[name] = self._read_model(name)
        return self._models[name]

    def _defines(self, name: str) -> bool:
        return any(
            name in src.record_models or any(c.name == name and c.defines_model for c in src.model_classes)
            for src in self.sources
        )

    def _read_model(self, name: str) -> KnownModel | None:
        if not self.installed.intersection(self.db.model_modules(name)) and not self._defines(name):
            return None
        known = KnownModel(dict.fromkeys(AUTOMATIC_FIELDS, ""))
        known.fields.update({"create_uid": "res.users", "write_uid": "res.users"})
        known.fields.update(dict.fromkeys(_ADDED_IN_CODE.get(name, ()), ""))
        todo, seen = [name], set()
        while todo:
            current = todo.pop(0)
            if current in seen:
                continue
            seen.add(current)
            field_rows = [r for r in self.db.model_field_rows(current) if r["source_module"] in self.installed]
            rows = [(r["field_name"], r["comodel_name"]) for r in field_rows]
            known.computes.update(r["compute"] for r in field_rows)
            parents = self.db.model_parents(current)
            for src in self.sources:
                rows += src.record_fields(current).items()
                for cls in src.model_classes:
                    if cls.name == current:
                        rows += cls.fields.items()
                        known.computes |= cls.computes
                        parents += [*cls.inherit, *cls.inherits]
            if not rows and not parents and not self.db.model_modules(current) and not self._defines(current):
                known.complete = False
            for field_name, comodel in rows:
                known.fields[field_name] = known.fields.get(field_name) or comodel
            todo += parents
        return known

    # ------------------------------------------------------------------
    # What to say about something that is not there
    # ------------------------------------------------------------------

    def missing_model(self, name: str) -> Missing:
        return self.missing(name, self.db.model_modules(name))

    def missing_field(self, model: str, field_name: str) -> Missing:
        homes: list[str] = []
        todo, seen = [model], set()
        while todo:
            current = todo.pop(0)
            if current in seen:
                continue
            seen.add(current)
            if hint := renamed_field_hint(current, field_name, _ver_num(self.db.version)):
                return Missing("critical", f"it does not exist in Odoo {self.db.version}", hint)
            homes += [r["source_module"] for r in self.db.model_field_rows(current) if r["field_name"] == field_name]
            todo += self.db.model_parents(current)
        return self.missing(field_name, homes)

    def missing_group(self, xml_id: str) -> Missing | None:
        """What to say about a user group, or None when it is there."""
        homes = [xml_id.partition(".")[0]] if self.db.has_group(xml_id) else []
        if self.installed.intersection(homes) or any(xml_id in src.group_files for src in self.sources):
            return None
        return self.missing(xml_id, homes)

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

    def missing(self, name: str, homes: list[str]) -> Missing:
        """Judge something that is not there. `homes` are the Odoo modules that would bring it in."""
        version = self.db.version
        if self.db.outdated_note:
            return Missing("warning", f"it was not found in the local Odoo {version} data", self.db.outdated_note)
        if along := next((home for home in homes if self._comes_along(home)), ""):
            return Missing(
                "warning",
                f"it comes from the Odoo module `{along}`, which Odoo installs by itself but may load after this one",
                f"Add '{along}' to 'depends' in __manifest__.py, so that it is always there first.",
            )
        if homes:
            return Missing(
                "warning" if self.unseen else "critical",
                f"it comes from the Odoo module `{homes[0]}`, which is not in `depends`{self._unseen_note()}",
                f"Add '{homes[0]}' to 'depends' in __manifest__.py, or stop using it.",
            )
        if name.startswith("x_"):
            return Missing(
                "warning",
                "it looks like a custom field or model made in the database (Studio), which this check cannot see",
                "Make sure it exists in every database that gets this module.",
            )
        if self.unseen:
            return Missing("warning", f"it was not found in Odoo {version}{self._unseen_note()}", "")
        enterprise = " If Odoo Enterprise adds it, put that module in 'depends'." if self.db.is_community else ""
        return Missing("critical", f"it does not exist in {self.db.label}", enterprise.strip())

    def _unseen_note(self) -> str:
        if not self.unseen:
            return ""
        names = ", ".join(f"`{m}`" for m in self.unseen)
        return f". This check cannot see {names}, so it may still be there"
