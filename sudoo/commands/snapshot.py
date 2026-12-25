"""Commands for the data of an Odoo version (a snapshot): build it, download it, look at it."""

from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape

from sudoo.exceptions import SnapshotError
from sudoo.utils.local_data import snapshot_folder, source_folder, sudoo_command, version_folders
from sudoo.utils.terminal import console, error, info, success, warning


def _source_of(version: str, source: Path) -> Path:
    folder = source / version
    if (folder / "odoo" / "addons").is_dir():
        return folder
    raise SnapshotError(
        f"There is no source of Odoo {version} in {source}: the folder {folder / 'odoo' / 'addons'} is missing. "
        f"Put Odoo into {folder / 'odoo'} and, with a licence, Enterprise into {folder / 'enterprise'}. "
        f"Versions in {source}: {', '.join(version_folders(source)) or 'none'}."
    )


def build_v4(
    versions: Annotated[list[str], typer.Argument(help="Odoo version(s) to index (e.g. 18.0 19.0 20.0)")],
    source: Annotated[
        str,
        typer.Option("--source", "-s", help="Folder with one folder per Odoo version (default: ODOO_SOURCE_PATH)"),
    ] = "",
    output: Annotated[
        str,
        typer.Option("--output", "-o", help="Folder for the data (default: the one that the server reads)"),
    ] = "",
    upgrade_util: Annotated[str, typer.Option("--upgrade-util", help="Optional path to upgrade-util/src")] = "",
    community_only: Annotated[
        bool,
        typer.Option("--community-only", help="Index only LGPL-3 Odoo Community addons (skip enterprise/industry)"),
    ] = False,
) -> None:
    """Build full-stack direct-query SQLite v4 snapshots (models, views, RNG, OWL/JS, security, routes, FTS5)."""
    from sudoo.intelligence.v4_indexer import build_v4_snapshot

    source_path = Path(source).expanduser() if source else source_folder()
    if source_path is None:
        raise SnapshotError(
            "There is no folder with the Odoo source. Name it with --source or ODOO_SOURCE_PATH. It has one folder "
            "per version, for example 19.0/odoo and, with a licence, 19.0/enterprise."
        )
    folders = {version: _source_of(version, source_path) for version in versions}

    uu_path = None
    if not community_only:
        cand_uu = Path(upgrade_util).expanduser() if upgrade_util else (source_path.parent / "upgrade-util" / "src")
        if cand_uu.is_dir():
            uu_path = cand_uu

    output_dir = Path(output).expanduser() if output else snapshot_folder()
    edition_label = "Community-only" if community_only else "full"
    for v, vdir in folders.items():
        out_file = output_dir / f"{v}.sqlite"
        info(f"Building {edition_label} SQLite v4 snapshot for Odoo {v} from {vdir}...")
        stats = build_v4_snapshot(vdir, v, out_file, upgrade_util_dir=uu_path, community_only=community_only)
        size_mb = out_file.stat().st_size / (1024 * 1024)
        success(
            f"  {out_file} ({size_mb:.1f} MB in {stats['elapsed_s']}s): "
            f"{stats['models']} models, {stats['views']} views, {stats['js_components']} OWL/JS, "
            f"{stats['security_access']} ACLs, {stats['routes']} routes, {stats['rng_schemas']} RNG schemas"
        )
    info("An assistant that is open now uses the new data after it is started again.")


def pull(
    versions: Annotated[
        list[str] | None,
        typer.Argument(help="Odoo version(s) to download (e.g. 18.0 19.0 20.0). Omit with --all."),
    ] = None,
    all_versions: Annotated[bool, typer.Option("--all", help="Download all published Community versions")] = False,
    output: Annotated[
        str,
        typer.Option("--output", "-o", help="Folder for the data (default: the one that the server reads)"),
    ] = "",
    force: Annotated[bool, typer.Option("--force", "-f", help="Re-download even if file already exists")] = False,
    base_url: Annotated[str, typer.Option("--base-url", help="Override release download base URL")] = "",
    require_current: Annotated[
        bool,
        typer.Option("--require-current", help="Fail when only older data is available (for building an image)"),
    ] = False,
) -> None:
    """Download pre-built Community SQLite v4 snapshots from GitHub Releases."""
    from sudoo.intelligence.snapshot_downloader import (
        PUBLISHED_COMMUNITY_VERSIONS,
        download_v4_snapshot,
    )
    from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4SnapshotDB

    targets = list(PUBLISHED_COMMUNITY_VERSIONS) if all_versions else (list(versions) if versions else ["18.0", "19.0"])
    cache_dir = Path(output).expanduser() if output else snapshot_folder()

    for v in targets:
        info(f"Pulling Odoo {v} Community SQLite v4 snapshot -> {cache_dir}...")
        path = download_v4_snapshot(v, cache_dir, base_url=base_url or None, force=force)
        size_mb = path.stat().st_size / (1024 * 1024)
        db = V4SnapshotDB(path)
        db.close()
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


def info_cmd(
    path: Annotated[
        Path | None, typer.Argument(help="A .sqlite file. Without it: all data that the server has.")
    ] = None,
) -> None:
    """Show which Odoo versions there is data for, and what is in it."""
    files = [path] if path else sorted(snapshot_folder().glob("*.sqlite"))
    if not files:
        info(f"There is no data in {snapshot_folder()} yet. `{sudoo_command()} snapshot pull 19.0` downloads some.")
    for file in files:
        _show(file)


def _show(path: Path) -> None:
    import sqlite3

    from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4SnapshotDB

    try:
        db = V4SnapshotDB(path)
    except (sqlite3.Error, ValueError) as exc:
        raise SnapshotError(f"{path} is not a snapshot that this version of sudoo can read ({exc}).") from exc
    size_mb = path.stat().st_size / (1024 * 1024)
    age = "current data" if db.data_revision >= V4_DATA_REVISION else f"older data, `{db.update_command}` renews it"
    edition = "Community" if db.is_community else "Community and Enterprise"
    console.print(f"[bold]Odoo {escape(db.version)}[/bold] ({edition}, {escape(age)})")
    console.print(f"  File: {escape(str(path))} ({size_mb:.1f} MB, built {db.built_at[:10]})")
    console.print(f"  {', '.join(f'{count} {what}' for what, count in db.stats().items())}")
    db.close()
