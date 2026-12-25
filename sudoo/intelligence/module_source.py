"""A custom module as it stands on disk: its manifest, its files, and the models its code defines.

Nothing here knows about Odoo itself. What a module can rely on once it is installed is in `module_scope`.
"""

from __future__ import annotations

import ast
import csv
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from lxml import etree

DATA_ROOT_TAGS = ("odoo", "openerp", "data")
CODE_FOLDERS = ("models", "controllers", "wizard", "wizards", "report", "reports")
_NOT_MODEL_CODE = ("tests/", "migrations/", "upgrades/", "static/")
_COMPILED = (".so", ".pyd", ".pyc", ".pye")
# Stands for the model of a relational field when the code names one that only running it would tell.
UNREADABLE = "?"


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
    # False when only running the code would tell which model this is: `name` is the name of the class then.
    named: bool = True
    # False when only running the code would tell everything the model builds on.
    complete: bool = True

    @property
    def defines_model(self) -> bool:
        return self.named and self.name not in self.inherit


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

    def file(self, rel: str) -> Path | None:
        """A file that the manifest names, or None when the module does not have it."""
        path = self.path / rel
        return path if stays_inside(rel) and path.is_file() else None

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
            except ValueError as exc:  # before Python 3.12 a file with null bytes
                files.append(SourceFile(rel, None, text, f"Python syntax error: {exc}"))
        return files

    @cached_property
    def xml_files(self) -> list[SourceFile]:
        """All XML files that can be data of the module, the loaded ones first and in load order."""
        found = {p.relative_to(self.path).as_posix(): p for p in sorted(self.path.glob("**/*.xml"))}
        order = [rel for rel in self.loaded_files if rel in found]
        order += [rel for rel in found if rel not in order]
        files = []
        for rel in order:
            if rel.startswith(("static/", "tests/")) and rel not in self.loaded_files:
                continue
            try:
                files.append(SourceFile(rel, etree.parse(str(found[rel])).getroot()))
            except etree.XMLSyntaxError as exc:
                files.append(SourceFile(rel, None, error=f"XML syntax error: {exc}", line=exc.lineno or 1))
        return files

    def _own_imports(self) -> Iterator[tuple[str, list[str], ast.ImportFrom]]:
        """Every import of another file of the module: the file it is in, the path it starts from, and the statement."""
        for src in self.python_files:
            folder = src.rel.split("/")[:-1]
            for node in statements(src.tree) if src.tree is not None else ():
                if not isinstance(node, ast.ImportFrom):
                    continue
                target = node.module.split(".") if node.module else []
                if 0 < node.level <= len(folder) + 1:
                    yield src.rel, [*folder[: len(folder) - node.level + 1], *target], node
                elif not node.level and target[:3] == ["odoo", "addons", self.name]:
                    yield src.rel, target[3:], node

    @cached_property
    def imported(self) -> set[str]:
        """Every file and folder of the module that some file of it imports, without `.py`.

        A file does not import the folder it stands in: `from . import sale` in models/__init__.py runs only when
        something else imports `models`.
        """
        imported: set[str] = set()
        for rel, start, node in self._own_imports():
            own = rel.split("/")[:-1]
            for path in (start, *([*start, alias.name] for alias in node.names)):
                ends = range(1, len(path) + 1)
                imported.update("/".join(path[:end]) for end in ends if path[:end] != own[:end])
        return imported

    def loads(self, rel: str) -> bool:
        """Whether Odoo loads a Python file of the module. It counts in the usual folders even when no file imports it."""
        return rel.removesuffix(".py") in self.imported or rel.rpartition("/")[0] in CODE_FOLDERS

    def uses(self, rel: str) -> bool:
        """Whether a file is code, data or a test of the module. Others may say anything, and do no harm."""
        if rel.endswith(".py"):
            return "tests/" in rel or self.loads(rel)
        return rel in self.loaded_files or ("static/" in rel and "static/tests/" not in rel)

    @cached_property
    def unreadable(self) -> list[str]:
        """The files that Odoo loads but this check cannot read: broken, encrypted, compiled or not there.

        They can define any model, field, view or group, so nothing that is missing is certain then.
        """
        code = [src for src in self.python_files if not src.rel.startswith(_NOT_MODEL_CODE)]
        files = [src.rel for src in code if src.tree is None or _is_encrypted(src.tree)]
        for rel, start, node in self._own_imports():
            if not rel.startswith(_NOT_MODEL_CODE):
                needed = [file for file in self._needed_files(start, node) if not self._has_source(file)]
                files += [self._compiled(file) or f"{file}.py" for file in needed]
        for path in self.path.glob("**/__init__.*"):
            if path.suffix in _COMPILED and not path.with_name("__init__.py").is_file():
                files.append(path.relative_to(self.path).as_posix())
        files += [src.rel for src in self.xml_files if src.tree is None and src.rel in self.loaded_files]
        files += [rel for rel in self.loaded_files if self.file(rel) is None]
        # The files that say the most about what is not known come first.
        found = {rel for rel in files if "__pycache__/" not in rel}
        return sorted(found, key=lambda rel: (not rel.startswith("models/"), "__init__" in rel, rel))

    def _needed_files(self, start: list[str], node: ast.ImportFrom) -> list[str]:
        """The files that an import needs, without `.py`.

        `from .sale import Order` needs `sale`, and `Order` only when `sale` is a folder that does not define it.
        """
        files = ["/".join(start)] if node.module else []
        init = next((src for src in self.python_files if src.rel == "/".join([*start, "__init__.py"])), None)
        if init is not None and init.tree is not None:
            known = _names_in(init.tree)
            names = [alias.name for alias in node.names if alias.name != "*"]  # that one takes what is there
            # When the folder itself takes in everything of a file, it can define any name.
            files += ["/".join([*start, name]) for name in names if not known & {name, "*"}]
        return [file for file in files if file and not f"{file}/".startswith(_NOT_MODEL_CODE)]

    def _has_source(self, file: str) -> bool:
        return (self.path / file).is_dir() or (self.path / f"{file}.py").is_file()

    def _compiled(self, file: str) -> str:
        """The compiled file that stands in the place of a Python file, or ""."""
        folder, _, name = file.rpartition("/")
        found = sorted((self.path / folder).glob(f"{name}.*"))
        return next((path.relative_to(self.path).as_posix() for path in found if path.suffix in _COMPILED), "")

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
    def _written(self) -> str:
        paths = (path for pattern in ("**/*.py", "**/*.xml") for path in self.path.glob(pattern))
        return "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in paths)

    def mentions(self, name: str) -> bool:
        """Whether a name is written anywhere in the module. Much faster than to read what the code defines."""
        return name in self._written

    def defines_model(self, name: str) -> bool:
        return name in self.record_models or any(c.defines_model and c.name == name for c in self.model_classes)

    def defines_field(self, model: str, name: str) -> bool:
        changes = [cls for cls in self.model_classes if cls.named and cls.name == model]
        return name in self.record_fields(model) or any(name in cls.fields for cls in changes)

    @cached_property
    def group_files(self) -> dict[str, str]:
        """External id of every user group the module defines, with the file that defines it."""
        written = [
            (rec.get("id") or "", src.rel)
            for src in self.xml_files
            for rec in (src.tree.iter("record") if src.tree is not None else ())
            if rec.get("model") == "res.groups"
        ]
        for path in sorted(self.path.glob("**/*.csv")):
            if csv_model(path) == "res.groups":
                rel = path.relative_to(self.path).as_posix()
                written += [(row.get("id") or "", rel) for row in read_csv(path)]
        files: dict[str, str] = {}
        for xml_id, rel in written:
            # A record of another module is a change to a group that is there already.
            if (complete := qualify(xml_id.strip(), self.name)).startswith(f"{self.name}."):
                files.setdefault(complete, rel)
        return files


