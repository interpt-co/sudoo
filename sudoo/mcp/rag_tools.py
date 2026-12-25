"""Search in the optional RAG index, which `sudoo rag index` builds. Needs the packages of sudoo[rag]."""

from __future__ import annotations

import functools
from typing import Any

from mcp.server.fastmcp import FastMCP

RAG_TOOL_NAMES: frozenset[str] = frozenset({"rag_search", "rag_status"})


@functools.cache
def _index() -> tuple[Any, Any]:
    from sudoo.rag.embedder import OdooEmbedder
    from sudoo.rag.query import OdooRAGQuery
    from sudoo.rag.store import OdooRAGStore

    store = OdooRAGStore()
    return store, OdooRAGQuery(store=store, embedder=OdooEmbedder())


def rag_search(
    query: str, version: str, chunk_types: str = "", module: str = "", model: str = "", limit: int = 10
) -> str:
    """Search the local RAG index for Odoo code by meaning, with a question in normal words.

    Args:
        query: Question in normal words (e.g. "how does invoice posting work").
        version: Odoo version to search (e.g. "18.0").
        chunk_types: Comma-separated filter (model_snapshot, field_detail, method_source, method_summary, type_info, view_structure, module_manifest, version_diff, raw_code).
        module: Only this module (e.g. "account").
        model: Only this model (e.g. "account.move").
        limit: Max results (default 10).
    """
    store, engine = _index()
    version = f"{version.strip()}.0" if version.strip().isdigit() else version.strip()
    if not store.version_exists(version):
        return f"Version {version} not indexed. Available: {', '.join(store.list_versions()) or 'none'}"
    types = [kind.strip() for kind in chunk_types.split(",") if kind.strip()] or None
    results = engine.search(query, version, limit=limit, module=module or None, chunk_types=types, model=model or None)
    parts = [
        f"### Result {number} (score: {result.score:.3f})\n"
        f"**Type:** {result.chunk.chunk_type} | **Module:** {result.chunk.module} | "
        f"**Model:** {result.chunk.model or '-'} | **File:** {result.chunk.source_file}\n\n"
        f"{result.chunk.content}\n"
        for number, result in enumerate(results, 1)
    ]
    return "\n---\n".join(parts) or "No results found."


def rag_status() -> str:
    """Show which Odoo versions are in the RAG index and how much of them."""
    store, _ = _index()
    versions = store.list_versions()
    if not versions:
        return "No versions indexed. `sudoo rag index <version>` builds the index."
    lines = ["| Version | Chunks | Modules | Models |", "|---------|--------|---------|--------|"]
    for version in versions:
        stats = store.get_stats(version)
        lines.append(f"| {version} | {stats.num_chunks} | {stats.num_modules} | {stats.num_models} |")
    return "\n".join(lines)


def register_rag_tools(server: FastMCP) -> None:
    for tool in (rag_search, rag_status):
        server.tool()(tool)
