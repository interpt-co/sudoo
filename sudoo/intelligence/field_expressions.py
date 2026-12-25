"""Reads which fields the expressions in a module use, in the text of a view, an action or a field definition.

`invisible="not product_uom"` uses a field of the record on the screen. `[("order_id.name", "=", name)]` searches for
one field and compares it with another. Text that is not Python gives nothing: Odoo reports that by itself.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator

# Names that Odoo and the browser give to every expression.
_ALWAYS_THERE = frozenset(
    {"True", "False", "None", "true", "false", "self", "uid", "id", "context", "allowed_company_ids"}
    | {"current_company_id", "active_id", "active_ids", "active_model", "companies", "user", "raw_value"}
    | {"time", "datetime", "relativedelta", "current_date", "context_today", "today", "now", "ref"}
    | {"abs", "len", "bool", "float", "int", "str", "unicode", "set", "parent"}
)
_OPERATOR = re.compile(r"[<>=!]+|(not )?(any!?|in|i?like)|=i?like|child_of|parent_of")
# %(module.xml_id)d stands for the number of another record.
_REFERENCE = re.compile(r"%\([\w.]+\)[ds]")


def parse(text: str) -> ast.expr | None:
    try:
        return ast.parse(_REFERENCE.sub("1", text.strip()), mode="eval").body
    except (SyntaxError, ValueError):
        return None


def text_of(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def names_used(node: ast.AST | None) -> set[str]:
    """The fields of the record on the screen that an expression reads. `parent.name` is a field of the outer record."""
    nodes = list(ast.walk(node)) if node else []
    names = {part.id for part in nodes if isinstance(part, ast.Name)} - _ALWAYS_THERE
    outer = (part for part in nodes if isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name))
    return names | {f"parent.{part.attr}" for part in outer if part.value.id == "parent"}


def condition_path(node: ast.AST) -> str:
    """The field path of a search condition such as `("user_id.name", "=", 1)`, or ""."""
    if isinstance(node, (ast.Tuple, ast.List)):
        parts = node.elts
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Domain":
        parts = node.args
    else:
        return ""
    return text_of(parts[0]) if len(parts) == 3 and _OPERATOR.fullmatch(text_of(parts[1])) else ""


def searched_paths(node: ast.AST | None, start: str = "") -> Iterator[str]:
    """Every field path that a search condition names. What stands after "any" is about the records of that field."""
    if node is None:
        return
    if path := condition_path(node):
        path = f"{start}{path}"
        yield path
        start = f"{path}."
    for child in ast.iter_child_nodes(node):
        yield from searched_paths(child, start)


def sorted_paths(text: str) -> list[str]:
    """The field paths of a sort order such as `date desc, partner_id.name`."""
    return re.findall(r"(?:^|,)\s*([\w.]+)", text)


def context_values(node: ast.AST | None) -> dict[str, ast.expr]:
    """The entries of a context such as `{"group_by": "date:month", "default_name": name}`."""
    if not isinstance(node, ast.Dict):
        return {}
    return {text_of(key): value for key, value in zip(node.keys, node.values) if text_of(key)}


def grouped_paths(node: ast.AST | None) -> list[str]:
    """The field paths behind `group_by`, which is one text such as `date:month` or a list of them."""
    texts = [text_of(part) for part in ast.walk(node)] if node else []
    return [text.partition(":")[0] for text in texts if text]
