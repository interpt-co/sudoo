"""Version snapshot: complete parsed state of an Odoo version.

A snapshot captures the full model, view, controller, and data record state
of an Odoo source tree. Snapshots can be serialized for caching and diffed
on demand between any two versions.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from sudoo.intelligence.module_parser import (
    ControllerDef,
    DataRecordDef,
    FieldDef,
    MethodDef,
    ViewDef,
    parse_controllers,
    parse_data_records,
    parse_manifest,
    parse_models_enriched,
    parse_views,
)
from sudoo.intelligence.upgrade_parser import MigrationReportEntry
from sudoo.intelligence.view_resolver import ViewResolver
from sudoo.utils.paths import ODOO_MANIFEST_NAMES

logger = logging.getLogger(__name__)


@dataclass
class ModuleManifest:
    """Minimal manifest data for module-level tracking."""

    name: str
    version: str
    depends: list[str] = field(default_factory=list)


@dataclass
class ModelSnapshot:
    """Complete model state aggregated from all modules."""

    name: str
    fields: dict[str, FieldDef] = field(default_factory=dict)
    methods: dict[str, MethodDef] = field(default_factory=dict)
    inherit_chain: list[str] = field(default_factory=list)
    inherits_map: dict[str, str] = field(default_factory=dict)
    source_modules: list[str] = field(default_factory=list)


@dataclass
class VersionSnapshot:
    """Complete parsed state of an Odoo version."""

    version: str
    models: dict[str, ModelSnapshot] = field(default_factory=dict)
    views: dict[str, ViewDef] = field(default_factory=dict)  # keyed by xml_id
    controllers: dict[str, ControllerDef] = field(default_factory=dict)  # keyed by class name
    data_records: dict[str, DataRecordDef] = field(default_factory=dict)  # keyed by xml_id
    modules: dict[str, ModuleManifest] = field(default_factory=dict)  # module name -> manifest
    migration_reports: list[MigrationReportEntry] = field(default_factory=list)
    view_resolver: ViewResolver | None = None  # not serialized
    _format_version: int = field(default=1, repr=False)

    def get_model(self, name: str) -> ModelSnapshot | None:
        return self.models.get(name)


class SnapshotBuilder:
    """Build a VersionSnapshot from Odoo source."""

    def build(self, base_path: Path, version: str) -> VersionSnapshot:
        """Scan addons and build complete snapshot.

        base_path should be the root of an Odoo version checkout (e.g., /odoo/17.0/).
        """
        snapshot = VersionSnapshot(version=version)
        all_views: list[ViewDef] = []

        # Scan all standard addons paths:
        # - addons/ (legacy layout)
        # - odoo/addons/ (community addons)
        # - odoo/odoo/addons/ (base module and core test modules)
        # - enterprise/ (enterprise addons, if present)
        # - industry/ (industry vertical modules, if present)
        # - design-themes/ (website themes, if present)
        for subdir in [
            "addons",
            "odoo/addons",
            "odoo/odoo/addons",
            "enterprise",
            "industry",
            "design-themes",
        ]:
            addons_path = base_path / subdir
            if addons_path.is_dir():
                self._scan_addons(addons_path, snapshot, all_views)

        # Build view resolver from all collected views
        snapshot.view_resolver = ViewResolver(all_views, version)

        return snapshot

    def build_from_addons(self, addons_path: Path, version: str) -> VersionSnapshot:
        """Build snapshot from a single addons directory."""
        snapshot = VersionSnapshot(version=version)
        all_views: list[ViewDef] = []

        if addons_path.is_dir():
            self._scan_addons(addons_path, snapshot, all_views)

        snapshot.view_resolver = ViewResolver(all_views, version)
        return snapshot

    def _scan_addons(
        self,
        addons_path: Path,
        snapshot: VersionSnapshot,
        all_views: list[ViewDef],
    ) -> None:
        """Scan an addons directory and populate the snapshot."""
        if not addons_path.is_dir():
            return

        for addon_dir in sorted(addons_path.iterdir()):
            if not addon_dir.is_dir() or addon_dir.name.startswith("."):
                continue
            has_manifest = any((addon_dir / m).is_file() for m in ODOO_MANIFEST_NAMES)
            if not has_manifest:
                continue

            try:
                self._scan_addon(addon_dir, snapshot, all_views)
            except Exception:
                logger.debug("Failed to scan addon %s", addon_dir.name, exc_info=True)

    def _scan_addon(
        self,
        addon_path: Path,
        snapshot: VersionSnapshot,
        all_views: list[ViewDef],
    ) -> None:
        """Parse a single addon and merge into the snapshot."""
        module_name = addon_path.name

        # Manifest
        try:
            manifest = parse_manifest(addon_path)
            snapshot.modules[module_name] = ModuleManifest(
                name=manifest.name or module_name,
                version=manifest.version,
                depends=manifest.depends,
            )
        except Exception:
            logger.debug("No manifest for %s", module_name)
            return

        # Models (enriched)
        models = parse_models_enriched(addon_path)
        for model_name, model_def in models.items():
            if model_name not in snapshot.models:
                snapshot.models[model_name] = ModelSnapshot(name=model_name)

            ms = snapshot.models[model_name]
            ms.fields.update(model_def.fields)
            # Merge method_defs (enriched)
            ms.methods.update(model_def.method_defs)
            if model_def.inherit:
                for inh in model_def.inherit:
                    if inh not in ms.inherit_chain:
                        ms.inherit_chain.append(inh)
            if model_def.inherits:
                ms.inherits_map.update(model_def.inherits)
            if module_name not in ms.source_modules:
                ms.source_modules.append(module_name)

        # Views
        views = parse_views(addon_path)
        for view_def in views:
            if view_def.xml_id:
                # Prefix with module name if not already qualified
                qualified_id = view_def.xml_id
                if "." not in qualified_id:
                    qualified_id = f"{module_name}.{qualified_id}"
                snapshot.views[qualified_id] = view_def
                all_views.append(view_def)

        # Controllers
        controllers = parse_controllers(addon_path)
        for ctrl_name, ctrl_def in controllers.items():
            snapshot.controllers[ctrl_name] = ctrl_def

        # Data records
        data_records = parse_data_records(addon_path)
        for record in data_records:
            if record.xml_id:
                qualified_id = record.xml_id
                if "." not in qualified_id:
                    qualified_id = f"{module_name}.{qualified_id}"
                snapshot.data_records[qualified_id] = record


class SnapshotStore:
    """Serialize/deserialize snapshots for caching."""

    def save(self, snapshot: VersionSnapshot, path: Path) -> None:
        """Save snapshot to disk as JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)

        data = {
            "format_version": 2,
            "version": snapshot.version,
            "models": {},
            "views": {},
            "controllers": {},
            "data_records": {},
            "modules": {},
            "migration_reports": [asdict(r) for r in snapshot.migration_reports],
        }

        # Models
        for name, ms in snapshot.models.items():
            data["models"][name] = {
                "name": ms.name,
                "fields": {k: asdict(v) for k, v in ms.fields.items()},
                "methods": {k: _method_to_dict(v) for k, v in ms.methods.items()},
                "inherit_chain": ms.inherit_chain,
                "inherits_map": ms.inherits_map,
                "source_modules": ms.source_modules,
            }

        # Views
        for xml_id, vd in snapshot.views.items():
            data["views"][xml_id] = asdict(vd)

        # Controllers
        for name, cd in snapshot.controllers.items():
            data["controllers"][name] = asdict(cd)

        # Data records
        for xml_id, dr in snapshot.data_records.items():
            data["data_records"][xml_id] = asdict(dr)

        # Modules
        for name, mm in snapshot.modules.items():
            data["modules"][name] = asdict(mm)

        path.write_text(json.dumps(data, default=str, indent=2))

    def load(self, path: Path) -> VersionSnapshot:
        """Load snapshot from disk.

        Supports both v1 (field_layers/method_layers) and v2 (fields/methods) formats.
        """
        data = json.loads(path.read_text())

        format_version = data.get("format_version", 1)
        snapshot = VersionSnapshot(version=data.get("version", ""))
        snapshot._format_version = format_version

        # Models
        models_data = data.get("models", {})
        for name, md in models_data.items():
            fields: dict[str, FieldDef] = {}
            methods: dict[str, MethodDef] = {}

            if "field_layers" in md:
                # v1 format: merge layers in order (later overrides earlier)
                for _module, layer_fields in md["field_layers"].items():
                    for fname, fdata in layer_fields.items():
                        fields[fname] = FieldDef(**_filter_dataclass_fields(FieldDef, fdata))
            else:
                # v2 format: flat fields dict
                for fname, fdata in md.get("fields", {}).items():
                    fields[fname] = FieldDef(**_filter_dataclass_fields(FieldDef, fdata))

            if "method_layers" in md:
                # v1 format: merge layers in order (later overrides earlier)
                for _module, layer_methods in md["method_layers"].items():
                    for mname, mdata in layer_methods.items():
                        methods[mname] = _method_from_dict(mdata)
            else:
                # v2 format: flat methods dict
                for mname, mdata in md.get("methods", {}).items():
                    methods[mname] = _method_from_dict(mdata)

            snapshot.models[name] = ModelSnapshot(
                name=md.get("name", name),
                fields=fields,
                methods=methods,
                inherit_chain=md.get("inherit_chain", []),
                inherits_map=md.get("inherits_map", {}),
                source_modules=md.get("source_modules", []),
            )

        # Post-load validation
        if models_data:
            zero_field_models = [n for n, ms in snapshot.models.items() if len(ms.fields) == 0]
            total = len(snapshot.models)
            if zero_field_models:
                logger.warning(
                    "Snapshot %s: %d/%d models with 0 fields: %s",
                    snapshot.version,
                    len(zero_field_models),
                    total,
                    ", ".join(zero_field_models[:10]),
                )
            if len(zero_field_models) > total * 0.5:
                raise ValueError(
                    f"Snapshot {snapshot.version} appears corrupt: {len(zero_field_models)}/{total} models have 0 fields. "
                    f"This may indicate a v1 format was not decoded correctly."
                )
            logger.info(
                "Snapshot %s loaded: %d models, %d views (format_version=%s)",
                snapshot.version,
                total,
                len(data.get("views", {})),
                format_version,
            )

        # Views
        for xml_id, vdata in data.get("views", {}).items():
            # Remove arch_elements since they contain nested dataclasses
            arch_elems_data = vdata.pop("arch_elements", [])
            from sudoo.intelligence.module_parser import ArchElement

            arch_elements = [ArchElement(**ae) for ae in arch_elems_data]
            view = ViewDef(**vdata, arch_elements=arch_elements)
            # Normalize: if the dict key is module-prefixed but ViewDef.xml_id is bare, fix it
            if "." in xml_id and "." not in (view.xml_id or ""):
                view.xml_id = xml_id
            snapshot.views[xml_id] = view

        # Controllers
        for name, cdata in data.get("controllers", {}).items():
            routes_data = cdata.pop("routes", {})
            from sudoo.intelligence.module_parser import DecoratorDef, ParameterDef, RouteDef

            routes = {}
            for rname, rdata in routes_data.items():
                params_data = rdata.pop("parameters", [])
                decs_data = rdata.pop("decorators", [])
                params = [ParameterDef(**p) for p in params_data]
                decs = [DecoratorDef(**d) for d in decs_data]
                routes[rname] = RouteDef(**rdata, parameters=params, decorators=decs)
            snapshot.controllers[name] = ControllerDef(**cdata, routes=routes)

        # Data records
        for xml_id, drdata in data.get("data_records", {}).items():
            snapshot.data_records[xml_id] = DataRecordDef(**drdata)

        # Modules
        for name, mmdata in data.get("modules", {}).items():
            snapshot.modules[name] = ModuleManifest(**mmdata)

        # Migration reports
        for rdata in data.get("migration_reports", []):
            snapshot.migration_reports.append(MigrationReportEntry(**rdata))

        # Rebuild view resolver
        snapshot.view_resolver = ViewResolver(list(snapshot.views.values()), snapshot.version)

        return snapshot


def _method_to_dict(method: MethodDef) -> dict:
    """Convert MethodDef to a JSON-serializable dict."""
    d = asdict(method)
    return d


def _filter_dataclass_fields(cls, data: dict) -> dict:
    """Return only the keys in data that are valid fields of the dataclass cls.

    This is needed for backward-compat loading of v1 snapshots that may contain
    extra keys (e.g. 'deprecated', 'deprecated_message', 'docstring', 'help',
    'comment') that were removed from the current dataclass definitions.
    """
    import dataclasses

    known = {f.name for f in dataclasses.fields(cls)}
    return {k: v for k, v in data.items() if k in known}


def _method_from_dict(data: dict) -> MethodDef:
    """Reconstruct MethodDef from a dict."""
    from sudoo.intelligence.module_parser import DecoratorDef, ParameterDef

    params_raw = data.pop("parameters", [])
    decs_raw = data.pop("decorators", [])
    params = [ParameterDef(**_filter_dataclass_fields(ParameterDef, p)) for p in params_raw]
    decs = [DecoratorDef(**_filter_dataclass_fields(DecoratorDef, d)) for d in decs_raw]
    filtered = _filter_dataclass_fields(MethodDef, data)
    return MethodDef(**filtered, parameters=params, decorators=decs)
