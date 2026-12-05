"""Data flow analyzer for Odoo Python source files.

Tracks compute chains, onchange triggers, and field read/write patterns.
"""

from __future__ import annotations

import ast
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class ComputeChain:
    field_name: str
    compute_method: str
    depends: list[str] = field(default_factory=list)
    stored: bool = False


@dataclass
class DataFlowData:
    # field_name → list of methods that write to it (self.field = ...)
    field_writes: dict[str, list[str]] = field(default_factory=dict)
    # field_name → list of methods that read it (self.field)
    field_reads: dict[str, list[str]] = field(default_factory=dict)
    # field_name → ComputeChain
    compute_chains: dict[str, ComputeChain] = field(default_factory=dict)
    # field_name → list of onchange method names
    onchange_triggers: dict[str, list[str]] = field(default_factory=dict)
    # source file
    source_file: str = ""


class _FieldDefExtractor(ast.NodeVisitor):
    """Extract field definitions and their compute/depends metadata."""

    def __init__(self) -> None:
        self.fields: dict[str, dict] = {}
        self.current_class: str | None = None

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        old = self.current_class
        self.current_class = node.name
        self.generic_visit(node)
        self.current_class = old

    def visit_Assign(self, node: ast.Assign) -> None:
        if self.current_class is None:
            return
        for target in node.targets:
            if isinstance(target, ast.Name) and isinstance(node.value, ast.Call):
                field_info = self._extract_field_call(node.value)
                if field_info:
                    self.fields[target.id] = field_info

    def _extract_field_call(self, call: ast.Call) -> dict | None:
        if isinstance(call.func, ast.Attribute):
            if isinstance(call.func.value, ast.Name) and call.func.value.id == "fields":
                info: dict = {"type": call.func.attr}
                for kw in call.keywords:
                    if kw.arg == "compute" and isinstance(kw.value, ast.Constant):
                        info["compute"] = kw.value.value
                    elif kw.arg == "store" and isinstance(kw.value, ast.Constant):
                        info["store"] = kw.value.value
                    elif kw.arg == "related" and isinstance(kw.value, ast.Constant):
                        info["related"] = kw.value.value
                    elif kw.arg == "inverse" and isinstance(kw.value, ast.Constant):
                        info["inverse"] = kw.value.value
                return info
        return None


class _DataFlowVisitor(ast.NodeVisitor):
    """Track field reads and writes in methods."""

    def __init__(self) -> None:
        self.current_method: str | None = None
        self.field_writes: dict[str, list[str]] = {}
        self.field_reads: dict[str, list[str]] = {}

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        old = self.current_method
        self.current_method = node.name
        self.generic_visit(node)
        self.current_method = old

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node: ast.Assign) -> None:
        if self.current_method:
            for target in node.targets:
                if isinstance(target, ast.Attribute):
                    if isinstance(target.value, ast.Name) and target.value.id == "self":
                        field_name = target.attr
                        self.field_writes.setdefault(field_name, [])
                        if self.current_method not in self.field_writes[field_name]:
                            self.field_writes[field_name].append(self.current_method)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if self.current_method and isinstance(node.value, ast.Name) and node.value.id == "self":
            field_name = node.attr
            if not field_name.startswith("_"):
                self.field_reads.setdefault(field_name, [])
                if self.current_method not in self.field_reads[field_name]:
                    self.field_reads[field_name].append(self.current_method)
        self.generic_visit(node)


class DataFlowAnalyzer:
    def analyze_file(self, filepath: Path) -> DataFlowData:
        source = filepath.read_text(errors="replace")
        try:
            tree = ast.parse(source, filename=str(filepath))
        except SyntaxError:
            logger.warning("SyntaxError parsing %s", filepath)
            return DataFlowData(source_file=str(filepath))

        # Extract field definitions
        field_extractor = _FieldDefExtractor()
        field_extractor.visit(tree)

        # Extract field reads/writes
        flow_visitor = _DataFlowVisitor()
        flow_visitor.visit(tree)

        # Build compute chains
        compute_chains: dict[str, ComputeChain] = {}
        depends_map = self._extract_depends(tree)

        for fname, finfo in field_extractor.fields.items():
            if "compute" in finfo:
                compute_method = finfo["compute"]
                depends = depends_map.get(compute_method, [])
                compute_chains[fname] = ComputeChain(
                    field_name=fname,
                    compute_method=compute_method,
                    depends=depends,
                    stored=finfo.get("store", False),
                )

        # Build onchange triggers
        onchange_triggers: dict[str, list[str]] = {}
        onchange_map = self._extract_onchanges(tree)
        for method_name, trigger_fields in onchange_map.items():
            for field_name in trigger_fields:
                onchange_triggers.setdefault(field_name, []).append(method_name)

        return DataFlowData(
            field_writes=flow_visitor.field_writes,
            field_reads=flow_visitor.field_reads,
            compute_chains=compute_chains,
            onchange_triggers=onchange_triggers,
            source_file=str(filepath),
        )

    def _extract_depends(self, tree: ast.Module) -> dict[str, list[str]]:
        """Extract @api.depends('field1', 'field2') -> {method: [fields]}."""
        depends: dict[str, list[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                        if dec.func.attr == "depends":
                            fields = [arg.value for arg in dec.args if isinstance(arg, ast.Constant)]
                            depends[node.name] = fields
        return depends

    def _extract_onchanges(self, tree: ast.Module) -> dict[str, list[str]]:
        """Extract @api.onchange('field1') -> {method: [fields]}."""
        onchanges: dict[str, list[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                        if dec.func.attr == "onchange":
                            fields = [arg.value for arg in dec.args if isinstance(arg, ast.Constant)]
                            onchanges[node.name] = fields
        return onchanges

    def analyze_module(self, module_path: Path) -> list[DataFlowData]:
        results = []
        models_dir = module_path / "models"
        if models_dir.exists():
            for py_file in models_dir.rglob("*.py"):
                if py_file.name == "__init__.py":
                    continue
                results.append(self.analyze_file(py_file))
        return results
