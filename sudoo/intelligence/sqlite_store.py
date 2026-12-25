"""Indexed SQLite storage for Odoo VersionSnapshots.

Replaces 100+ MB pretty-printed JSON snapshots (~1.5 GB RAM when loaded)
with compact indexed SQLite databases (~5x smaller on disk, ~15-20 MB RAM
for direct queries) while remaining 100% lossless with VersionSnapshot.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import asdict
from pathlib import Path

from sudoo.intelligence.module_parser import (
    ArchElement,
    ControllerDef,
    DataRecordDef,
    DecoratorDef,
    FieldDef,
    MethodDef,
    ParameterDef,
    RouteDef,
    ViewDef,
)
from sudoo.intelligence.snapshot import (
    ModelSnapshot,
    ModuleManifest,
    SnapshotStore,
    VersionSnapshot,
    _filter_dataclass_fields,
    _method_from_dict,
    _method_to_dict,
)
from sudoo.intelligence.upgrade_parser import MigrationReportEntry
from sudoo.intelligence.view_resolver import ViewResolver

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 3

_DDL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS modules (
    name TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    version TEXT NOT NULL,
    depends_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS models (
    name TEXT PRIMARY KEY,
    inherit_chain_json TEXT NOT NULL,
    inherits_map_json TEXT NOT NULL,
    source_modules_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fields (
    model_name TEXT NOT NULL,
    field_name TEXT NOT NULL,
    field_type TEXT NOT NULL,
    comodel_name TEXT,
    compute TEXT,
    related TEXT,
    store INTEGER,
    required INTEGER,
    readonly INTEGER,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (model_name, field_name)
);
CREATE INDEX IF NOT EXISTS idx_fields_field_name ON fields(field_name);
CREATE INDEX IF NOT EXISTS idx_fields_comodel ON fields(comodel_name);

CREATE TABLE IF NOT EXISTS methods (
    model_name TEXT NOT NULL,
    method_name TEXT NOT NULL,
    body_hash TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (model_name, method_name)
);
CREATE INDEX IF NOT EXISTS idx_methods_method_name ON methods(method_name);

CREATE TABLE IF NOT EXISTS views (
    xml_id TEXT PRIMARY KEY,
    model TEXT,
    inherit_id TEXT,
    view_type TEXT,
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_views_model ON views(model);
CREATE INDEX IF NOT EXISTS idx_views_inherit_id ON views(inherit_id);

CREATE TABLE IF NOT EXISTS controllers (
    class_name TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS data_records (
    xml_id TEXT PRIMARY KEY,
    model TEXT,
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_data_records_model ON data_records(model);

CREATE TABLE IF NOT EXISTS migration_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload_json TEXT NOT NULL
);
"""


def _compact_json(obj: object) -> str:
    return json.dumps(obj, default=str, separators=(",", ":"))


