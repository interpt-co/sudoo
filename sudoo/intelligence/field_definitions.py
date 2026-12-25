"""What an Odoo field is once every module had its say.

A module that changes a detail of a field writes only that detail: `fields.Selection(selection_add=[...])` keeps the
compute method and the values of the original. So a definition is kept as what it really says (`read_field`), and the
definitions are laid over each other in the order in which Odoo loads them (`merge_field`).
"""

from __future__ import annotations

import ast
import json
from typing import Any

from sudoo.intelligence.python_files import Scope

# What stands without a name in `fields.Many2one("res.partner", "Customer")`.
_WITHOUT_NAME = {
    "Many2one": ("comodel_name", "string"),
    "One2many": ("comodel_name", "inverse_name", "string"),
    "Many2many": ("comodel_name", "relation", "column1", "column2", "string"),
    "Selection": ("selection", "string"),
    "Reference": ("selection", "string"),
    "Float": ("string", "digits"),
    "Monetary": ("string", "currency_field"),
}
# A type that continues another one keeps what was said before. Any other change of type starts from nothing.
_CONTINUES = {("Image", "Binary"), ("Reference", "Selection"), ("Many2oneReference", "Integer")}
# The parts of a definition that have a column of their own.
TEXT_PARTS = ("comodel_name", "inverse_name", "related", "compute", "string", "domain")
# The name under which a definition keeps what `**something` adds to it.
OTHER_PARTS = "**"


def read_field(value: ast.expr, scope: Scope) -> tuple[str, dict[str, Any]] | None:
    """The type of a field and everything its definition says, or None when this is no field.

    Values that are only known when the code runs are kept as `{"code": ...}`.
    """
    if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Attribute):
        return None
    if not isinstance(value.func.value, ast.Name) or value.func.value.id != "fields":
        return None
    field_type = value.func.attr
    arguments = dict(zip(_WITHOUT_NAME.get(field_type, ("string",)), value.args))
    # `**related_employee_field("work_phone")` can set anything, so it is kept as it is written.
    arguments.update({keyword.arg or OTHER_PARTS: keyword.value for keyword in value.keywords})
    given: dict[str, Any] = {}
    for name, node in arguments.items():
        keys = _selection_keys(node, scope) if name in ("selection", "selection_add") else None
        given[name] = _value(node, scope) if keys is None else list(dict.fromkeys(keys))
    return field_type, given


def text_of(value: Any) -> str:
    """A part of a definition as text: the name of a method, a model, a domain."""
    if isinstance(value, dict):
        return str(value.get("code", ""))
    return "" if value is None or value is False else str(value)


def _value(node: ast.expr, scope: Scope) -> Any:
    if isinstance(node, ast.Constant) and (node.value is None or isinstance(node.value, (str, int, float, bool))):
        return node.value
    return scope.text(node) or {"code": ast.unparse(node)[:500]}


def _selection_keys(node: ast.expr, scope: Scope, depth: int = 0) -> list[str] | None:
    """The values of a selection that is written out, also when it is a list with a name. Otherwise None."""
    if depth > 5:
        return None
    if isinstance(node, (ast.Name, ast.Attribute)):
        found = scope.find(node)
        return _selection_keys(*found, depth + 1) if found else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = [_selection_keys(side, scope, depth + 1) for side in (node.left, node.right)]
    elif isinstance(node, (ast.List, ast.Tuple)):
        parts = [
            _selection_keys(item.value, scope, depth + 1)
            if isinstance(item, ast.Starred)
            else _key(item.elts[0], scope)
            if isinstance(item, (ast.Tuple, ast.List)) and item.elts
            else None
            for item in node.elts
        ]
    elif isinstance(node, ast.Call) and ast.unparse(node).endswith(".items()"):
        values, place = scope.find(node.func.value) or (None, scope)
        parts = [_key(key, place) for key in values.keys] if isinstance(values, ast.Dict) else [None]
    elif isinstance(node, ast.Call) and ast.unparse(node.func) == "list" and len(node.args) == 1:
        return _selection_keys(node.args[0], scope, depth + 1)
    else:
        return None
    return None if None in parts else [key for part in parts for key in part]


def _key(node: ast.expr | None, scope: Scope) -> list[str] | None:
    text = str(node.value) if isinstance(node, ast.Constant) else scope.text(node)
    return None if text is None else [text]


