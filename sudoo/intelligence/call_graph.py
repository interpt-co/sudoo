"""Call graph analyzer for Odoo Python source files."""

from __future__ import annotations

import ast
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class OrmCall:
    model: str
    method: str  # search, create, write, unlink, browse, etc.

    def __str__(self) -> str:
        return f"{self.model}.{self.method}"


@dataclass
class CallGraphData:
    # method_name → list of called method names
    calls: dict[str, list[str]] = field(default_factory=dict)
    # method_name → list of ORM calls (self.env['model'].method())
    orm_calls: dict[str, list[OrmCall]] = field(default_factory=dict)
    # method_name → list of callers (reverse index)
    called_by: dict[str, list[str]] = field(default_factory=dict)
    # source file
    source_file: str = ""


class _CallVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.current_method: str | None = None
        self.current_class: str | None = None
        self.calls: dict[str, list[str]] = {}
        self.orm_calls: dict[str, list[OrmCall]] = {}

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        old_class = self.current_class
        self.current_class = node.name
        self.generic_visit(node)
        self.current_class = old_class

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        old_method = self.current_method
        self.current_method = node.name
        self.calls.setdefault(node.name, [])
        self.orm_calls.setdefault(node.name, [])
        self.generic_visit(node)
        self.current_method = old_method

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        if self.current_method is None:
            self.generic_visit(node)
            return

        # Check for self.env['model.name'].method() pattern
        if self._is_env_call(node):
            orm_call = self._extract_env_call(node)
            if orm_call:
                self.orm_calls[self.current_method].append(orm_call)

        # Check for self.method_name() or self.field.method_name() calls
        if isinstance(node.func, ast.Attribute):
            method_name = node.func.attr
            # self.method_name()
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "self":
                self.calls[self.current_method].append(method_name)
            # self.field_ids.method_name()
            elif isinstance(node.func.value, ast.Attribute):
                if isinstance(node.func.value.value, ast.Name) and node.func.value.value.id == "self":
                    self.calls[self.current_method].append(method_name)

        self.generic_visit(node)

    def _is_env_call(self, node: ast.Call) -> bool:
        """Check if this is self.env['...'].method() pattern."""
        if not isinstance(node.func, ast.Attribute):
            return False
        value = node.func.value
        if isinstance(value, ast.Subscript) and isinstance(value.value, ast.Attribute):
            if value.value.attr == "env":
                return True
        return False

    def _extract_env_call(self, node: ast.Call) -> OrmCall | None:
        """Extract model name and method from self.env['model'].method()."""
        try:
            attr = node.func
            subscript = attr.value
            model_name = None
            if isinstance(subscript.slice, ast.Constant):
                model_name = subscript.slice.value
            if model_name and isinstance(attr, ast.Attribute):
                return OrmCall(model=model_name, method=attr.attr)
        except (AttributeError, TypeError):
            pass
        return None


class CallGraphAnalyzer:
    def analyze_file(self, filepath: Path) -> CallGraphData:
        source = filepath.read_text(errors="replace")
        try:
            tree = ast.parse(source, filename=str(filepath))
        except SyntaxError:
            logger.warning("SyntaxError parsing %s", filepath)
            return CallGraphData(source_file=str(filepath))

        visitor = _CallVisitor()
        visitor.visit(tree)

        # Build reverse index
        called_by: dict[str, list[str]] = {}
        for caller, callees in visitor.calls.items():
            for callee in callees:
                called_by.setdefault(callee, []).append(caller)

        return CallGraphData(
            calls=visitor.calls,
            orm_calls=visitor.orm_calls,
            called_by=called_by,
            source_file=str(filepath),
        )

    def analyze_module(self, module_path: Path) -> list[CallGraphData]:
        results = []
        models_dir = module_path / "models"
        if models_dir.exists():
            for py_file in models_dir.rglob("*.py"):
                if py_file.name == "__init__.py":
                    continue
                results.append(self.analyze_file(py_file))
        return results
