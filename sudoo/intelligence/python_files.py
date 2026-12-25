"""Find the Python files of an Odoo module in the order in which Python loads them.

Odoo imports a module and nothing else: a file that no `import` reaches is never used, and when two classes of one
module change the same method, the one that is imported last wins.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from sudoo.utils.paths import ODOO_MANIFEST_NAMES

_NOT_LOADED = {"tests", "static", "migrations", "upgrades", "i18n"}


@dataclass
class PythonFile:
    path: Path
    module: str
    name: str  # as other files import it, for example `odoo.addons.sale.models.sale_order`
    text: str
    tree: ast.Module

    @cached_property
    def imports(self) -> dict[str, str]:
        """What each imported name stands for: `portal` -> `odoo.addons.portal.controllers.portal`."""
        names: dict[str, str] = {}
        for node, target in _imports(self):
            if isinstance(node, ast.Import):
                # `import odoo.http` gives the name `odoo`.
                names.update(
                    {
                        alias.asname or alias.name.split(".")[0]: alias.name
                        if alias.asname
                        else alias.name.split(".")[0]
                        for alias in node.names
                    }
                )
            else:
                names.update({alias.asname or alias.name: f"{target}.{alias.name}" for alias in node.names})
        return names

    def full_name(self, name: str) -> str:
        """`portal.CustomerPortal` as `odoo.addons.portal.controllers.portal.CustomerPortal`, as this file imports it."""
        first, dot, rest = name.partition(".")
        return f"{self.imports.get(first, f'{self.name}.{first}')}{dot}{rest}"

    @cached_property
    def constants(self) -> dict[str, ast.expr]:
        """The `NAME = value` statements outside of classes and functions."""
        return assignments(self.tree)


def assignments(node: ast.Module | ast.ClassDef) -> dict[str, ast.expr]:
    """The `name = value` and `name: Type = value` statements directly in a file or a class."""
    return {name: value for name, value, _line in assignment_lines(node)}


def assignment_lines(node: ast.Module | ast.ClassDef) -> list[tuple[str, ast.expr, int]]:
    """The same as `assignments`, with the line, in the order in which they are written."""
    values: list[tuple[str, ast.expr, int]] = []
    for item in node.body:
        if isinstance(item, ast.Assign):
            values += [(target.id, item.value, item.lineno) for target in item.targets if isinstance(target, ast.Name)]
        elif isinstance(item, ast.AnnAssign) and item.value is not None and isinstance(item.target, ast.Name):
            values.append((item.target.id, item.value, item.lineno))
    return values


class Names:
    """What the names at the top of files stand for, in all files that were added so far."""

    def __init__(self) -> None:
        self._values: dict[str, tuple[ast.expr, PythonFile]] = {}

    def add(self, file: PythonFile) -> None:
        # Lists and texts are the values that fields and routes refer to.
        kinds = (ast.Constant, ast.JoinedStr, ast.BinOp, ast.List, ast.Tuple, ast.Dict)
        self._values.update(
            {f"{file.name}.{name}": (value, file) for name, value in file.constants.items() if isinstance(value, kinds)}
        )

    def find(self, full_name: str) -> tuple[ast.expr, PythonFile] | None:
        return self._values.get(full_name)


@dataclass
class Scope:
    """The place in a file where a value is written, to find out what a name in it stands for."""

    names: Names
    file: PythonFile
    local: dict[str, ast.expr]  # the names in the class around it

    def find(self, node: ast.expr) -> tuple[ast.expr, Scope] | None:
        """The value behind `NAME` or `other_file.NAME`, with the place where that one is written."""
        name = ast.unparse(node)
        if name in self.local:
            return self.local[name], self
        found = self.names.find(self.file.full_name(name))
        return (found[0], Scope(self.names, found[1], {})) if found else None

    def text(self, node: ast.expr | None, depth: int = 0) -> str | None:
        """A text, also when it is a name (`_return_url`, `const.WEBHOOK`) or put together. None for anything else."""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, (ast.Name, ast.Attribute)):
            found = self.find(node) if depth < 5 else None
            return found[1].text(found[0], depth + 1) if found else None
        if isinstance(node, ast.JoinedStr):
            return "".join(self.text(part, depth) or "" for part in node.values)
        if isinstance(node, ast.FormattedValue):
            text = self.text(node.value, depth)
            return f"{{{ast.unparse(node.value)}}}" if text is None else text
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.text(node.left, depth), self.text(node.right, depth)
            return None if left is None or right is None else left + right
        return None


def read_python_file(path: Path, module: str, name: str) -> PythonFile | None:
    """Parse a file, or None when it cannot be read as Python."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return PythonFile(path, module, name, text, ast.parse(text))
    except (SyntaxError, ValueError, OSError):
        return None


