"""Read an Odoo model from a snapshot with everything it inherits, as Odoo puts it together."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any

from sudoo.intelligence.class_order import ClassOrder, ModelClass
from sudoo.intelligence.field_definitions import automatic_fields, merge_field

_METHOD_COLUMNS = (
    "model_name, method_name, source_module, class_seq, signature, decorators_json, calls_super, file_path, line_no"
)
# Where a field comes from when no class writes it down.
AUTOMATIC = "every model"


class ModelReader:
    """Fields and methods of models, for one set of installed modules (None: all of them)."""

    def __init__(self, conn: sqlite3.Connection, version: str, installed: frozenset[str] | None = None) -> None:
        self._conn = conn
        self._version = version
        self._order = ClassOrder(conn, installed)
        self._fields: dict[str, dict[str, dict[str, Any]]] = {}

    def parents(self, model: str) -> list[str]:
        """The models that the classes of this one name in `_inherit`."""
        own = [source for source in self._order.of(model) if source.model == model]
        return list(dict.fromkeys(name for source in own for name in source.inherit if name != model))

    def delegates(self, model: str) -> dict[str, str]:
        """The models whose fields this one shows as its own (`_inherits`), with the field that leads to them."""
        links: dict[str, str] = {}
        for source in self._order.of(model):
            links.update(source.inherits)
        return links

    def fields(self, model: str) -> dict[str, dict[str, Any]]:
        """Every field of a model. The ones that its own classes write come first.

        `inherited_from` is empty for these and names the model that brings the others. `through` is the field that
        leads to a record of that model, when the value belongs to such a record (`_inherits`).
        """
        if model in self._fields:
            return self._fields[model]
        self._fields[model] = {}  # a model that delegates to itself ends here
        rows: list[dict[str, Any]] = []
        for source, written in self._by_class("model_fields", "*", self._order.of(model)):
            added = automatic_fields(self._version, lowest=not rows, log_access=source.log_access)
            names = {row["field_name"] for row in written}  # Odoo leaves these out
            rows += [row for row in added if row["field_name"] not in names]
            rows += written
        definitions: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            definitions[row["field_name"]].append(row)

        found: dict[str, dict[str, Any]] = {}
        for name, parts in definitions.items():
            own = any(row["model_name"] == model for row in parts)
            origin = "" if own else next((row["model_name"] for row in parts if row["model_name"]), AUTOMATIC)
            found[name] = {**merge_field(parts), "inherited_from": origin, "through": ""}
            if found[name]["company_dependent"] and self._version in ("16.0", "17.0"):
                found[name]["store"] = False  # the values were in `ir.property`, not in a column of the model
        for parent, link in ({} if self._is_abstract(model) else self.delegates(model)).items():
            for name, field in self.fields(parent).items():
                if name not in found:
                    found[name] = {
                        **field,
                        "related": f"{link}.{name}",
                        "compute": "",
                        "store": False,
                        "inherited_from": parent,
                        "through": link,
                    }
        ordered = sorted(found.values(), key=lambda field: (field["inherited_from"] != "", field["field_name"]))
        self._fields[model] = {field["field_name"]: field for field in ordered}
        return self._fields[model]

    def methods(self, model: str) -> dict[str, list[dict[str, Any]]]:
        """The definitions of every method of a model, without their code. The last one is called first."""
        stacks: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for _source, rows in self._by_class("model_methods", _METHOD_COLUMNS, self._order.of(model)):
            for row in rows:
                stacks[row["method_name"]].append(row)
        return dict(sorted(stacks.items()))

    def method_stack(self, model: str, method: str) -> list[dict[str, Any]]:
        """All definitions of one method with their code, the original first and the one that wins last."""
        found = self._by_class("model_methods", "*", self._order.of(model), "AND method_name = ?", (method,))
        return [row for _source, rows in found for row in rows]

    def _by_class(
        self, table: str, columns: str, classes: list[ModelClass], condition: str = "", values: tuple[str, ...] = ()
    ) -> list[tuple[ModelClass, list[dict[str, Any]]]]:
        """What each of these classes writes."""
        models = sorted({source.model for source in classes})
        rows = self._conn.execute(
            f"SELECT {columns} FROM {table} WHERE model_name IN ({', '.join('?' * len(models))}) {condition} "
            "ORDER BY line_no",
            (*models, *values),
        )
        by_class: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            by_class[row["model_name"], row["class_seq"]].append(dict(row))
        return [(source, by_class[source.model, source.seq]) for source in classes]

    def _is_abstract(self, model: str) -> bool:
        row = self._conn.execute("SELECT model_type FROM models WHERE name = ?", (model,)).fetchone()
        return row is None or row["model_type"] == "AbstractModel"


def origin(stack: list[dict[str, Any]], model: str) -> str:
    """The model that brings a method along, or "" when the model has a definition of its own."""
    return "" if any(row["model_name"] == model for row in stack) else stack[-1]["model_name"]


def modules_of(stack: list[dict[str, Any]], model: str) -> list[str]:
    """The modules of a stack of definitions, with the model where it is another one."""
    return [
        row["source_module"] if row["model_name"] == model else f"{row['source_module']} ({row['model_name']})"
        for row in stack
    ]
