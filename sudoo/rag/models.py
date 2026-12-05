"""Core dataclasses for the Sudoo RAG subsystem."""

from __future__ import annotations

from dataclasses import dataclass

CHUNK_TYPES = [
    "model_snapshot",
    "field_detail",
    "method_source",
    "method_summary",
    "call_graph",
    "data_flow",
    "type_info",
    "view_structure",
    "module_manifest",
    "version_diff",
    "raw_code",
]


def _generate_chunk_id(module: str, model: str | None, chunk_type: str, name: str) -> str:
    """Generate a deterministic chunk ID from its identifying attributes."""
    parts = [module]
    if model:
        parts.append(model.replace(".", "_"))
    parts.append(chunk_type)
    parts.append(name.replace(".", "_"))
    return "__".join(parts)


@dataclass
class Chunk:
    """A single unit of indexed knowledge extracted from an Odoo module."""

    version: str
    module: str
    model: str | None
    chunk_type: str
    source_file: str
    name: str
    content: str
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = _generate_chunk_id(self.module, self.model, self.chunk_type, self.name)


@dataclass
class SearchResult:
    """A chunk returned by a similarity search, paired with its relevance score."""

    chunk: Chunk
    score: float


@dataclass
class IndexStats:
    """Summary statistics for a versioned RAG index."""

    version: str
    num_chunks: int
    num_modules: int
    num_models: int
    last_indexed: str
