"""Module compiler: validate and enrich module specs using intelligence data.

Takes a JSON module specification (as the LLM would produce), validates it against
a VersionSnapshot, auto-corrects common issues, and generates a complete module
using the existing ModuleGenerator.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sudoo.intelligence.snapshot import VersionSnapshot

logger = logging.getLogger(__name__)


@dataclass
class CompilationWarning:
    """A warning or info message from the compilation process."""

    severity: str  # "error", "warning", "info"
    category: str  # "comodel", "naming", "depends", "deprecation", "xpath"
    message: str


@dataclass
class CompilationResult:
    """Result of compiling a module spec."""

    module_path: str
    files_created: list[str]
    warnings: list[CompilationWarning] = field(default_factory=list)
    auto_corrections: list[str] = field(default_factory=list)


class ModuleCompiler:
    """Compile a module spec with validation and enrichment from intelligence data."""

    def __init__(self, snapshot: VersionSnapshot, version: str):
        self.snapshot = snapshot
        self.version = version
        self.warnings: list[CompilationWarning] = []
        self.corrections: list[str] = []

    def compile(self, spec: dict, output_path: Path) -> CompilationResult:
        """Validate, enrich, and generate a module from a spec.

        Args:
            spec: Module specification dict (see format in plan).
            output_path: Parent directory where the module will be created.

        Returns:
            CompilationResult with files created, warnings, and auto-corrections.
        """
        self.warnings = []
        self.corrections = []

        # Enrich the spec with intelligence data
        enriched = self._enrich_spec(spec)

        # Handle inherit_views by generating XML
        if enriched.get("inherit_views"):
            self._process_inherit_views(enriched)

        # Generate using the existing ModuleGenerator
        from sudoo.scaffold.generator import ModuleGenerator

        generator = ModuleGenerator(version=self.version)
        module_path = generator.create_from_spec(enriched, output_path)

        # Write any additional inherit view files
        self._write_inherit_views(enriched, module_path)

        files_created = [str(p.relative_to(output_path)) for p in module_path.rglob("*") if p.is_file()]

        return CompilationResult(
            module_path=str(module_path),
            files_created=sorted(files_created),
            warnings=self.warnings,
            auto_corrections=self.corrections,
        )

    def _enrich_spec(self, spec: dict) -> dict:
        """Validate and enrich the spec using snapshot data."""
        enriched = dict(spec)  # Shallow copy

        # Normalize inherit: True → inherit: ["model_name"] for ModuleGenerator compatibility
        for model in enriched.get("models", []):
            inherit = model.get("inherit")
            if inherit is True:
                model["inherit"] = [model["name"]]
            elif isinstance(inherit, str):
                model["inherit"] = [inherit]

        self._validate_comodels(enriched)
        self._validate_naming(enriched)
        self._auto_add_depends(enriched)
        self._check_deprecations(enriched)
        self._enrich_inherit_views(enriched)

        return enriched

    def _validate_comodels(self, spec: dict) -> None:
        """Check comodel_name references exist in the snapshot."""
        for model_spec in spec.get("models", []):
            for field_spec in model_spec.get("fields", []):
                comodel = field_spec.get("comodel_name", "")
                if not comodel:
                    continue
                if comodel in self.snapshot.models:
                    continue

                # Try fuzzy match
                close_match = self._fuzzy_match_model(comodel)
                if close_match:
                    field_spec["comodel_name"] = close_match
                    self.corrections.append(
                        f"Auto-corrected comodel `{comodel}` -> `{close_match}` "
                        f"on field `{field_spec.get('name', '?')}`"
                    )
                    self.warnings.append(
                        CompilationWarning(
                            severity="info",
                            category="comodel",
                            message=f"Comodel `{comodel}` corrected to `{close_match}`",
                        )
                    )
                else:
                    self.warnings.append(
                        CompilationWarning(
                            severity="error",
                            category="comodel",
                            message=f"Comodel `{comodel}` not found in {self.snapshot.version} "
                            f"(field `{field_spec.get('name', '?')}`)",
                        )
                    )

    def _validate_naming(self, spec: dict) -> None:
        """Check field naming conventions."""
        for model_spec in spec.get("models", []):
            for field_spec in model_spec.get("fields", []):
                fname = field_spec.get("name", "")
                ftype = field_spec.get("type", "")

                if ftype == "Many2one" and not fname.endswith("_id"):
                    self.warnings.append(
                        CompilationWarning(
                            severity="warning",
                            category="naming",
                            message=f"Many2one field `{fname}` should end with `_id`",
                        )
                    )

                if ftype in ("One2many", "Many2many") and not fname.endswith("_ids"):
                    self.warnings.append(
                        CompilationWarning(
                            severity="warning",
                            category="naming",
                            message=f"{ftype} field `{fname}` should end with `_ids`",
                        )
                    )

                if ftype == "Boolean" and not (fname.startswith("is_") or fname.startswith("has_")):
                    self.warnings.append(
                        CompilationWarning(
                            severity="warning",
                            category="naming",
                            message=f"Boolean field `{fname}` should start with `is_` or `has_`",
                        )
                    )

    def _auto_add_depends(self, spec: dict) -> None:
        """Auto-add module dependencies based on comodel references."""
        current_depends = set(spec.get("depends", []))
        module_name = spec.get("module_name", "")

        for model_spec in spec.get("models", []):
            # Check inherited models
            if model_spec.get("inherit"):
                model_name = model_spec.get("name", "")
                model_snap = self.snapshot.get_model(model_name)
                if model_snap and model_snap.source_modules:
                    defining_module = model_snap.source_modules[0]
                    if defining_module != module_name and defining_module not in current_depends:
                        current_depends.add(defining_module)
                        self.corrections.append(
                            f"Auto-added dependency `{defining_module}` (defines inherited model `{model_name}`)"
                        )

            # Check comodel dependencies
            for field_spec in model_spec.get("fields", []):
                comodel = field_spec.get("comodel_name", "")
                if not comodel or comodel not in self.snapshot.models:
                    continue
                comodel_snap = self.snapshot.models[comodel]
                if comodel_snap.source_modules:
                    defining_module = comodel_snap.source_modules[0]
                    if defining_module != module_name and defining_module not in current_depends:
                        # Don't add 'base' unless explicitly needed
                        if defining_module == "base":
                            continue
                        current_depends.add(defining_module)
                        self.corrections.append(
                            f"Auto-added dependency `{defining_module}` (defines comodel `{comodel}`)"
                        )

        spec["depends"] = sorted(current_depends)

    def _check_deprecations(self, spec: dict) -> None:
        """Check if inherited fields/methods are deprecated.

        Deprecation information is no longer stored on FieldDef. This method is
        a no-op and kept for API compatibility.
        """

    def _enrich_inherit_views(self, spec: dict) -> None:
        """Validate and enrich inherit_views specs against resolved views."""
        for view_spec in spec.get("inherit_views", []):
            parent_xml_id = view_spec.get("parent_xml_id", "")
            if not parent_xml_id:
                continue

            # Check parent view exists
            parent_view = self.snapshot.views.get(parent_xml_id)
            if not parent_view:
                self.warnings.append(
                    CompilationWarning(
                        severity="error",
                        category="xpath",
                        message=f"Parent view `{parent_xml_id}` not found in {self.snapshot.version}",
                    )
                )
                continue

            # If we have a view resolver, validate xpaths
            if self.snapshot.view_resolver:
                try:
                    resolved_arch = self.snapshot.view_resolver.resolve(parent_xml_id)
                    self._validate_xpaths(view_spec, resolved_arch, parent_xml_id)
                except Exception:
                    pass

    def _validate_xpaths(self, view_spec: dict, resolved_arch: str, parent_xml_id: str) -> None:
        """Validate xpath expressions against the resolved view arch."""
        try:
            from lxml import etree

            root = etree.fromstring(resolved_arch.encode() if isinstance(resolved_arch, str) else resolved_arch)
        except Exception:
            return

        for xpath_spec in view_spec.get("xpaths", []):
            expr = xpath_spec.get("expr", "")
            if not expr:
                continue
            try:
                result = root.xpath(expr)
                if not result:
                    self.warnings.append(
                        CompilationWarning(
                            severity="warning",
                            category="xpath",
                            message=f"XPath `{expr}` matches nothing in resolved view `{parent_xml_id}`",
                        )
                    )
            except Exception:
                self.warnings.append(
                    CompilationWarning(
                        severity="error",
                        category="xpath",
                        message=f"Invalid XPath expression `{expr}`",
                    )
                )

    def _process_inherit_views(self, spec: dict) -> None:
        """Process inherit_views into data file references."""
        # Ensure data files list exists
        # The inherit views will be written separately in _write_inherit_views
        if "inherit_views" in spec:
            for view_spec in spec["inherit_views"]:
                model = view_spec.get("model", "unknown")
                model_technical = model.replace(".", "_")
                # Add data file reference (will be picked up by manifest generator)
                data_files = spec.setdefault("_inherit_view_files", [])
                filename = f"views/{model_technical}_views_inherit.xml"
                if filename not in data_files:
                    data_files.append(filename)

    def _write_inherit_views(self, spec: dict, module_path: Path) -> None:
        """Write inherit view XML files."""
        from sudoo.scaffold.view_generator import ViewGenerator

        view_gen = ViewGenerator(version=self.version)

        module_name = spec.get("module_name", module_path.name)

        # Group inherit_views by model
        by_model: dict[str, list[dict]] = {}
        for view_spec in spec.get("inherit_views", []):
            model = view_spec.get("model", "unknown")
            by_model.setdefault(model, []).append(view_spec)

        for model, view_specs in by_model.items():
            model_technical = model.replace(".", "_")
            views_dir = module_path / "views"
            views_dir.mkdir(exist_ok=True)

            parts = ['<?xml version="1.0" encoding="utf-8"?>', "<odoo>", ""]

            for view_spec in view_specs:
                parent_xml_id = view_spec.get("parent_xml_id", "")
                xpaths = view_spec.get("xpaths", [])

                xml = view_gen.generate_inherit_view_xml(module_name, parent_xml_id, model, xpaths)
                parts.append(xml)
                parts.append("")

            parts.append("</odoo>")
            parts.append("")

            view_file = views_dir / f"{model_technical}_views_inherit.xml"
            view_file.write_text("\n".join(parts))

            # Update manifest data list
            manifest_file = module_path / "__manifest__.py"
            if manifest_file.is_file():
                content = manifest_file.read_text()
                inherit_ref = f'"views/{model_technical}_views_inherit.xml"'
                if inherit_ref not in content:
                    # Simple insertion before the closing bracket of data list
                    content = content.replace(
                        '    ],\n    "installable"',
                        f'        {inherit_ref},\n    ],\n    "installable"',
                    )
                    manifest_file.write_text(content)

    def _fuzzy_match_model(self, name: str) -> str | None:
        """Find a close match for a model name (typo correction)."""
        name_lower = name.lower()

        # Try removing trailing 's' (e.g., "res.partners" -> "res.partner")
        if name_lower.endswith("s"):
            candidate = name_lower[:-1]
            if candidate in self.snapshot.models:
                return candidate

        # Try adding trailing 's'
        candidate = name_lower + "s"
        if candidate in self.snapshot.models:
            return candidate

        # Try common fixes
        for model_name in self.snapshot.models:
            # Levenshtein distance 1 (simple: one char difference)
            if len(model_name) == len(name_lower):
                diffs = sum(1 for a, b in zip(model_name, name_lower, strict=False) if a != b)
                if diffs == 1:
                    return model_name

        return None
