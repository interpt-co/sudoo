"""Read the classes of Odoo's models for the index: what they inherit, their fields, methods and constraints."""

from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Callable
from typing import Any

from sudoo.intelligence.class_order import ORM_BASE
from sudoo.intelligence.field_definitions import TEXT_PARTS, read_field, text_of
from sudoo.intelligence.module_parser import (
    _detect_super_calls,
    _extract_method_calls,
    _extract_self_field_refs,
    _get_method_source,
    _parse_all_decorators,
    _parse_inherits_dict,
)
from sudoo.intelligence.python_files import Names, PythonFile, Scope, assignment_lines, assignments

_MODEL_TYPES = ("Model", "TransientModel", "AbstractModel")
_TABLE_OBJECTS = ("Constraint", "UniqueIndex", "Index")


def _json(value: Any) -> str:
    return json.dumps(value, default=str, separators=(",", ":"))


class ModelCollector:
    """Collects the models of all modules, in the order in which Odoo loads them, and keeps the rows for the index."""

    def __init__(self, names: Names, format_signature: Callable[[ast.FunctionDef], str]) -> None:
        self.models: dict[str, dict[str, Any]] = {}
        self.classes: list[dict[str, Any]] = []
        self.fields: list[dict[str, Any]] = []
        self.methods: list[dict[str, Any]] = []
        self.constraints: list[dict[str, Any]] = []
        self._names = names
        self._format_signature = format_signature
        self._types: dict[str, str] = {}  # of every class that is some kind of model, by its complete name

    def add_file(self, file: PythonFile, file_path: str, load_rank: int) -> None:
        """Add the model classes of a file."""
        places: dict[str, dict[str, Any]] = {}
        for node in file.tree.body:
            if isinstance(node, ast.ClassDef):
                model_type = self._model_type(node, file)
                if model_type:
                    self._types[f"{file.name}.{node.name}"] = model_type
                model = self._add_class(node, file, file_path, model_type or "Model")
                if model:
                    places[node.name] = place = {
                        "model_name": model,
                        "source_module": file.module,
                        "load_rank": load_rank,
                        "file_path": file_path,
                        "class_seq": self.classes[-1]["seq"],
                    }
                    scope = Scope(self._names, file, assignments(node))
                    for name, value, line in assignment_lines(node):
                        self._add_field(name, value, scope, {**place, "line_no": line})
                    self._add_methods(node, file.text.splitlines(), place)
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                # `global` is a word of Python, so ir.rule gets its field with `setattr(IrRule, "global", global_)`.
                called = [ast.unparse(node.value.func), *(ast.unparse(argument) for argument in node.value.args)]
                if len(called) == 4 and called[0] == "setattr" and called[1] in places and called[3] in file.constants:
                    place = {**places[called[1]], "line_no": node.lineno}
                    value = file.constants[called[3]]
                    self._add_field(called[2].strip("'\""), value, Scope(self._names, file, {}), place)

    def _model_type(self, node: ast.ClassDef, file: PythonFile) -> str:
        """The kind of model, which can also come from a class of another file, or "" for any other class."""
        for base in node.bases:
            name = file.full_name(ast.unparse(base))
            last = name.rpartition(".")[2]
            found = last if last in _MODEL_TYPES else self._types.get(name)
            if found:
                return found
        return ""

    def _add_class(self, node: ast.ClassDef, file: PythonFile, file_path: str, model_type: str) -> str:
        """Add the class itself and tell which model it belongs to, or "" when it is no model."""
        values = assignments(node)
        scope = Scope(self._names, file, values)
        inherit = _texts(values.get("_inherit"), scope)
        name = next(iter(_texts(values.get("_name"), scope) + inherit[:1]), "")
        if node.name == "BaseModel" and file.name == "odoo.models":
            name, model_type = ORM_BASE, "AbstractModel"
        if not name:
            return ""
        inherits = _parse_inherits_dict(values["_inherits"]) if isinstance(values.get("_inherits"), ast.Dict) else {}
        for field, value in values.items():
            # `delegate=True` on a field is another way to write `_inherits`: ir.cron takes its name so.
            if isinstance(value, ast.Call) and any(keyword.arg == "delegate" for keyword in value.keywords):
                _type, given = read_field(value, scope) or ("", {})
                if given.get("delegate") is True and text_of(given.get("comodel_name")):
                    inherits[text_of(given["comodel_name"])] = field

        defines = name not in inherit
        log_access = None
        if defines and model_type != "AbstractModel":
            said = [values[part] for part in ("_log_access", "_auto") if isinstance(values.get(part), ast.Constant)]
            log_access = int(bool(said[0].value)) if said else 1
        self.classes.append(
            {
                "seq": len(self.classes),
                "model_name": name,
                "source_module": file.module,
                "inherit_json": _json(inherit),
                "inherits_json": _json(inherits),
                "log_access": log_access,
                "file_path": file_path,
                "line_no": node.lineno,
            }
        )
        if name != ORM_BASE:
            description = next(iter(_texts(values.get("_description"), scope)), "")
            model = self.models.setdefault(
                name, {"description": "", "model_type": model_type, "inherit": [], "inherits": {}, "source_modules": []}
            )
            model["description"] = model["description"] or description
            if defines:
                model["model_type"] = model_type
            model["inherit"] += [parent for parent in inherit if parent not in model["inherit"]]
            model["inherits"].update(inherits)
            if file.module not in model["source_modules"]:
                model["source_modules"].append(file.module)
            self._add_constraints(values, {"model_name": name, "source_module": file.module, "file_path": file_path})
        return name

    def _add_field(self, name: str, value: ast.expr, scope: Scope, place: dict[str, Any]) -> None:
        definition = read_field(value, scope)
        if definition is None:
            return
        field_type, given = definition
        keys = given.get("selection")
        self.fields.append(
            {
                **place,
                "field_name": name,
                "field_type": field_type,
                **{part: text_of(given.get(part)) for part in TEXT_PARTS},
                "store": int(given["store"]) if isinstance(given.get("store"), bool) else None,
                "required": int(given.get("required") is True),
                "readonly": int(given.get("readonly") is True),
                "selection_json": _json(keys if isinstance(keys, list) else []),
                "attrs_json": _json(given),
            }
        )

    def _add_methods(self, node: ast.ClassDef, lines: list[str], place: dict[str, Any]) -> None:
        for item in node.body:
            if not isinstance(item, ast.FunctionDef):
                continue
            source = _get_method_source(item, lines)
            self.methods.append(
                {
                    **place,
                    "method_name": item.name,
                    "signature": self._format_signature(item),
                    "decorators_json": _json([decorator.raw for decorator in _parse_all_decorators(item)]),
                    "calls_super": int(_detect_super_calls(item)),
                    "self_refs_json": _json(_extract_self_field_refs(item)[:50]),
                    "method_calls_json": _json(_extract_method_calls(item)[:50]),
                    "body_hash": hashlib.sha256(source.encode("utf-8", errors="replace")).hexdigest()[:16],
                    "source": source,
                    "line_no": item.lineno,
                }
            )

    def _add_constraints(self, values: dict[str, ast.expr], place: dict[str, Any]) -> None:
        for name, value in values.items():
            if name == "_sql_constraints" and isinstance(value, (ast.List, ast.Tuple)):
                rows = [item for item in value.elts if isinstance(item, (ast.Tuple, ast.List)) and len(item.elts) > 1]
                found = [("sql_constraint", row, [_shown(part) for part in row.elts]) for row in rows]
            elif isinstance(value, ast.Call) and ast.unparse(value.func).removeprefix("models.") in _TABLE_OBJECTS:
                kind = ast.unparse(value.func).removeprefix("models.")
                found = [(kind, value, [name, *(_shown(part) for part in value.args)])]
            else:
                continue
            for kind, written, parts in found:
                parts += [""] * (3 - len(parts))
                texts = dict(zip(("name", "definition", "message"), parts))
                self.constraints.append({**place, **texts, "kind": kind, "line_no": written.lineno})


def _shown(node: ast.expr) -> str:
    """A text on one line, or the code that makes it."""
    text = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ast.unparse(node)
    return " ".join(text.split())


def _texts(node: ast.expr | None, scope: Scope) -> list[str]:
    """The texts of `"one"` or `["one", "two"]`, also when it is a name: website writes `_inherit = _name`."""
    parts = node.elts if isinstance(node, (ast.List, ast.Tuple)) else [node]
    return [text for part in parts if (text := scope.text(part))]