class SQLiteSnapshotStore:
    """Read, write, and directly query Odoo snapshots stored in SQLite."""

    def save(self, snapshot: VersionSnapshot, path: Path) -> None:
        """Persist a VersionSnapshot into an indexed SQLite database."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        if tmp_path.exists():
            tmp_path.unlink()

        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.executescript(_DDL)
            cur = conn.cursor()
            cur.executemany(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                [
                    ("schema_version", str(SCHEMA_VERSION)),
                    ("version", snapshot.version),
                    ("format_version", str(max(snapshot._format_version, 2))),
                ],
            )

            cur.executemany(
                "INSERT OR REPLACE INTO modules(name, display_name, version, depends_json) VALUES (?, ?, ?, ?)",
                [(mname, mm.name, mm.version, _compact_json(mm.depends)) for mname, mm in snapshot.modules.items()],
            )

            model_rows = []
            field_rows = []
            method_rows = []
            for mname, ms in snapshot.models.items():
                model_rows.append(
                    (
                        mname,
                        _compact_json(ms.inherit_chain),
                        _compact_json(ms.inherits_map),
                        _compact_json(ms.source_modules),
                    )
                )
                for fname, fdef in ms.fields.items():
                    fdict = asdict(fdef)
                    field_rows.append(
                        (
                            mname,
                            fname,
                            getattr(fdef, "field_type", "") or "",
                            getattr(fdef, "comodel_name", None),
                            getattr(fdef, "compute", None),
                            getattr(fdef, "related", None),
                            1 if getattr(fdef, "store", None) else 0,
                            1 if getattr(fdef, "required", None) else 0,
                            1 if getattr(fdef, "readonly", None) else 0,
                            _compact_json(fdict),
                        )
                    )
                for meth_name, mdef in ms.methods.items():
                    mdict = _method_to_dict(mdef)
                    msrc = (getattr(mdef, "source", "") or "").strip()
                    bhash = getattr(mdef, "body_hash", None) or (
                        __import__("hashlib").sha256(msrc.encode()).hexdigest()[:16] if msrc else None
                    )
                    method_rows.append(
                        (
                            mname,
                            meth_name,
                            bhash,
                            _compact_json(mdict),
                        )
                    )

            cur.executemany(
                "INSERT OR REPLACE INTO models(name, inherit_chain_json, inherits_map_json, source_modules_json) VALUES (?, ?, ?, ?)",
                model_rows,
            )
            cur.executemany(
                """INSERT OR REPLACE INTO fields(
                    model_name, field_name, field_type, comodel_name, compute, related,
                    store, required, readonly, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                field_rows,
            )
            cur.executemany(
                "INSERT OR REPLACE INTO methods(model_name, method_name, body_hash, payload_json) VALUES (?, ?, ?, ?)",
                method_rows,
            )

            cur.executemany(
                "INSERT OR REPLACE INTO views(xml_id, model, inherit_id, view_type, payload_json) VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        xml_id,
                        getattr(vd, "model", None),
                        getattr(vd, "inherit_id", None),
                        getattr(vd, "view_type", None),
                        _compact_json(asdict(vd)),
                    )
                    for xml_id, vd in snapshot.views.items()
                ],
            )

            cur.executemany(
                "INSERT OR REPLACE INTO controllers(class_name, payload_json) VALUES (?, ?)",
                [(cname, _compact_json(asdict(cd))) for cname, cd in snapshot.controllers.items()],
            )

            cur.executemany(
                "INSERT OR REPLACE INTO data_records(xml_id, model, payload_json) VALUES (?, ?, ?)",
                [
                    (xml_id, getattr(dr, "model", None), _compact_json(asdict(dr)))
                    for xml_id, dr in snapshot.data_records.items()
                ],
            )

            cur.executemany(
                "INSERT INTO migration_reports(payload_json) VALUES (?)",
                [(_compact_json(asdict(r)),) for r in snapshot.migration_reports],
            )

            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("PRAGMA journal_mode = DELETE")
        finally:
            conn.close()

        tmp_path.replace(path)
        logger.info(
            "Saved SQLite snapshot %s to %s (%d models, %d views)",
            snapshot.version,
            path,
            len(snapshot.models),
            len(snapshot.views),
        )

    def load(self, path: Path) -> VersionSnapshot:
        """Load a full VersionSnapshot from a SQLite snapshot database."""
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            version = meta.get("version", path.stem)
            snapshot = VersionSnapshot(version=version)
            snapshot._format_version = int(meta.get("format_version", "3"))

            for mname, display_name, mver, depends_json in conn.execute(
                "SELECT name, display_name, version, depends_json FROM modules"
            ):
                snapshot.modules[mname] = ModuleManifest(
                    name=display_name,
                    version=mver,
                    depends=json.loads(depends_json),
                )

            for mname, inh_json, inhs_json, src_json in conn.execute(
                "SELECT name, inherit_chain_json, inherits_map_json, source_modules_json FROM models"
            ):
                snapshot.models[mname] = ModelSnapshot(
                    name=mname,
                    inherit_chain=json.loads(inh_json),
                    inherits_map=json.loads(inhs_json),
                    source_modules=json.loads(src_json),
                )

            for mname, fname, payload_json in conn.execute("SELECT model_name, field_name, payload_json FROM fields"):
                ms = snapshot.models.get(mname)
                if ms is not None:
                    ms.fields[fname] = FieldDef(**_filter_dataclass_fields(FieldDef, json.loads(payload_json)))

            for mname, meth_name, payload_json in conn.execute(
                "SELECT model_name, method_name, payload_json FROM methods"
            ):
                ms = snapshot.models.get(mname)
                if ms is not None:
                    ms.methods[meth_name] = _method_from_dict(json.loads(payload_json))

            for xml_id, payload_json in conn.execute("SELECT xml_id, payload_json FROM views"):
                vdata = json.loads(payload_json)
                arch_elems_data = vdata.pop("arch_elements", [])
                arch_elements = [ArchElement(**ae) for ae in arch_elems_data]
                view = ViewDef(**_filter_dataclass_fields(ViewDef, vdata), arch_elements=arch_elements)
                if "." in xml_id and "." not in (view.xml_id or ""):
                    view.xml_id = xml_id
                snapshot.views[xml_id] = view

            for cname, payload_json in conn.execute("SELECT class_name, payload_json FROM controllers"):
                cdata = json.loads(payload_json)
                routes_data = cdata.pop("routes", {})
                routes = {}
                for rname, rdata in routes_data.items():
                    params = [
                        ParameterDef(**_filter_dataclass_fields(ParameterDef, p)) for p in rdata.pop("parameters", [])
                    ]
                    decs = [
                        DecoratorDef(**_filter_dataclass_fields(DecoratorDef, d)) for d in rdata.pop("decorators", [])
                    ]
                    routes[rname] = RouteDef(
                        **_filter_dataclass_fields(RouteDef, rdata), parameters=params, decorators=decs
                    )
                snapshot.controllers[cname] = ControllerDef(
                    **_filter_dataclass_fields(ControllerDef, cdata), routes=routes
                )

            for xml_id, payload_json in conn.execute("SELECT xml_id, payload_json FROM data_records"):
                drdata = json.loads(payload_json)
                snapshot.data_records[xml_id] = DataRecordDef(**_filter_dataclass_fields(DataRecordDef, drdata))

            for (payload_json,) in conn.execute("SELECT payload_json FROM migration_reports"):
                rdata = json.loads(payload_json)
                snapshot.migration_reports.append(
                    MigrationReportEntry(**_filter_dataclass_fields(MigrationReportEntry, rdata))
                )

            snapshot.view_resolver = ViewResolver(list(snapshot.views.values()), snapshot.version)
            return snapshot
        finally:
            conn.close()

    def get_model(
        self, path: Path, model_name: str, *, installed_modules: set[str] | None = None
    ) -> ModelSnapshot | None:
        """Fetch a single ModelSnapshot directly from SQLite (~1 ms, ~1 MB RAM)."""
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT inherit_chain_json, inherits_map_json, source_modules_json FROM models WHERE name = ?",
                (model_name,),
            ).fetchone()
            if row is None:
                return None
            inherit_chain = json.loads(row[0])
            inherits_map = json.loads(row[1])
            source_modules = json.loads(row[2])
            if installed_modules is not None:
                source_modules = [m for m in source_modules if m in installed_modules]
                if not source_modules:
                    return None

            fields: dict[str, FieldDef] = {}
            for fname, payload_json in conn.execute(
                "SELECT field_name, payload_json FROM fields WHERE model_name = ?",
                (model_name,),
            ):
                fields[fname] = FieldDef(**_filter_dataclass_fields(FieldDef, json.loads(payload_json)))

            methods: dict[str, MethodDef] = {}
            for meth_name, payload_json in conn.execute(
                "SELECT method_name, payload_json FROM methods WHERE model_name = ?",
                (model_name,),
            ):
                methods[meth_name] = _method_from_dict(json.loads(payload_json))

            return ModelSnapshot(
                name=model_name,
                fields=fields,
                methods=methods,
                inherit_chain=inherit_chain,
                inherits_map=inherits_map,
                source_modules=source_modules,
            )
        finally:
            conn.close()

    def search_models(self, path: Path, query: str, limit: int = 20) -> list[str]:
        """Indexed prefix/substring lookup for models without loading the snapshot."""
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            q = query.strip().lower()
            rows = conn.execute(
                """
                SELECT name FROM models
                WHERE lower(name) LIKE ?
                ORDER BY CASE WHEN lower(name) LIKE ? THEN 0 ELSE 1 END, name
                LIMIT ?
                """,
                (f"%{q}%", f"{q}%", limit),
            ).fetchall()
            return [r[0] for r in rows]
        finally:
            conn.close()

    def find_field_models(self, path: Path, field_name: str, limit: int = 50) -> list[tuple[str, str]]:
        """Return [(model_name, field_type)] defining field_name using the SQLite index."""
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT model_name, field_type FROM fields WHERE field_name = ? ORDER BY model_name LIMIT ?",
                (field_name, limit),
            ).fetchall()
            return [(r[0], r[1]) for r in rows]
        finally:
            conn.close()

    def stats(self, path: Path) -> dict[str, int | str]:
        """Return lightweight counts without loading rows into Python objects."""
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            return {
                "version": meta.get("version", path.stem),
                "schema_version": int(meta.get("schema_version", "3")),
                "models": conn.execute("SELECT COUNT(*) FROM models").fetchone()[0],
                "fields": conn.execute("SELECT COUNT(*) FROM fields").fetchone()[0],
                "methods": conn.execute("SELECT COUNT(*) FROM methods").fetchone()[0],
                "views": conn.execute("SELECT COUNT(*) FROM views").fetchone()[0],
                "modules": conn.execute("SELECT COUNT(*) FROM modules").fetchone()[0],
                "size_bytes": path.stat().st_size,
            }
        finally:
            conn.close()


def compile_json_to_sqlite(json_path: Path, sqlite_path: Path | None = None) -> Path:
    """Convert an existing JSON snapshot file into an indexed SQLite snapshot."""
    target = sqlite_path or json_path.with_suffix(".sqlite")
    snapshot = SnapshotStore().load(json_path)
    SQLiteSnapshotStore().save(snapshot, target)
    return target