def module_python_files(addon_dir: Path) -> list[PythonFile]:
    """The files of a module, each one after the files that it imports from the same module."""
    if (addon_dir / "__init__.py").is_file():
        found: dict[Path, PythonFile | None] = {}
        _follow_imports(addon_dir, addon_dir / "__init__.py", found, order := [])
        return order
    # Not a Python package, so nothing tells the order.
    paths = [p for p in sorted(addon_dir.rglob("*.py")) if not _NOT_LOADED.intersection(p.relative_to(addon_dir).parts)]
    files = [_read(addon_dir, path) for path in paths if path.name not in ODOO_MANIFEST_NAMES]
    return [file for file in files if file]


def _read(addon_dir: Path, path: Path) -> PythonFile | None:
    parts = path.relative_to(addon_dir).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return read_python_file(path, addon_dir.name, ".".join(("odoo.addons", addon_dir.name, *parts)))


def _follow_imports(addon_dir: Path, path: Path, found: dict[Path, PythonFile | None], order: list[PythonFile]) -> None:
    if path in found or not path.is_file():
        return
    file = found[path] = _read(addon_dir, path)
    if file is None:
        return
    package = f"odoo.addons.{addon_dir.name}"
    for node, target in _imports(file):
        for name in [target] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]:
            if name != package and not name.startswith(f"{package}."):
                continue
            steps = name[len(package) + 1 :].split(".") if name != package else []
            # `from .models import sale` can mean the file sale.py or a name inside models/__init__.py.
            inside = [alias.name for alias in node.names] if isinstance(node, ast.ImportFrom) else []
            for candidate in ([*steps], *([*steps, one] for one in inside)):
                _follow_path(addon_dir, candidate, found, order)
    order.append(file)


def _follow_path(
    addon_dir: Path, steps: list[str], found: dict[Path, PythonFile | None], order: list[PythonFile]
) -> None:
    folder = addon_dir
    for step in steps:
        if (folder / step).is_dir():
            folder = folder / step
            _follow_imports(addon_dir, folder / "__init__.py", found, order)
        else:
            _follow_imports(addon_dir, folder / f"{step}.py", found, order)
            return


def _imports(file: PythonFile) -> Iterator[tuple[ast.Import | ast.ImportFrom, str]]:
    """The imports that run when the file is loaded, with the complete name of what a `from` import reads."""
    is_package = file.path.name == "__init__.py"
    for node in _import_statements(file.tree.body):
        target = ""
        if isinstance(node, ast.ImportFrom):
            target = node.module or ""
            if node.level:
                parts = file.name.split(".")
                up = node.level - (1 if is_package else 0)
                target = ".".join([*(parts[:-up] if up else parts), *([node.module] if node.module else [])])
        yield node, target


def _import_statements(statements: list[ast.stmt]) -> Iterator[ast.Import | ast.ImportFrom]:
    for node in statements:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        elif isinstance(node, (ast.If, ast.Try, ast.With)):
            for_type_hints = isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test)
            yield from _import_statements([] if for_type_hints else node.body)
            for handler in getattr(node, "handlers", []):
                yield from _import_statements(handler.body)
            yield from _import_statements([*getattr(node, "orelse", []), *getattr(node, "finalbody", [])])
