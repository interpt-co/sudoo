"""Snapshot management commands — build and inspect pre-built version snapshots."""

from pathlib import Path
from typing import Annotated

import typer

from sudoo.utils.terminal import console, error, info, success, warning


def build(
    version: Annotated[str, typer.Argument(help="Odoo version to snapshot (e.g. '19.0')")],
    source: Annotated[str, typer.Option("--source", "-s", help="Path to Odoo source root")] = "",
    output: Annotated[str, typer.Option("--output", "-o", help="Output directory")] = ".cache/snapshots",
    upgrade_path: Annotated[str, typer.Option("--upgrade-path", "-u", help="Path to upgrade scripts root")] = "",
) -> None:
    """Build a version snapshot from Odoo source."""
    from sudoo.config import get_config
    from sudoo.intelligence.snapshot import SnapshotBuilder, SnapshotStore

    source_path = Path(source) if source else get_config().odoo_source_path
    if not source_path or not source_path.is_dir():
        error(f"Odoo source not found at: {source_path}")
        raise typer.Exit(1)

    version_path = source_path / version
    if not version_path.is_dir():
        error(f"Version directory not found: {version_path}")
        available = [d.name for d in source_path.iterdir() if d.is_dir() and d.name[0].isdigit()]
        if available:
            info(f"Available: {', '.join(sorted(available))}")
        raise typer.Exit(1)

    up_path = Path(upgrade_path) if upgrade_path else None
    if up_path and not up_path.is_dir():
        error(f"Upgrade path not found: {up_path}")
        raise typer.Exit(1)

    output_dir = Path(output)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"{version}.json"

    info(f"Building snapshot for {version} from {version_path}...")
    if up_path:
        info(f"Including migration reports from {up_path}")

    builder = SnapshotBuilder()
    snapshot = builder.build(version_path, version, upgrade_path=up_path)

    store = SnapshotStore()
    store.save(snapshot, output_file)

    size_mb = output_file.stat().st_size / (1024 * 1024)
    reports_msg = f", Migration Reports: {len(snapshot.migration_reports)}" if snapshot.migration_reports else ""
    success(
        f"Snapshot saved: {output_file} ({size_mb:.1f} MB)\n"
        f"  Models: {len(snapshot.models)}, Views: {len(snapshot.views)}, "
        f"Modules: {len(snapshot.modules)}{reports_msg}"
    )


def build_all(
    source: Annotated[str, typer.Option("--source", "-s", help="Path to Odoo source root")] = "",
    output: Annotated[str, typer.Option("--output", "-o", help="Output directory")] = ".cache/snapshots",
    upgrade_path: Annotated[str, typer.Option("--upgrade-path", "-u", help="Path to upgrade scripts root")] = "",
) -> None:
    """Build snapshots for all found versions."""
    from sudoo.config import get_config
    from sudoo.intelligence.snapshot import SnapshotBuilder, SnapshotStore

    source_path = Path(source) if source else get_config().odoo_source_path
    if not source_path or not source_path.is_dir():
        error(f"Odoo source not found at: {source_path}")
        raise typer.Exit(1)

    up_path = Path(upgrade_path) if upgrade_path else None
    if up_path and not up_path.is_dir():
        error(f"Upgrade path not found: {up_path}")
        raise typer.Exit(1)

    output_dir = Path(output)
    output_dir.mkdir(parents=True, exist_ok=True)

    versions = sorted(d.name for d in source_path.iterdir() if d.is_dir() and d.name[0].isdigit() and "." in d.name)

    if not versions:
        error(f"No version directories found in {source_path}")
        raise typer.Exit(1)

    if up_path:
        info(f"Including migration reports from {up_path}")

    builder = SnapshotBuilder()
    store = SnapshotStore()

    for version in versions:
        version_path = source_path / version
        info(f"Building snapshot for {version}...")
        try:
            snapshot = builder.build(version_path, version, upgrade_path=up_path)
            output_file = output_dir / f"{version}.json"
            store.save(snapshot, output_file)
            size_mb = output_file.stat().st_size / (1024 * 1024)
            reports_msg = f", {len(snapshot.migration_reports)} reports" if snapshot.migration_reports else ""
            success(
                f"  {version}: {len(snapshot.models)} models, "
                f"{len(snapshot.views)} views ({size_mb:.1f} MB){reports_msg}"
            )
        except Exception as e:
            error(f"  {version}: failed — {e}")

    success(f"Built {len(versions)} snapshots in {output_dir}")


def info_cmd(
    path: Annotated[str, typer.Argument(help="Path to a snapshot JSON file")],
) -> None:
    """Show info about a snapshot file."""
    from sudoo.intelligence.snapshot import SnapshotStore

    snapshot_path = Path(path)
    if not snapshot_path.is_file():
        error(f"Snapshot file not found: {snapshot_path}")
        raise typer.Exit(1)

    store = SnapshotStore()
    try:
        snapshot = store.load(snapshot_path)
    except Exception as e:
        error(f"Failed to load snapshot: {e}")
        raise typer.Exit(1)

    size_mb = snapshot_path.stat().st_size / (1024 * 1024)

    console.print(f"[bold]Snapshot: {snapshot.version}[/bold]")
    console.print(f"  File: {snapshot_path} ({size_mb:.1f} MB)")
    console.print(f"  Models: {len(snapshot.models)}")
    console.print(f"  Views: {len(snapshot.views)}")
    console.print(f"  Controllers: {len(snapshot.controllers)}")
    console.print(f"  Data Records: {len(snapshot.data_records)}")
    console.print(f"  Modules: {len(snapshot.modules)}")


