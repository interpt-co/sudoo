"""Download pre-built Community-only SQLite v4 Odoo snapshots on demand.

Snapshots published on GitHub Releases are indexed strictly from LGPL-3 Odoo Community
source (zero proprietary Enterprise code or metadata). Users with a licensed Odoo
Enterprise checkout can build local full snapshots via ``sudoo snapshot build-v4``.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4_SCHEMA_VERSION

logger = logging.getLogger(__name__)

# Every data revision has its own release, so an installed sudoo keeps the data it was made for.
DEFAULT_SNAPSHOT_BASE_URL = f"https://github.com/interpt-co/sudoo/releases/download/snapshots-v4-r{V4_DATA_REVISION}"
# Used as long as the release above is not published.
PREVIOUS_SNAPSHOT_BASE_URL = "https://github.com/interpt-co/sudoo/releases/download/snapshots-v4"
PUBLISHED_COMMUNITY_VERSIONS = ("16.0", "17.0", "18.0", "19.0", "20.0")

_CHECKSUM_CACHE: dict[str, dict[str, str]] = {}
# Every download works in its own folder with this name, next to the snapshots.
_WORK_FOLDER = ".download-"


def get_snapshot_base_url(override: str | None = None) -> str:
    url = (override or os.environ.get("SUDOO_SNAPSHOT_BASE_URL") or DEFAULT_SNAPSHOT_BASE_URL).strip()
    return url.rstrip("/")


def is_auto_download_enabled() -> bool:
    raw = os.environ.get("SUDOO_AUTO_DOWNLOAD", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _fetch_checksums(base_url: str, timeout: float = 15.0) -> dict[str, str]:
    if base_url in _CHECKSUM_CACHE:
        return _CHECKSUM_CACHE[base_url]
    sums: dict[str, str] = {}
    url = f"{base_url}/SHA256SUMS.txt"
    req = urllib.request.Request(url, headers={"User-Agent": "sudoo-mcp/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and len(parts[0]) == 64:
                sums[parts[1].lstrip("*")] = parts[0].lower()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not fetch SHA256SUMS.txt from %s: %s", url, exc)
        return {}  # not remembered: the next snapshot asks again
    _CHECKSUM_CACHE[base_url] = sums
    return sums


def _read_meta(path: Path) -> dict[str, str]:
    # immutable: reading must not leave -shm and -wal files next to the snapshot.
    conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        return dict(conn.execute("SELECT key, value FROM meta").fetchall())
    finally:
        conn.close()


def _verify_sqlite_v4(path: Path) -> None:
    sv = int(_read_meta(path).get("schema_version", "0"))
    if sv != V4_SCHEMA_VERSION:
        raise ValueError(f"Downloaded snapshot has schema v{sv}, expected v{V4_SCHEMA_VERSION}")


def _is_older_download(path: Path) -> bool:
    """True for Community data of an older revision. Data built from an Enterprise checkout is never replaced."""
    try:
        meta = _read_meta(path)
        return meta.get("edition") == "community" and int(meta.get("data_revision", "1")) < V4_DATA_REVISION
    except (sqlite3.Error, ValueError):
        return False


def _remove_leftovers(cache_dir: Path) -> None:
    """Delete the work folders of downloads that were stopped halfway, for example by closing the assistant."""
    for folder in cache_dir.glob(f"{_WORK_FOLDER}*"):
        with contextlib.suppress(OSError):
            if folder.stat().st_mtime < time.time() - 24 * 3600:
                shutil.rmtree(folder)


def download_v4_snapshot(
    version: str,
    cache_dir: Path,
    *,
    base_url: str | None = None,
    force: bool = False,
    verify_checksum: bool = True,
    timeout: float = 120.0,
) -> Path:
    """Download and decompress a pre-built SQLite v4 Community snapshot.

    Returns the local path to ``<cache_dir>/<version>.sqlite``. A file that is already there is kept, unless
    it is an older download and newer data is published. When that download fails, the old file stays in use.
    """
    v = version.strip()
    if v.isdigit():
        v = f"{v}.0"

    cache_dir = cache_dir.expanduser().resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{v}.sqlite"
    keep = target.is_file() and not force
    if keep and not _is_older_download(target):
        return target

    asset_name = f"{v}.sqlite.gz"
    resolved_base = get_snapshot_base_url(base_url)
    newest = resolved_base != DEFAULT_SNAPSHOT_BASE_URL or asset_name in _fetch_checksums(resolved_base, timeout=5.0)
    if not newest:
        resolved_base = PREVIOUS_SNAPSHOT_BASE_URL
    if keep and resolved_base != DEFAULT_SNAPSHOT_BASE_URL:
        return target  # nothing newer is published, or a mirror decides what is current
    if not newest:
        logger.warning("The newest Odoo %s data is not published yet or not reachable, using the previous data.", v)

    url = f"{resolved_base}/{asset_name}"
    logger.info("Downloading Odoo %s Community v4 snapshot from %s ...", v, url)
    _remove_leftovers(cache_dir)
    try:
        # Two programs can ask for the same file at the same moment, so each one works in its own folder.
        with tempfile.TemporaryDirectory(prefix=_WORK_FOLDER, dir=cache_dir) as folder:
            packed, database = Path(folder) / asset_name, Path(folder) / target.name
            digest = _download(url, packed, timeout)
            expected = _fetch_checksums(resolved_base).get(asset_name) if verify_checksum else None
            if expected and digest != expected:
                raise ValueError(
                    f"Checksum mismatch for {asset_name}: expected {expected[:12]}..., got {digest[:12]}..."
                )
            with gzip.open(packed, "rb") as src, database.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=256 * 1024)
            _verify_sqlite_v4(database)
            os.replace(database, target)
        logger.info("Ready: %s (%.1f MB)", target, target.stat().st_size / (1024 * 1024))
        return target
    except Exception as exc:  # noqa: BLE001
        if keep:  # whatever went wrong, the old file still works
            logger.warning("Could not get the newer Odoo %s data, using the older one: %s", v, exc)
            return target
        if not isinstance(exc, urllib.error.HTTPError):
            raise
        raise FileNotFoundError(
            f"Could not download Odoo {v} snapshot from {url} (HTTP {exc.code}). "
            f"Published versions: {', '.join(PUBLISHED_COMMUNITY_VERSIONS)}. "
            f"Or build locally with `sudoo snapshot build-v4 {v}`."
        ) from exc


def _download(url: str, path: Path, timeout: float) -> str:
    """Save a file and return its SHA-256."""
    request = urllib.request.Request(url, headers={"User-Agent": "sudoo-mcp/1.0"})
    digest = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=timeout) as response, path.open("wb") as file:
        while chunk := response.read(256 * 1024):
            file.write(chunk)
            digest.update(chunk)
    return digest.hexdigest()
