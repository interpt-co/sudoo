"""Indexer orchestrating the snapshot → chunk → embed → store pipeline."""

from __future__ import annotations

import logging
from pathlib import Path

from sudoo.intelligence.snapshot import SnapshotBuilder, SnapshotStore, VersionSnapshot
from sudoo.rag.chunker import OdooChunker
from sudoo.rag.embedder import OdooEmbedder
from sudoo.rag.models import IndexStats
from sudoo.rag.store import DEFAULT_BASE_PATH, OdooRAGStore

logger = logging.getLogger(__name__)

EMBED_BATCH_SIZE = 64


class OdooRAGIndexer:
    def __init__(
        self,
        rag_base_path: Path = DEFAULT_BASE_PATH,
        embedder: OdooEmbedder | None = None,
    ):
        self._store = OdooRAGStore(base_path=rag_base_path)
        self._embedder = embedder or OdooEmbedder()

    def index_version(
        self,
        source_path: Path,
        version: str,
        cache_dir: Path | None = None,
    ) -> IndexStats:
        """Index an Odoo version from source. Uses snapshot cache if available."""
        logger.info("Indexing version %s from %s", version, source_path)

        # Try loading cached snapshot, build if not found
        snapshot = None
        if cache_dir:
            store = SnapshotStore()
            cache_file = cache_dir / f"{version}.json"
            if cache_file.exists():
                logger.info("Loading cached snapshot from %s", cache_file)
                snapshot = store.load(cache_file)

        if snapshot is None:
            logger.info("Building snapshot from source at %s", source_path)
            builder = SnapshotBuilder()
            snapshot = builder.build(source_path, version)

        return self.index_snapshot(snapshot, version)

    def index_snapshot(self, snapshot: VersionSnapshot, version: str) -> IndexStats:
        """Index a pre-built VersionSnapshot."""
        logger.info("Chunking version %s...", version)
        chunker = OdooChunker(version=version)
        chunks = chunker.chunk_version_snapshot(snapshot)
        logger.info("Generated %d chunks", len(chunks))

        if not chunks:
            logger.warning("No chunks generated for version %s", version)
            return IndexStats(version=version, num_chunks=0, num_modules=0, num_models=0, last_indexed="")

        # Embed in batches
        logger.info("Embedding %d chunks...", len(chunks))
        all_vectors: list[list[float]] = []
        contents = [c.content for c in chunks]
        for i in range(0, len(contents), EMBED_BATCH_SIZE):
            batch = contents[i : i + EMBED_BATCH_SIZE]
            vectors = self._embedder.embed(batch)
            all_vectors.extend(vectors)
            if (i + EMBED_BATCH_SIZE) % (EMBED_BATCH_SIZE * 10) == 0:
                logger.info("  Embedded %d/%d", min(i + EMBED_BATCH_SIZE, len(contents)), len(contents))

        # Store
        logger.info("Storing in LanceDB...")
        if self._store.version_exists(version):
            self._store.delete_version(version)
        self._store.create_version(version)
        self._store.upsert_chunks(version, chunks, all_vectors)

        stats = self._store.get_stats(version)
        logger.info("Indexed %d chunks, %d modules, %d models", stats.num_chunks, stats.num_modules, stats.num_models)
        return stats

    def index_all_versions(
        self,
        odoo_source_root: Path,
        cache_dir: Path | None = None,
    ) -> dict[str, IndexStats]:
        """Index all Odoo versions found in the source root directory."""
        results = {}
        for version_dir in sorted(odoo_source_root.iterdir()):
            if version_dir.is_dir() and (version_dir.name[0].isdigit() or version_dir.name == "master"):
                try:
                    stats = self.index_version(version_dir, version_dir.name, cache_dir)
                    results[version_dir.name] = stats
                except Exception:
                    logger.exception("Failed to index %s", version_dir.name)
        return results