def build_v4(
    versions: Annotated[list[str], typer.Argument(help="Odoo version(s) to index (e.g. 18.0 19.0 20.0)")],
    source: Annotated[str, typer.Option("--source", "-s", help="Path to Odoo source root")] = "",
    output: Annotated[
        str, typer.Option("--output", "-o", help="Output directory for SQLite v4 files")
    ] = ".cache/snapshots_v4",
    upgrade_util: Annotated[str, typer.Option("--upgrade-util", help="Optional path to upgrade-util/src")] = "",
    community_only: Annotated[
        bool,
        typer.Option("--community-only", help="Index only LGPL-3 Odoo Community addons (skip enterprise/industry)"),
    ] = False,
) -> None:
    """Build full-stack direct-query SQLite v4 snapshots (models, views, RNG, OWL/JS, security, routes, FTS5)."""
    from sudoo.config import get_config
    from sudoo.intelligence.v4_indexer import build_v4_snapshot

    source_path = Path(source).expanduser() if source else get_config().odoo_source_path
    if not source_path or not source_path.is_dir():
        error(f"Odoo source not found at: {source_path}")
        raise typer.Exit(1)

    uu_path = None
    if not community_only:
        cand_uu = Path(upgrade_util).expanduser() if upgrade_util else (source_path.parent / "upgrade-util" / "src")
        if cand_uu.is_dir():
            uu_path = cand_uu

    output_dir = Path(output).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    edition_label = "Community-only" if community_only else "full"
    for v in versions:
        vdir = source_path / v
        if not vdir.is_dir():
            error(f"Version directory not found: {vdir}")
            continue
        out_file = output_dir / f"{v}.sqlite"
        info(f"Building {edition_label} SQLite v4 snapshot for Odoo {v} from {vdir}...")
        stats = build_v4_snapshot(vdir, v, out_file, upgrade_util_dir=uu_path, community_only=community_only)
        size_mb = out_file.stat().st_size / (1024 * 1024)
        success(
            f"  {v}.sqlite ({size_mb:.1f} MB in {stats['elapsed_s']}s): "
            f"{stats['models']} models, {stats['views']} views, {stats['js_components']} OWL/JS, "
            f"{stats['security_access']} ACLs, {stats['routes']} routes, {stats['rng_schemas']} RNG schemas"
        )


def pull(
    versions: Annotated[
        list[str] | None,
        typer.Argument(help="Odoo version(s) to download (e.g. 18.0 19.0 20.0). Omit with --all."),
    ] = None,
    all_versions: Annotated[bool, typer.Option("--all", help="Download all published Community versions")] = False,
    output: Annotated[
        str,
        typer.Option("--output", "-o", help="Target snapshot cache directory (default: ~/.cache/sudoo/snapshots_v4)"),
    ] = "",
    force: Annotated[bool, typer.Option("--force", "-f", help="Re-download even if file already exists")] = False,
    base_url: Annotated[str, typer.Option("--base-url", help="Override release download base URL")] = "",
    require_current: Annotated[
        bool,
        typer.Option("--require-current", help="Fail when only older data is available (for building an image)"),
    ] = False,
) -> None:
    """Download pre-built Community SQLite v4 snapshots from GitHub Releases."""
    import os

    from sudoo.intelligence.snapshot_downloader import (
        PUBLISHED_COMMUNITY_VERSIONS,
        download_v4_snapshot,
    )
    from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4SnapshotDB

    targets = list(PUBLISHED_COMMUNITY_VERSIONS) if all_versions else (list(versions) if versions else ["18.0", "19.0"])
    if output:
        cache_dir = Path(output).expanduser()
    elif os.environ.get("SUDOO_CACHE_DIR"):
        cache_dir = Path(os.environ["SUDOO_CACHE_DIR"]).expanduser()
    else:
        xdg = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        cache_dir = xdg / "sudoo" / "snapshots_v4"

    for v in targets:
        info(f"Pulling Odoo {v} Community SQLite v4 snapshot -> {cache_dir}...")
        try:
            path = download_v4_snapshot(v, cache_dir, base_url=base_url or None, force=force)
            size_mb = path.stat().st_size / (1024 * 1024)
            db = V4SnapshotDB(path)
            db.close()
        except Exception as exc:  # noqa: BLE001
            error(f"  Failed for Odoo {v}: {exc}")
            raise typer.Exit(1)
        if db.data_revision >= V4_DATA_REVISION:
            success(f"  {path.name} ready ({size_mb:.1f} MB)")
            continue
        reason = (
            "The current data is not published yet or not reachable."
            if db.is_community
            else f"A download does not replace data built with Enterprise, so build it again: {db.update_command}."
        )
        message = f"  {path.name} ({size_mb:.1f} MB) has older data. {reason}"
        if require_current:
            error(message)
            raise typer.Exit(1)
        warning(f"{message} It works, but some answers about views are less exact.")
