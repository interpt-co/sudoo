"""The models, views and modules of an Odoo source tree, as the optional search index (sudoo.rag) reads them."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from sudoo.intelligence.module_parser import (
    FieldDef,
    MethodDef,
    ViewDef,
    parse_manifest,
    parse_models_enriched,
    parse_views,
)
from sudoo.utils.paths import ODOO_MANIFEST_NAMES

logger = logging.getLogger(__name__)

# Where an Odoo checkout keeps its modules. A folder that is not there is left out.
_ADDONS_FOLDERS = ("addons", "odoo/addons", "odoo/odoo/addons", "enterprise", "industry", "design-themes")


@dataclass
class ModuleManifest:
    """What a module says about itself."""

    name: str
    version: str
    depends: list[str] = field(default_factory=list)


@dataclass
class ModelSnapshot:
    """One model with everything that the modules put into it."""

    name: str
    fields: dict[str, FieldDef] = field(default_factory=dict)
    methods: dict[str, MethodDef] = field(default_factory=dict)
    inherit_chain: list[str] = field(default_factory=list)
    inherits_map: dict[str, str] = field(default_factory=dict)
    source_modules: list[str] = field(default_factory=list)  # the module that defines the model comes first


@dataclass
class VersionSnapshot:
    """Everything that was read from one Odoo version."""

    version: str
    models: dict[str, ModelSnapshot] = field(default_factory=dict)
    views: dict[str, ViewDef] = field(default_factory=dict)  # by full id, such as sale.view_order_form
    modules: dict[str, ModuleManifest] = field(default_factory=dict)


class SnapshotBuilder:
    """Reads a VersionSnapshot from Odoo source."""

    def build(self, base_path: Path, version: str) -> VersionSnapshot:
        """``base_path`` is the checkout of one Odoo version, such as /odoo/17.0."""
        snapshot = VersionSnapshot(version=version)
        for folder in _ADDONS_FOLDERS:
            addons_path = base_path / folder
            if addons_path.is_dir():
                self._read_addons(addons_path, snapshot)
        return snapshot

    def _read_addons(self, addons_path: Path, snapshot: VersionSnapshot) -> None:
        for addon in sorted(addons_path.iterdir()):
            if not any((addon / name).is_file() for name in ODOO_MANIFEST_NAMES):
                continue
            try:
                self._read_addon(addon, snapshot)
            except Exception:
                logger.debug("Failed to read %s", addon.name, exc_info=True)

    def _read_addon(self, addon: Path, snapshot: VersionSnapshot) -> None:
        module = addon.name
        manifest = parse_manifest(addon)
        snapshot.modules[module] = ModuleManifest(manifest.name or module, manifest.version, manifest.depends)

        for name, definition in parse_models_enriched(addon).items():
            model = snapshot.models.setdefault(name, ModelSnapshot(name=name))
            model.fields.update(definition.fields)
            model.methods.update(definition.method_defs)
            model.inherit_chain += [parent for parent in definition.inherit if parent not in model.inherit_chain]
            model.inherits_map.update(definition.inherits)
            defines_it = name not in definition.inherit
            model.source_modules.insert(0 if defines_it else len(model.source_modules), module)

        for view in parse_views(addon):
            if view.xml_id:
                full_id = view.xml_id if "." in view.xml_id else f"{module}.{view.xml_id}"
                snapshot.views[full_id] = view
