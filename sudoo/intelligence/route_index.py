"""Read the web addresses that Odoo's controllers answer to.

A controller often changes a handler of another module: `class WebsiteSale(payment_portal.PaymentPortal)` with
`@route()` on a method keeps the addresses, the type and the access of the original. So all controller classes are
collected first, and what a decorator leaves out comes from the class that it changes.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sudoo.intelligence.python_files import Names, PythonFile, Scope, assignments

# What Odoo takes when neither the decorator nor a changed handler says it.
_DEFAULTS = {"type": "http", "auth": "user", "methods": [], "csrf": True, "website": False}


@dataclass
class _Handler:
    patterns: list[str]
    options: dict[str, Any]
    signature: str
    line: int


@dataclass(eq=False)
class _Controller:
    module: str
    name: str
    bases: list[str]  # with their complete name, for example `odoo.addons.portal.controllers.portal.CustomerPortal`
    file_path: str
    handlers: dict[str, _Handler] = field(default_factory=dict)


class RouteCollector:
    """Collects the controllers of all modules and gives one row per address for the index."""

    def __init__(self, names: Names, format_signature: Callable[[ast.FunctionDef], str]) -> None:
        self._names = names
        self._format_signature = format_signature
        self._classes: dict[str, _Controller] = {}
        self._files: dict[str, PythonFile] = {}

    def add_file(self, file: PythonFile, file_path: str) -> None:
        """Add the controller classes of a file."""
        self._files[file.name] = file
        for node in file.tree.body:
            if not isinstance(node, ast.ClassDef) or not node.bases:
                continue
            controller = _Controller(
                file.module, node.name, [file.full_name(ast.unparse(base)) for base in node.bases], file_path
            )
            scope = Scope(self._names, file, assignments(node))
            for item in node.body:
                decorator = _route_decorator(item)
                if decorator is not None:
                    controller.handlers[item.name] = self._read_handler(item, decorator, scope)
            self._classes[f"{file.name}.{node.name}"] = controller

    def rows(self) -> list[dict[str, Any]]:
        rows = []
        for controller in self._classes.values():
            for method, handler in controller.handlers.items():
                patterns, options, changed = self._resolve(controller, method)
                place = {
                    "controller_class": controller.name,
                    "method_name": method,
                    "route_type": options["type"],
                    "auth": options["auth"],
                    "methods_json": json.dumps(options["methods"]),
                    "csrf": int(bool(options["csrf"])),
                    "website": int(bool(options["website"])),
                    "signature": handler.signature,
                    "source_module": controller.module,
                    "file_path": controller.file_path,
                    "line_no": handler.line,
                    "overrides": changed,
                }
                rows += [{"route_pattern": pattern, **place} for pattern in patterns or [""]]
        return rows

    def _resolve(self, controller: _Controller, method: str) -> tuple[list[str], dict[str, Any], str]:
        """The addresses and options of a handler, and the handler that it changes ("module.Class", or "")."""
        handler = controller.handlers[method]
        original, unknown_class = self._changed_handler(controller, method)
        if original is not None:
            patterns, options, _ = self._resolve(original, method)
            return handler.patterns or patterns, {**options, **handler.options}, f"{original.module}.{original.name}"
        if handler.patterns:
            return handler.patterns, {**_DEFAULTS, **handler.options}, ""
        # Only a change has no address of its own. The class it changes is not in this index, so nothing is guessed.
        return [], {**_DEFAULTS, "type": "", "auth": "", **handler.options}, unknown_class

    def _changed_handler(self, controller: _Controller, method: str) -> tuple[_Controller | None, str]:
        """The next class that handles the same method, or the name of a class that is not here."""
        below, unknown = self._below(controller)
        found = next((other for other in below if method in other.handlers), None)
        if found is None and not controller.handlers[method].patterns:
            # Odoo joins all classes that extend the same controller, so the address can also be in one beside it.
            classes = list(self._classes.values())
            for other in reversed(classes[: classes.index(controller)]):
                if method in other.handlers and other.handlers[method].patterns and self._share_parent(other, below):
                    return other, ""
        return found, "" if found else next((f"{n.split('.')[2]}.{n.split('.')[-1]}" for n in unknown), "")

    def _share_parent(self, controller: _Controller, others: list[_Controller]) -> bool:
        return any(parent in others for parent in self._below(controller)[0])

    def _below(self, controller: _Controller) -> tuple[list[_Controller], list[str]]:
        """All controllers that this one extends, the next one first, and the names of those that are not here."""
        found: list[_Controller] = []
        unknown: list[str] = []
        todo = list(controller.bases)
        while todo:
            name = todo.pop(0)
            parent = self._find(name)
            if parent is None and name.startswith("odoo.addons."):
                unknown.append(name)
            elif parent is not None and parent is not controller and parent not in found:
                found.append(parent)
                todo = [*parent.bases, *todo]
        return found, unknown

    def _find(self, name: str) -> _Controller | None:
        """A class by its complete name, also when the file that is named imports it from another one."""
        if name in self._classes:
            return self._classes[name]
        file, _, last = name.rpartition(".")
        imported = self._files[file].imports.get(last) if file in self._files else None
        return self._find(imported) if imported and imported != name else None

    def _read_handler(self, item: ast.FunctionDef, decorator: ast.Call, scope: Scope) -> _Handler:
        patterns: list[str] = []
        options: dict[str, Any] = {}
        addresses = list(decorator.args)
        for keyword in decorator.keywords:
            if keyword.arg == "route":
                addresses.append(keyword.value)
            elif keyword.arg == "methods" and isinstance(keyword.value, (ast.List, ast.Tuple)):
                options["methods"] = [str(e.value) for e in keyword.value.elts if isinstance(e, ast.Constant)]
            elif keyword.arg in _DEFAULTS and isinstance(keyword.value, ast.Constant):
                options[keyword.arg] = keyword.value.value
        for address in addresses:
            for part in address.elts if isinstance(address, (ast.List, ast.Tuple)) else [address]:
                patterns.append(scope.text(part) or ast.unparse(part))
        return _Handler(patterns, options, self._format_signature(item), item.lineno)


def _route_decorator(item: ast.stmt) -> ast.Call | None:
    """The `@route(...)` or `@http.route(...)` of a method."""
    for decorator in item.decorator_list if isinstance(item, ast.FunctionDef) else []:
        if isinstance(decorator, ast.Call) and ast.unparse(decorator.func).split(".")[-1] == "route":
            return decorator
    return None
