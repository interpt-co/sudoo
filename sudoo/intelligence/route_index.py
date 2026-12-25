"""Read the web addresses that Odoo's controllers answer to.

A controller often changes a handler of another module: `class WebsiteSale(payment_portal.PaymentPortal)` with
`@route()` on a method keeps the addresses, the type and the access of the original. So all controller classes are
collected first, and what a decorator leaves out comes from the class that it changes.

Most addresses are written out. Some are put together by code, and what only the running code knows of them stays in
braces: `/shop/category{_get_parent_category_route(depth)}`.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, TypeVar

from sudoo.intelligence.module_parser import _find_route_decorator
from sudoo.intelligence.python_files import Names, PythonFile, Scope, assignments

# What Odoo takes when neither the decorator nor a changed handler says it.
_DEFAULTS = {"type": "http", "auth": "user", "methods": [], "csrf": True, "website": False}
_Named = TypeVar("_Named")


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
    methods: list[tuple[ast.FunctionDef, ast.Call, Scope]]  # with their decorator and the place where they stand
    handlers: dict[str, _Handler] = field(default_factory=dict)


class RouteCollector:
    """Collects the controllers of all modules and gives one row per address for the index."""

    def __init__(self, names: Names, format_signature: Callable[[ast.FunctionDef], str]) -> None:
        self._names = names
        self._format_signature = format_signature
        self._classes: dict[str, _Controller] = {}
        self._functions: dict[str, tuple[ast.FunctionDef, PythonFile]] = {}
        self._files: dict[str, PythonFile] = {}

    def add_file(self, file: PythonFile, file_path: str) -> None:
        """Add the controller classes of a file."""
        self._files[file.name] = file
        for node in file.tree.body:
            if isinstance(node, ast.FunctionDef):
                self._functions[f"{file.name}.{node.name}"] = (node, file)
            if not isinstance(node, ast.ClassDef) or not node.bases:
                continue
            scope = Scope(self._names, file, assignments(node))
            methods = [item for item in node.body if isinstance(item, ast.FunctionDef)]
            self._classes[f"{file.name}.{node.name}"] = _Controller(
                file.module,
                node.name,
                [file.full_name(ast.unparse(base)) for base in node.bases],
                file_path,
                [(item, route, scope) for item in methods if (route := _find_route_decorator(item)) is not None],
            )

    def rows(self) -> list[dict[str, Any]]:
        rows = []
        for controller in self._classes.values():  # only now all functions and names are known
            controller.handlers = {item.name: self._read_handler(item, *more) for item, *more in controller.methods}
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
        # Odoo joins all classes that extend the same controller, so one beside this can have changed the method before.
        classes = list(self._classes.values())
        for other in reversed(classes[: classes.index(controller)]):
            parents = self._below(other)[0] if method in other.handlers else []
            if controller in parents or not parents:
                continue
            only_change = found is None and not controller.handlers[method].patterns
            has_address = only_change and other.handlers[method].patterns
            if found in parents or (has_address and any(parent in below for parent in parents)):
                return other, ""
        return found, "" if found else next((f"{n.split('.')[2]}.{n.split('.')[-1]}" for n in unknown), "")

    def _below(self, controller: _Controller) -> tuple[list[_Controller], list[str]]:
        """All controllers that this one extends, the next one first, and the names of those that are not here."""
        found: list[_Controller] = []
        unknown: list[str] = []
        todo = list(controller.bases)
        while todo:
            name = todo.pop(0)
            parent = self._find(name, self._classes)
            if parent is None and name.startswith("odoo.addons."):
                unknown.append(name)
            elif parent is not None and parent is not controller and parent not in found:
                found.append(parent)
                todo = [*parent.bases, *todo]
        return found, unknown

    def _find(self, name: str, known: dict[str, _Named]) -> _Named | None:
        """A class or function by its complete name, also when the file that is named imports it from another one."""
        if name in known:
            return known[name]
        file, _, last = name.rpartition(".")
        imported = self._files[file].imports.get(last) if file in self._files else None
        return self._find(imported, known) if imported and imported != name else None

    def _read_handler(self, item: ast.FunctionDef, decorator: ast.Call, scope: Scope) -> _Handler:
        given = [(keyword.arg, keyword.value) for keyword in decorator.keywords]
        wrapper = self._find(scope.file.full_name(ast.unparse(decorator.func)), self._functions)
        options = _options([*(_set_by_wrapper(wrapper[0]) if wrapper else []), *given])
        written = [*decorator.args, *(value for name, value in given if name == "route")]
        patterns = [address for part in written for address in self._addresses(part, scope)]
        return _Handler(list(dict.fromkeys(patterns)), options, self._format_signature(item), item.lineno)

    def _addresses(self, node: ast.expr, scope: Scope, depth: int = 0) -> list[str]:
        """The addresses in an argument of `route`, with `{code}` for what is only known when the code runs."""
        text = scope.text(node)
        if text is not None:
            return [text]
        if isinstance(node, ast.Constant):
            return []
        if isinstance(node, ast.Starred):
            return self._addresses(node.value, scope, depth)
        joined = isinstance(node, ast.BinOp) and any(isinstance(side, ast.List) for side in (node.left, node.right))
        if isinstance(node, (ast.List, ast.Tuple)) or joined:
            parts = [node.left, node.right] if isinstance(node, ast.BinOp) else node.elts
            return [address for part in parts for address in self._addresses(part, scope, depth)]
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
            turns = _turns(node.generators, scope)
            return [address for turn in turns for address in self._addresses(node.elt, turn, depth)]
        found = self._returned(node, scope) if isinstance(node, ast.Call) else scope.find(node)
        if found and depth < 5:
            return self._addresses(*found, depth + 1)
        return [f"{{{ast.unparse(node)}}}"]

    def _returned(self, call: ast.Call, scope: Scope) -> tuple[ast.expr, Scope] | None:
        """What a function like `_get_category_routes("/page")` returns, with the texts that it is called with."""
        found = self._find(scope.file.full_name(ast.unparse(call.func)), self._functions)
        returns = [node.value for node in ast.walk(found[0]) if isinstance(node, ast.Return)] if found else []
        if found is None or len(returns) != 1 or returns[0] is None:
            return None
        names = [argument.arg for argument in found[0].args.args]
        local = dict(zip(reversed(names), reversed(found[0].args.defaults)))
        for name, value in [*zip(names, call.args), *((keyword.arg or "", keyword.value) for keyword in call.keywords)]:
            local = _with_text(local, name, scope.text(value))
        return returns[0], Scope(self._names, found[1], local)


def _turns(loops: list[ast.comprehension], scope: Scope) -> Iterator[Scope]:
    """The names in each turn of `for base in ("event", "events")`. Unknown values give one turn without them."""
    if not loops:
        yield scope
        return
    values, place = scope.find(loops[0].iter) or (loops[0].iter, scope)
    known = isinstance(values, (ast.List, ast.Tuple)) and not loops[0].ifs
    for text in [place.text(value) for value in values.elts] if known else [None]:
        local = _with_text(scope.local, ast.unparse(loops[0].target), text)
        yield from _turns(loops[1:], Scope(scope.names, scope.file, local))


def _with_text(local: dict[str, ast.expr], name: str, text: str | None) -> dict[str, ast.expr]:
    """The names of a place with one more, or without it when its value is not known."""
    others = {key: value for key, value in local.items() if key != name}
    return others if text is None else {**others, name: ast.Constant(text)}


def _options(given: Iterable[tuple[str | None, ast.expr]]) -> dict[str, Any]:
    """The options of a route that are written out."""
    options: dict[str, Any] = {}
    for name, value in given:
        if name == "methods" and isinstance(value, (ast.List, ast.Tuple)):
            options[name] = [str(e.value) for e in value.elts if isinstance(e, ast.Constant)]
        elif name in _DEFAULTS and isinstance(value, ast.Constant):
            options[name] = value.value
    return options


def _set_by_wrapper(function: ast.FunctionDef) -> Iterator[tuple[str | None, ast.expr]]:
    """What a wrapper around `route` sets by itself: `iot_route` makes every address `auth='none'`."""
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
            yield ast.unparse(node.targets[0].slice).strip("'"), node.value
        elif isinstance(node, ast.Call) and ast.unparse(node.func).endswith(".setdefault") and len(node.args) == 2:
            yield ast.unparse(node.args[0]).strip("'"), node.args[1]
        elif isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "route":
            yield from ((keyword.arg, keyword.value) for keyword in node.keywords)
