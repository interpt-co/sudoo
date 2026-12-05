"""CLI commands for the RAG subsystem."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

console = Console()
logger = logging.getLogger(__name__)


def index(
    version: Annotated[str, typer.Argument(help="Odoo version to index (e.g. 18.0) or 'all'")],
    source_path: Annotated[str | None, typer.Option("--source", help="Path to Odoo source root")] = None,
    cache_dir: Annotated[str | None, typer.Option("--cache", help="Snapshot cache directory")] = None,
) -> None:
    """Index an Odoo version (or all versions) into the RAG database."""
    try:
        from sudoo.rag.indexer import OdooRAGIndexer
    except ImportError:
        console.print("[red]RAG dependencies not installed. Run: pip install sudoo[rag][/red]")
        raise typer.Exit(1)

    from sudoo.config import get_config

    config = get_config()
    src = Path(source_path) if source_path else config.odoo_source_path
    cache = Path(cache_dir) if cache_dir else None
    indexer = OdooRAGIndexer()

    if version == "all":
        console.print(f"[bold]Indexing all versions from {src}...[/bold]")
        results = indexer.index_all_versions(src, cache_dir=cache)
        for v, stats in results.items():
            console.print(f"  {v}: {stats.num_chunks} chunks, {stats.num_modules} modules, {stats.num_models} models")
    else:
        version_path = src / version
        if not version_path.exists():
            console.print(f"[red]Version path not found: {version_path}[/red]")
            raise typer.Exit(1)
        console.print(f"[bold]Indexing {version} from {version_path}...[/bold]")
        stats = indexer.index_version(version_path, version, cache_dir=cache)
        console.print(f"Indexed {stats.num_chunks} chunks, {stats.num_modules} modules, {stats.num_models} models")


def query(
    text: Annotated[str, typer.Argument(help="Search query")],
    version: Annotated[str, typer.Option("-v", "--version", help="Odoo version to search")] = "18.0",
    limit: Annotated[int, typer.Option("-n", "--limit", help="Number of results")] = 10,
    module: Annotated[str | None, typer.Option("-m", "--module", help="Filter by module")] = None,
    chunk_type: Annotated[str | None, typer.Option("-t", "--type", help="Filter by chunk type")] = None,
) -> None:
    """Search the RAG database for Odoo code knowledge."""
    try:
        from sudoo.rag.embedder import OdooEmbedder
        from sudoo.rag.query import OdooRAGQuery
        from sudoo.rag.store import OdooRAGStore
    except ImportError:
        console.print("[red]RAG dependencies not installed. Run: pip install sudoo[rag][/red]")
        raise typer.Exit(1)

    store = OdooRAGStore()
    if not store.version_exists(version):
        console.print(f"[red]Version {version} not indexed. Run: sudoo rag index {version}[/red]")
        raise typer.Exit(1)

    embedder = OdooEmbedder()
    rag_query = OdooRAGQuery(store=store, embedder=embedder)
    chunk_types = [chunk_type] if chunk_type else None
    results = rag_query.search(text, version=version, limit=limit, module=module, chunk_types=chunk_types)

    if not results:
        console.print("[yellow]No results found.[/yellow]")
        return

    for i, r in enumerate(results, 1):
        console.print(f"\n[bold cyan]--- Result {i} (score: {r.score:.3f}) ---[/bold cyan]")
        console.print(
            f"[dim]{r.chunk.chunk_type} | {r.chunk.module} | {r.chunk.model or '-'} | {r.chunk.source_file}[/dim]"
        )
        console.print(r.chunk.content[:500])


def status() -> None:
    """Show RAG database status for all indexed versions."""
    try:
        from sudoo.rag.store import OdooRAGStore
    except ImportError:
        console.print("[red]RAG dependencies not installed. Run: pip install sudoo[rag][/red]")
        raise typer.Exit(1)

    store = OdooRAGStore()
    versions = store.list_versions()

    if not versions:
        console.print("[yellow]No versions indexed yet. Run: sudoo rag index <version>[/yellow]")
        return

    table = Table(title="RAG Database Status")
    table.add_column("Version")
    table.add_column("Chunks", justify="right")
    table.add_column("Modules", justify="right")
    table.add_column("Models", justify="right")

    for v in versions:
        stats = store.get_stats(v)
        table.add_row(v, str(stats.num_chunks), str(stats.num_modules), str(stats.num_models))

    console.print(table)


def rebuild(
    version: Annotated[str, typer.Argument(help="Odoo version to rebuild")],
    source_path: Annotated[str | None, typer.Option("--source", help="Path to Odoo source root")] = None,
) -> None:
    """Wipe and re-index a version."""
    try:
        from sudoo.rag.store import OdooRAGStore
    except ImportError:
        console.print("[red]RAG dependencies not installed. Run: pip install sudoo[rag][/red]")
        raise typer.Exit(1)

    store = OdooRAGStore()
    if store.version_exists(version):
        store.delete_version(version)
        console.print(f"[yellow]Deleted existing index for {version}[/yellow]")

    index(version, source_path=source_path)