def merge_field(definitions: list[dict[str, Any]]) -> dict[str, Any]:
    """One field out of its definitions, given in the order in which Odoo loads them.

    The result has the columns of a definition. `source_module`, `file_path` and `line_no` are those of the first
    one, and `changed_by` has the modules that came after it. `store`, `required` and `readonly` are what Odoo makes
    of the definitions, also where none of them says it. `selection_json` has the values that are written out and
    `selection_from` the code that sets others. `selection_whole` tells whether the written ones are all of them.
    """
    field_type = definitions[-1]["field_type"]
    start = 0
    for place, definition in enumerate(definitions):
        if definition["field_type"] != field_type and (field_type, definition["field_type"]) not in _CONTINUES:
            start = place + 1
    given: dict[str, Any] = {}
    values: list[str] = []
    code: list[Any] = []
    whole = False
    for definition in definitions[start:]:
        own = json.loads(definition["attrs_json"] or "{}")
        # In older data what stands without a name is only in its column.
        own.update({part: definition[part] for part in TEXT_PARTS if definition[part] and part not in own})
        in_column = json.loads(definition["selection_json"] or "[]")
        if in_column and "selection" not in own:
            own["selection"] = in_column
        added = own.pop("selection_add", [])
        given.update(own)
        if "selection" in own:
            whole = isinstance(own["selection"], list)
            values, code = (own["selection"], []) if whole else ([], [own["selection"]])
        if isinstance(added, list):
            values = _with_added(values, added)
        else:
            code, whole = [*code, added], False

    # As Odoo does it: a calculated field is neither stored nor editable, unless its definition says so.
    related, compute = given.get("related"), given.get("compute")
    calculated = bool(related or compute)
    modules = list(dict.fromkeys(definition["source_module"] for definition in definitions))
    return {
        **definitions[0],
        "field_type": field_type,
        **{part: text_of(given.get(part)) for part in TEXT_PARTS},
        "store": bool(given.get("store", not calculated)),
        "required": bool(given.get("required", False)),
        "company_dependent": given.get("company_dependent") is True,
        "readonly": bool(given.get("readonly", bool(related) or (calculated and not given.get("inverse")))),
        "selection_json": json.dumps(values),
        "selection_from": " and ".join(filter(None, map(text_of, code))),
        "selection_whole": whole,
        "other_parts": text_of(given.get(OTHER_PARTS)),
        "attrs_json": json.dumps(given),
        "changed_by": modules[1:],
        "definitions": definitions,
    }


def _with_added(keys: list[str], added: list[str]) -> list[str]:
    """Add the values of `selection_add`: before the known value that follows them there, else at the end."""
    result = list(keys)
    new: list[str] = []
    for key in added:
        if key in result:
            place = result.index(key)
            result[place:place] = new
            new = []
        else:
            new.append(key)
    return result + new


def automatic_fields(version: str, *, lowest: bool, log_access: bool | None) -> list[dict[str, Any]]:
    """The fields that Odoo adds to a class, as rows of the index. No module has a line of code for them.

    ``lowest`` is the class below all others of a model. ``log_access`` is None unless the class makes a model with
    records, and says then whether these records know who changed them.
    """
    named = {
        "id": ("Id", {"string": "ID", "readonly": True}),
        "display_name": ("Char", {"string": "Display Name", "compute": "_compute_display_name"}),
    }
    by, on = {"comodel_name": "res.users", "readonly": True}, {"readonly": True}
    log = {
        "create_uid": ("Many2one", {**by, "string": "Created by"}),
        "create_date": ("Datetime", {**on, "string": "Created on"}),
        "write_uid": ("Many2one", {**by, "string": "Last Updated by"}),
        "write_date": ("Datetime", {**on, "string": "Last Updated on"}),
    }
    if version == "16.0":
        named["__last_update"] = ("Datetime", {"string": "Last Modified on", "compute": "compute_concurrency_field"})
    # Before 19.0 a mixin has no id and no name. Since then they come from what lies below all models.
    has_name = log_access is not None if version in ("16.0", "17.0", "18.0") else lowest
    fields = {**(named if has_name else {}), **(log if log_access else {})}
    return [
        {
            "model_name": "",
            "field_name": name,
            "source_module": "base",
            "field_type": field_type,
            **{part: text_of(given.get(part)) for part in TEXT_PARTS},
            "selection_json": "[]",
            "attrs_json": json.dumps(given),
            "file_path": "",
            "line_no": 0,
        }
        for name, (field_type, given) in fields.items()
    ]
