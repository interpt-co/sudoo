"""Finds Python code that uses a field under a name that this Odoo version no longer has.

`self.env["res.users"].create({"groups_id": ...})` says which model it means, so there the answer is certain.
`vals["groups_id"]` does not, and gets a warning. A name that is no field at all, such as the column in
`fields.Many2many("res.groups", "my_rel", "doc_id", "groups_id")`, is left alone.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.module_scope import ModuleScope
from sudoo.intelligence.module_source import ModelClass, SourceFile
from sudoo.knowledge.renamed_fields import RENAMED_NAMES

# These give records of the same model as the ones they are called on.
_SAME_MODEL = frozenset(
    {"browse", "copy", "create", "exists", "filtered", "filtered_domain", "new", "search", "search_fetch", "sorted"}
    | {"sudo", "with_company", "with_context", "with_env", "with_user"}
)
_TAKES_VALUES = frozenset({"create", "write", "new", "update", "copy"})
_TAKES_DOMAIN = frozenset({"search", "search_count", "search_fetch", "search_read", "filtered_domain", "read_group"})
_TAKES_PATH = frozenset({"mapped", "filtered", "sorted"})
_RELATIONS = frozenset({"Many2one", "One2many", "Many2many"})
_OPERATOR = re.compile(r"[<>=!]+|(not )?(any!?|in|i?like)|=i?like|child_of|parent_of")
# Code for several versions of Odoo asks for the version or for the field before it uses a name.
_CAREFUL = re.compile(r"\bversion_info\b|\bhasattr\(|\b_fields\b")
_RENAMED = re.compile(rf"\b({'|'.join(sorted(RENAMED_NAMES))})\b")
# Odoo 19.0 renamed it on every model that had it, so it is worth a word also where the model is not known.
_GROUPS = "groups_id"

Use = tuple[str, str, int]  # model ("" when the code does not say it), field name, line


def check_renamed_fields(
    src: SourceFile, classes: dict[ast.ClassDef, ModelClass], scope: ModuleScope, report: ModuleCheckReport
) -> None:
    if not _RENAMED.search(src.text):
        return
    careful = _CAREFUL.search(src.text) is not None
    is_own = any(_GROUPS in cls.fields for source in scope.sources for cls in source.model_classes)
    uses = {use for use in _uses(src.tree, classes, scope) if use[1] in RENAMED_NAMES}
    for model, name, line in sorted(uses, key=lambda use: (use[2], use)):
        if hint := scope.renamed(model or "res.users", name):
            if model:
                text = f"This uses the field `{name}` of `{model}`, which Odoo {scope.db.version} no longer has."
                report.add("warning" if careful else "critical", "python", src.rel, line, text, hint)
            elif name == _GROUPS and not careful and not is_own:
                text = f"This uses the name `{name}`, which users, menus, views and actions no longer have."
                report.add("warning", "python", src.rel, line, text, f"If it is about one of those: {hint}")


def _uses(tree: ast.Module, classes: dict[ast.ClassDef, ModelClass], scope: ModuleScope) -> Iterator[Use]:
    for part in tree.body:
        cls = classes.get(part) if isinstance(part, ast.ClassDef) else None
        reader = _Reader(scope, cls.name if cls and cls.named else "")
        if not isinstance(part, ast.ClassDef):
            reader.learn_names(part)
            yield from reader.uses(part)
            continue
        if cls is None:  # in a test, `self.user` keeps what setUp() gave it
            reader.learn_names(part)
        shared = {name: model for name, model in reader.names.items() if name.startswith("self.")}
        for item in part.body:
            reader.names = dict(shared)
            reader.learn_names(item)
            yield from reader.uses(item)


class _Reader:
    """Tells which model an expression stands for, as far as the code says it."""

    def __init__(self, scope: ModuleScope, own_model: str) -> None:
        self.scope = scope
        self.own_model = own_model
        self.names: dict[str, str] = {}  # `user` or `self.user`, with the model it holds records of

    def learn_names(self, part: ast.AST) -> None:
        """Note what the names in a piece of code stand for. One that gets different things counts as not known."""
        given: dict[str, set[str]] = {}
        for node in ast.walk(part):
            pairs: list[tuple[ast.expr | None, ast.expr]] = []
            if isinstance(node, ast.Assign):
                pairs = [(target, node.value) for target in node.targets]
            elif isinstance(node, (ast.For, ast.comprehension)):
                pairs = [(node.target, node.iter)]
            elif isinstance(node, ast.withitem):
                pairs = [(node.optional_vars, node.context_expr)]
            for target, value in pairs:
                if name := _name(target):
                    models = given.setdefault(name, set())
                    models.add(self.model_of(value))
                    self.names[name] = next(iter(models)) if len(models) == 1 else ""

    def model_of(self, node: ast.expr | None) -> str:
        if isinstance(node, ast.Name) and node.id == "self":
            return self.own_model
        if known := self.names.get(_name(node)):
            return known
        if isinstance(node, ast.Attribute):
            if _is_env(node.value):
                return "res.users" if node.attr == "user" else ""
            return self._comodel(self.model_of(node.value), node.attr)
        if isinstance(node, ast.Subscript):
            return _text(node.slice) if _is_env(node.value) else self.model_of(node.value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _SAME_MODEL:
            return self.model_of(node.func.value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Form" and node.args:
            return self.model_of(node.args[0])
        return ""

    def _comodel(self, model: str, field_name: str) -> str:
        return self.scope.comodel(model, field_name).strip("?") if model else ""

    def uses(self, part: ast.AST) -> Iterator[Use]:
        """Every place where a name is used as a field."""
        placed: set[ast.AST] = set()  # values and conditions of which the model is known
        for node in ast.walk(part):
            if isinstance(node, ast.Attribute) and node.attr in RENAMED_NAMES:
                yield self.model_of(node.value), node.attr, node.lineno
            elif isinstance(node, ast.Subscript) and _text(node.slice) in RENAMED_NAMES:
                yield self.model_of(node.value), _text(node.slice), node.lineno
            elif isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)):
                yield "", _text(node.left), node.lineno
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                model, values, domain = self._arguments(node, node.func)
                for inner in ast.walk(values) if model and values else ():
                    if isinstance(inner, ast.Dict) and inner not in placed:
                        placed.update(ast.walk(inner))
                        yield from ((model, name, line) for name, line in _keys(inner))
                for inner in ast.walk(domain) if model and domain else ():
                    if (path := _condition_path(inner)) and inner not in placed:
                        placed.update(ast.walk(inner))
                        yield from self._path(model, path, inner.lineno)
                if model and node.func.attr in _TAKES_PATH and node.args:
                    yield from self._path(model, _text(node.args[0]).split(" ")[0], node.lineno)
            elif isinstance(node, ast.Dict) and node not in placed:
                yield from (("", name, line) for name, line in _keys(node))
            if (path := _condition_path(node)) and node not in placed:
                yield from (("", name, node.lineno) for name in path.split("."))

    def _arguments(self, call: ast.Call, method: ast.Attribute) -> tuple[str, ast.expr | None, ast.expr | None]:
        """The model that a call is about, and what it takes as values and as search condition."""
        first = call.args[0] if call.args else None
        domain = next((argument.value for argument in call.keywords if argument.arg == "domain"), None)
        if method.attr in _RELATIONS:
            return _text(first), None, domain
        return (
            self.model_of(method.value),
            first if method.attr in _TAKES_VALUES else None,
            domain or first if method.attr in _TAKES_DOMAIN else None,
        )

    def _path(self, model: str, path: str, line: int) -> Iterator[Use]:
        """The fields on a path such as `user_id.groups_id`, each with its model."""
        for name in path.split("."):
            yield model, name, line
            model = self._comodel(model, name)


def _name(node: ast.expr | None) -> str:
    """How a value is called in the code: `user`, or `self.user` for something kept on the object or its class."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
        return f"self.{node.attr}"
    return ""


def _text(node: ast.expr | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _is_env(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "env") or (isinstance(node, ast.Attribute) and node.attr == "env")


def _keys(values: ast.Dict) -> list[tuple[str, int]]:
    return [(_text(key), key.lineno) for key in values.keys if key is not None and _text(key)]


def _condition_path(node: ast.AST) -> str:
    """The field path of a search condition such as `("user_id.name", "=", 1)`, or ""."""
    if isinstance(node, (ast.Tuple, ast.List)):
        parts = node.elts
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Domain":
        parts = node.args
    else:
        return ""
    return _text(parts[0]) if len(parts) == 3 and _OPERATOR.fullmatch(_text(parts[1])) else ""