def stays_inside(rel: str) -> bool:
    """Whether a path from a manifest stays in the folder of the module. The check looks at nothing outside it."""
    path = Path(rel)
    return not path.anchor and ".." not in path.parts


def _is_encrypted(tree: ast.Module) -> bool:
    """Whether a file only hands hidden code to a program that runs it, such as PyArmor."""
    calls = [node.value for node in tree.body if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)]
    return any(isinstance(call.func, ast.Name) and call.func.id in ("__pyarmor__", "exec") for call in calls)


def _names_in(tree: ast.Module) -> set[str]:
    """What an `__init__.py` defines itself. The files it takes in with `from . import sale` do not count."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.Import) or (isinstance(node, ast.ImportFrom) and node.module):
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def csv_model(path: Path) -> str:
    """Odoo takes the model of a CSV file from its name: `res.partner-extra.csv` holds partners."""
    return path.stem.split("-")[0] if path.suffix == ".csv" else ""


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", errors="replace", newline="") as fh:
        return list(csv.DictReader(fh))


def qualify(xml_id: str, module: str) -> str:
    """Complete a short external id with the module name, as Odoo does."""
    return xml_id if not xml_id or "." in xml_id else f"{module}.{xml_id}"


def model_of_ref(ref: str) -> str:
    """The model behind `sale.model_sale_order`, with underscores: dots cannot be told apart from them."""
    short = ref.split(".")[-1]
    return short[len("model_") :] if short.startswith("model_") else ref


def statements(tree: ast.AST) -> Iterator[ast.stmt]:
    """Every statement in a tree, also inside classes, functions and conditions.

    Much faster than `ast.walk`, which visits every part of every expression too.
    """
    nodes = [tree]
    for node in nodes:  # grows while it is read
        if isinstance(node, ast.stmt) and node is not tree:
            yield node
        for name in ("body", "handlers", "cases", "orelse", "finalbody"):
            nodes += getattr(node, name, ())


def read_model_classes(tree: ast.Module) -> list[ModelClass]:
    """The Odoo model classes of a Python file."""
    constants: dict[str, Any] = {}
    classes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, _read_value(node.value, constants)
            constants.pop(name, None)
            if value is not None:
                constants[name] = value
        # A class can also stand inside a loop, a condition or a function that makes models.
        inside = (part for part in (node, *statements(node)) if isinstance(part, ast.ClassDef))
        classes += [cls for part in inside if (cls := _read_model_class(part, constants))]
    return classes


def _read_model_class(node: ast.ClassDef, constants: dict[str, Any]) -> ModelClass | None:
    """One class statement, or None when it has nothing to do with an Odoo model."""
    fields: dict[str, str] = {}
    delegated: dict[str, str] = {}
    computes: set[str] = set()
    written: dict[str, ast.expr] = {}
    for target, value, _ in class_values(node):
        if target in ("_name", "_inherit", "_inherits"):
            written[target] = value
        elif not target.startswith("_") or ast.unparse(value).startswith("fields."):
            fields[target] = _comodel(value, constants)
            computes.add(_text_argument(value, "compute"))
            if _text_argument(value, "delegate") == "True":
                delegated[fields[target]] = target
    if "_name" not in written and "_inherit" not in written:
        return None

    values = {key: _read_value(value, constants) for key, value in written.items()}
    expected = {"_name": str, "_inherit": (str, list, tuple), "_inherits": dict}
    unread = {key for key in written if not isinstance(values[key], expected[key])}
    unread -= {key for key, value in written.items() if ast.unparse(value) == "None"}
    values = {key: value for key, value in values.items() if key not in unread}
    name, parents = values.get("_name"), values.get("_inherit") or []
    if "_inherit" in unread:  # the names that are written out still tell something
        parents = [part.value for part in ast.walk(written["_inherit"]) if isinstance(part, ast.Constant)]
    inherit = [p for p in ([parents] if isinstance(parents, str) else parents) if isinstance(p, str)]
    inherits = {**(values.get("_inherits") or {}), **delegated}
    links = {link: parent for parent, link in inherits.items()}
    named = "_name" not in unread and (bool(name) or "_inherit" not in unread)
    bases = " ".join(ast.unparse(base) for base in node.bases)
    # Built on a class of its own: that one tells what it is, so nothing is expected here.
    kinds = ("TransientModel", "AbstractModel", "Model")
    return ModelClass(
        name=name or (inherit[0] if named and len(inherit) == 1 else node.name),
        node=node,
        inherit=inherit,
        inherits=inherits,
        fields={**links, **{key: model or links.get(key, "") for key, model in fields.items()}},
        computes=computes,
        kind=next((k for k in kinds if k in bases), "AbstractModel"),
        named=named,
        complete=not unread and UNREADABLE not in inherits,
    )


def _read_value(node: ast.expr, constants: dict[str, Any]) -> Any:
    """The value of an expression such as `["mail.thread"] + MIXINS`, or None when only running it would tell.

    `constants` are the values that the file gave to names before this line.
    """
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.Dict):
        keys = [_read_value(key, constants) if key else None for key in node.keys]
        values = [_read_value(value, constants) for value in node.values]
        return dict(zip(keys, values)) if all(isinstance(k, str) for k in keys) and None not in values else None
    if isinstance(node, (ast.List, ast.Tuple)):
        items: list[Any] = []
        for element in node.elts:
            spread = isinstance(element, ast.Starred)
            value = _read_value(element.value if isinstance(element, ast.Starred) else element, constants)
            if value is None or spread != isinstance(value, (list, tuple)):
                return None
            items += value if spread else [value]
        return tuple(items) if isinstance(node, ast.Tuple) else items
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _read_value(node.left, constants), _read_value(node.right, constants)
        if type(left) is type(right) and isinstance(left, (str, list, tuple)):
            return left + right
    return None


def class_values(node: ast.ClassDef) -> list[tuple[str, ast.expr, int]]:
    """The `name = value` and `name: Type = value` statements of a class body, with their line."""
    values = []
    for item in node.body:
        if isinstance(item, ast.Assign):
            values += [(t.id, item.value, item.lineno) for t in item.targets if isinstance(t, ast.Name)]
        elif isinstance(item, ast.AnnAssign) and item.value is not None and isinstance(item.target, ast.Name):
            values.append((item.target.id, item.value, item.lineno))
    return values


def _comodel(value: ast.expr, constants: dict[str, Any]) -> str:
    """The model a relational field points to, or "" for other fields and when it names none.

    A field that is there already keeps its model when a class changes something else about it.
    """
    if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Attribute):
        return ""
    if value.func.attr not in ("Many2one", "One2many", "Many2many"):
        return ""
    named = value.args[:1] + [argument.value for argument in value.keywords if argument.arg == "comodel_name"]
    return str(_read_value(named[0], constants) or UNREADABLE) if named else ""


def _text_argument(value: ast.expr, name: str) -> str:
    """The text given for a named argument of a call, or ""."""
    arguments = value.keywords if isinstance(value, ast.Call) else []
    return next((str(a.value.value) for a in arguments if a.arg == name and isinstance(a.value, ast.Constant)), "")
