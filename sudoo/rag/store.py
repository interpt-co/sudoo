"""LanceDB-backed vector store for the Odoo RAG subsystem."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

try:
    import lancedb
    import pyarrow as pa

    SCHEMA = pa.schema(
        [
            pa.field("id", pa.string()),
            pa.field("version", pa.string()),
            pa.field("module", pa.string()),
            pa.field("model", pa.string()),
            pa.field("chunk_type", pa.string()),
            pa.field("source_file", pa.string()),
            pa.field("name", pa.string()),
            pa.field("content", pa.string()),
            pa.field("vector", pa.list_(pa.float32(), 768)),
        ]
    )
except ImportError:
    lancedb = None
    pa = None
    SCHEMA = None

from sudoo.rag.models import Chunk, IndexStats, SearchResult

TABLE_NAME = "chunks"
DEFAULT_BASE_PATH = Path.home() / ".cache" / "sudoo" / "rag"


class OdooRAGStore:
    """LanceDB-backed vector store with one database per Odoo version."""

    def __init__(self, base_path: Path = DEFAULT_BASE_PATH) -> None:
        if lancedb is None:
            raise ImportError("lancedb is required. `sudoo rag status` says how to install it.")
        self._base_path = Path(base_path)
        self._base_path.mkdir(parents=True, exist_ok=True)
        self._connections: dict[str, lancedb.DBConnection] = {}

    def _version_path(self, version: str) -> Path:
        """Return the filesystem path for a version's LanceDB directory."""
        return self._base_path / version

    def _get_db(self, version: str) -> lancedb.DBConnection:
        """Return a cached (or newly opened) LanceDB connection for a version."""
        if version not in self._connections:
            path = self._version_path(version)
            self._connections[version] = lancedb.connect(str(path))
        return self._connections[version]

    def version_exists(self, version: str) -> bool:
        """Return True if the version directory and chunks table both exist."""
        path = self._version_path(version)
        if not path.exists():
            return False
        db = self._get_db(version)
        return TABLE_NAME in db.list_tables().tables

    def create_version(self, version: str) -> None:
        """Create the LanceDB database and chunks table for a version if absent."""
        db = self._get_db(version)
        if TABLE_NAME not in db.list_tables().tables:
            db.create_table(TABLE_NAME, schema=SCHEMA)

    def delete_version(self, version: str) -> None:
        """Remove the version database from disk and evict its cached connection."""
        if version in self._connections:
            del self._connections[version]
        path = self._version_path(version)
        if path.exists():
            shutil.rmtree(path)

    def upsert_chunks(
        self,
        version: str,
        chunks: list[Chunk],
        vectors: list[list[float]],
    ) -> None:
        """Insert or replace chunks together with their embedding vectors."""
        db = self._get_db(version)
        table = db.open_table(TABLE_NAME)
        rows = []
        for chunk, vector in zip(chunks, vectors):
            rows.append(
                {
                    "id": chunk.id,
                    "version": chunk.version,
                    "module": chunk.module,
                    "model": chunk.model or "",
                    "chunk_type": chunk.chunk_type,
                    "source_file": chunk.source_file,
                    "name": chunk.name,
                    "content": chunk.content,
                    "vector": vector,
                }
            )
        table.add(rows)

    def search(
        self,
        version: str,
        query_vector: list[float],
        limit: int = 10,
        module: str | None = None,
        chunk_types: list[str] | None = None,
        model: str | None = None,
    ) -> list[SearchResult]:
        """Search for the nearest chunks to *query_vector* in the version index.

        Optional filters narrow results by module, chunk_type, or model name.
        Scores are computed as ``1.0 - _distance`` so higher is better.
        """
        db = self._get_db(version)
        table = db.open_table(TABLE_NAME)
        query = table.search(query_vector).limit(limit)

        def _sql_quote(value: str) -> str:
            return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"

        if module:
            query = query.where(f"module = {_sql_quote(module)}")
        if chunk_types:
            type_list = ", ".join(_sql_quote(t) for t in chunk_types)
            query = query.where(f"chunk_type IN ({type_list})")
        if model:
            query = query.where(f"model = {_sql_quote(model)}")
        rows = query.to_list()
        results = []
        for row in rows:
            chunk = Chunk(
                id=row["id"],
                version=row["version"],
                module=row["module"],
                model=row["model"] if row["model"] else None,
                chunk_type=row["chunk_type"],
                source_file=row["source_file"],
                name=row["name"],
                content=row["content"],
            )
            results.append(SearchResult(chunk=chunk, score=1.0 - row.get("_distance", 0.0)))
        return results

    def get_stats(self, version: str) -> IndexStats:
        """Return aggregate statistics for the given version index."""
        db = self._get_db(version)
        table = db.open_table(TABLE_NAME)
        arrow_table = table.to_arrow()
        num_chunks = arrow_table.num_rows
        modules = arrow_table.column("module").to_pylist()
        num_modules = len(set(modules))
        models = arrow_table.column("model").to_pylist()
        num_models = len({m for m in models if m})
        return IndexStats(
            version=version,
            num_chunks=num_chunks,
            num_modules=num_modules,
            num_models=num_models,
            last_indexed=datetime.now(timezone.utc).isoformat(),
        )

    def list_versions(self) -> list[str]:
        """Return a sorted list of all indexed version strings."""
        versions = []
        for path in self._base_path.iterdir():
            if path.is_dir():
                db = self._get_db(path.name)
                if TABLE_NAME in db.list_tables().tables:
                    versions.append(path.name)
        return sorted(versions)
