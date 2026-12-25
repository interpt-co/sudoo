"""Which classes make up an Odoo model, and in which order they override each other.

A model is made of the classes of many modules. Odoo puts them on top of each other in the order in which the modules
load, with the models named in `_inherit` in between, and `base` below all of them. Python's own rules for classes with
several parents decide the final order, so they are used here as well.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

# The class in Odoo's own code below the model `base`. It has the methods that every model has.
ORM_BASE = "BaseModel"


@dataclass(frozen=True)
class ModelClass:
    """One class statement of a module."""

    seq: int  # its place among all classes of Odoo, in the order in which they are loaded
    model: str
    module: str
    inherit: tuple[str, ...]
    inherits: dict[str, str]
    log_access: bool | None  # of a class that makes a model with records: whether they know who changed them


class ClassOrder:
    """The classes behind each model, for one set of installed modules (None: all of them)."""

    def __init__(self, conn: sqlite3.Connection, installed: frozenset[str] | None = None) -> None:
        self._conn = conn
        self._installed = installed
        self._models: dict[str, type | None] = {}

    def of(self, model: str) -> list[ModelClass]:
        """The classes of a model with everything it inherits. The first one is at the bottom, the last one wins."""
        built = self._build(model)
        ordered = [vars(cls).get("source") for cls in reversed(built.__mro__)] if built else []
        return [source for source in ordered if source]

    def _classes_in(self, model: str) -> list[ModelClass]:
        rows = self._conn.execute("SELECT * FROM model_classes WHERE model_name = ? ORDER BY seq", (model,))
        return [
            ModelClass(
                seq=row["seq"],
                model=model,
                module=row["source_module"],
                inherit=tuple(json.loads(row["inherit_json"])),
                inherits=json.loads(row["inherits_json"]),
                log_access=None if row["log_access"] is None else bool(row["log_access"]),
            )
            for row in rows
            if self._installed is None or row["source_module"] in self._installed
        ]

    def _build(self, model: str) -> type | None:
        if model in self._models:
            return self._models[model]
        self._models[model] = None  # a model that inherits itself through another one ends here
        # Every model inherits `base`, without saying it.
        below = {ORM_BASE: (), "base": (ORM_BASE,)}.get(model, ("base",))
        parents: list[type] = []
        for source in self._classes_in(model):
            above = [type(model, (), {"source": source})]
            for name in (*source.inherit, *below):
                inherited = parents if name == model else [self._build(name)]
                for parent in inherited:
                    if parent in above:
                        above.remove(parent)
                    if parent is not None:
                        above.append(parent)
            parents = above
        if parents:
            self._models[model] = _join(model, parents)
        return self._models[model]


def _join(model: str, parents: list[type]) -> type:
    try:
        return type(model, tuple(parents), {})
    except TypeError:
        # Only in older data, which does not tell in which order modules add parents: "thread, then attachment" does
        # not work when attachment itself comes on top of thread. It brings thread along, so thread can be left out.
        own = [p for p in parents if not any(p is not other and issubclass(other, p) for other in parents)]
        return type(model, tuple(own), {})
