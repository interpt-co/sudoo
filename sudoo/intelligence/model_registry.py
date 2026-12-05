"""Build model/field registry from Odoo source code."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sudoo.intelligence.module_parser import (
    FieldDef,
    MethodDef,
    ModelDef,
    ViewDef,
    parse_models,
    parse_models_enriched,
    parse_views,
)
from sudoo.utils.paths import ODOO_MANIFEST_NAMES


@dataclass
class RegisteredModel:
    """A model with all its fields merged from inheritance."""

    name: str
    fields: dict[str, FieldDef] = field(default_factory=dict)
    methods: set[str] = field(default_factory=set)
    inherit_chain: list[str] = field(default_factory=list)
    source_modules: list[str] = field(default_factory=list)
    inherits_map: dict[str, str] = field(default_factory=dict)


class ModelRegistry:
    """Registry of all models and fields from an Odoo source tree."""

    def __init__(self) -> None:
        self._models: dict[str, RegisteredModel] = {}

    @property
    def models(self) -> dict[str, RegisteredModel]:
        return self._models

    def scan_addons_path(self, addons_path: Path) -> None:
        """Scan an addons directory and register all models."""
        if not addons_path.is_dir():
            return

        for addon_dir in sorted(addons_path.iterdir()):
            if not addon_dir.is_dir() or addon_dir.name.startswith("."):
                continue
            # Check if it's an Odoo module
            has_manifest = any((addon_dir / m).is_file() for m in ODOO_MANIFEST_NAMES)
            if not has_manifest:
                continue

            models = parse_models(addon_dir)
            for _model_name, model_def in models.items():
                self._register_model(model_def, addon_dir.name)

    def _register_model(self, model_def: ModelDef, source_module: str) -> None:
        """Register or merge a model definition."""
        name = model_def.name

        if name not in self._models:
            self._models[name] = RegisteredModel(name=name)

        reg = self._models[name]
        reg.fields.update(model_def.fields)
        reg.methods.update(model_def.methods)
        if model_def.inherit:
            reg.inherit_chain.extend(model_def.inherit)
        if model_def.inherits:
            reg.inherits_map.update(model_def.inherits)
        if source_module not in reg.source_modules:
            reg.source_modules.append(source_module)

    def get_model(self, name: str) -> RegisteredModel | None:
        """Get a registered model by name."""
        return self._models.get(name)

    def get_field(self, model_name: str, field_name: str) -> FieldDef | None:
        """Get a field definition from a model."""
        model = self.get_model(model_name)
        if model:
            return model.fields.get(field_name)
        return None

    def search_models(self, pattern: str) -> list[str]:
        """Search model names matching a pattern."""
        pattern_lower = pattern.lower()
        return [name for name in sorted(self._models.keys()) if pattern_lower in name.lower()]

    def get_all_model_names(self) -> list[str]:
        """Get all registered model names."""
        return sorted(self._models.keys())

    def diff(self, other: ModelRegistry) -> dict:
        """Compare this registry with another and return differences."""
        self_names = set(self._models.keys())
        other_names = set(other._models.keys())

        result = {
            "added_models": sorted(other_names - self_names),
            "removed_models": sorted(self_names - other_names),
            "field_changes": {},
        }

        for model_name in sorted(self_names & other_names):
            self_fields = set(self._models[model_name].fields.keys())
            other_fields = set(other._models[model_name].fields.keys())

            added = sorted(other_fields - self_fields)
            removed = sorted(self_fields - other_fields)

            if added or removed:
                result["field_changes"][model_name] = {
                    "added": added,
                    "removed": removed,
                }

        return result


@dataclass
class EnrichedRegisteredModel(RegisteredModel):
    """A model with enriched method definitions for fingerprinting."""

    method_defs: dict[str, MethodDef] = field(default_factory=dict)


class EnrichedModelRegistry(ModelRegistry):
    """Registry with enriched model data including method definitions and view context."""

    def __init__(self) -> None:
        super().__init__()
        self._views_by_model: dict[str, list[ViewDef]] = {}

    @property
    def views_by_model(self) -> dict[str, list[ViewDef]]:
        return self._views_by_model

    def scan_addons_path_enriched(self, addons_path: Path) -> None:
        """Scan an addons directory with enriched model and view extraction."""
        if not addons_path.is_dir():
            return

        for addon_dir in sorted(addons_path.iterdir()):
            if not addon_dir.is_dir() or addon_dir.name.startswith("."):
                continue
            has_manifest = any((addon_dir / m).is_file() for m in ODOO_MANIFEST_NAMES)
            if not has_manifest:
                continue

            # Parse enriched models
            models = parse_models_enriched(addon_dir)
            for _model_name, model_def in models.items():
                self._register_enriched_model(model_def, addon_dir.name)

            # Parse views
            views = parse_views(addon_dir)
            for view_def in views:
                if view_def.model:
                    self._views_by_model.setdefault(view_def.model, []).append(view_def)

    def _register_enriched_model(self, model_def: ModelDef, source_module: str) -> None:
        """Register or merge an enriched model definition."""
        name = model_def.name

        if name not in self._models:
            self._models[name] = EnrichedRegisteredModel(name=name)

        reg = self._models[name]
        reg.fields.update(model_def.fields)
        reg.methods.update(model_def.methods)
        if model_def.inherit:
            reg.inherit_chain.extend(model_def.inherit)
        if model_def.inherits:
            reg.inherits_map.update(model_def.inherits)
        if source_module not in reg.source_modules:
            reg.source_modules.append(source_module)

        # Merge method_defs if the registered model supports it
        if isinstance(reg, EnrichedRegisteredModel):
            reg.method_defs.update(model_def.method_defs)

    def get_model_def(self, model_name: str) -> ModelDef | None:
        """Get a ModelDef-compatible object for fingerprinting."""
        reg = self._models.get(model_name)
        if not reg:
            return None

        method_defs = {}
        if isinstance(reg, EnrichedRegisteredModel):
            method_defs = reg.method_defs

        return ModelDef(
            name=reg.name,
            fields=reg.fields,
            methods=list(reg.methods),
            method_defs=method_defs,
            inherit=reg.inherit_chain,
            inherits=reg.inherits_map,
        )
