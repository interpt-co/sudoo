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
import ssl
import tempfile
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path

from sudoo.exceptions import SnapshotError
from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4_SCHEMA_VERSION
from sudoo.utils.local_data import data_command

logger = logging.getLogger(__name__)

# Every data revision has its own release, so an installed sudoo keeps the data it was made for.
DEFAULT_SNAPSHOT_BASE_URL = f"https://github.com/interpt-co/sudoo/releases/download/snapshots-v4-r{V4_DATA_REVISION}"
# Used as long as the release above is not published.
PREVIOUS_SNAPSHOT_BASE_URL = "https://github.com/interpt-co/sudoo/releases/download/snapshots-v4"
PUBLISHED_COMMUNITY_VERSIONS = ("16.0", "17.0", "18.0", "19.0", "20.0")

_CHECKSUM_CACHE: dict[str, dict[str, str]] = {}
# Every download works in its own folder with this name, next to the snapshots.
_WORK_FOLDER = ".download-"
# Odoo version -> how much of it has arrived, from 0 to 1. Only the downloads that run right now.
_ARRIVED: dict[str, float] = {}
_NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError, HTTPException)


def get_snapshot_base_url(override: str | None = None) -> str:
    url = (override or os.environ.get("SUDOO_SNAPSHOT_BASE_URL") or DEFAULT_SNAPSHOT_BASE_URL).strip()
    return url.rstrip("/")


def is_auto_download_enabled() -> bool:
    raw = os.environ.get("SUDOO_AUTO_DOWNLOAD", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def running_downloads() -> dict[str, float]:
    return dict(_ARRIVED)


def _open(url: str, timeout: float):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sudoo-mcp/1.0"}), timeout=timeout)


def _checksums(base_url: str, timeout: float = 15.0) -> dict[str, str]:
    """The SHA-256 of every published file by its name. Only an answer is remembered, never a failure."""
    if base_url not in _CHECKSUM_CACHE:
        with _open(f"{base_url}/SHA256SUMS.txt", timeout) as response:
            lines = [line.split() for line in response.read().decode("utf-8", errors="replace").splitlines()]
        _CHECKSUM_CACHE[base_url] = {
            parts[1].lstrip("*"): parts[0].lower() for parts in lines if len(parts) >= 2 and len(parts[0]) == 64
        }
    return _CHECKSUM_CACHE[base_url]


def _is_published(base_url: str, asset_name: str) -> bool:
    try:
        return asset_name in _checksums(base_url, timeout=5.0)
    except (OSError, HTTPException) as exc:
        logger.debug("Could not read the checksums of %s: %s", base_url, exc)
        return False


def _read_meta(path: Path) -> dict[str, str]:
    # immutable: reading must not leave -shm and -wal files next to the snapshot.
    conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        return dict(conn.execute("SELECT key, value FROM meta").fetchall())
    finally:
        conn.close()


def _is_snapshot(path: Path) -> bool:
    """False for a missing file and for one in the format of an earlier sudoo, which nothing reads any more."""
    try:
        return path.is_file() and int(_read_meta(path).get("schema_version", "0")) == V4_SCHEMA_VERSION
    except (sqlite3.Error, ValueError):
        return False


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
    timeout: float = 120.0,
) -> Path:
    """Download and decompress a pre-built SQLite v4 Community snapshot.

    Returns the local path to ``<cache_dir>/<version>.sqlite``. A file that is already there is kept, unless
    it is an older download and newer data is published. When that download fails, the old file stays in use.
    Raises SnapshotError, with what the person can do, when there is no data to work with.
    """
    v = version.strip()
    if v.isdigit():
        v = f"{v}.0"

    cache_dir = cache_dir.expanduser().resolve()
    target = cache_dir / f"{v}.sqlite"
    keep = not force and _is_snapshot(target)
    if keep and not _is_older_download(target):
        return target

    asset_name = f"{v}.sqlite.gz"
    resolved_base = get_snapshot_base_url(base_url)
    newest = resolved_base != DEFAULT_SNAPSHOT_BASE_URL or _is_published(resolved_base, asset_name)
    if not newest:
        resolved_base = PREVIOUS_SNAPSHOT_BASE_URL
    if keep and resolved_base != DEFAULT_SNAPSHOT_BASE_URL:
        return target  # nothing newer is published, or a mirror decides what is current
    if not newest:
        logger.warning("The newest Odoo %s data is not published yet or not reachable, using the previous data.", v)

    url = f"{resolved_base}/{asset_name}"
    logger.info("Downloading Odoo %s Community v4 snapshot from %s ...", v, url)
    _ARRIVED[v] = 0.0
    try:
        _replace(target, v, url, _expected_checksum(resolved_base, v, cache_dir), timeout)
    except Exception as exc:  # noqa: BLE001
        if _is_snapshot(target) and not force:  # the older file still works, or another program was faster
            logger.warning("Could not get the newer Odoo %s data, using the data that is there: %s", v, exc)
            return target
        if isinstance(exc, SnapshotError):
            raise
        raise SnapshotError(_what_to_do(v, url, cache_dir, exc)) from exc
    finally:
        _ARRIVED.pop(v, None)
    logger.info("Ready: %s (%.1f MB)", target, target.stat().st_size / (1024 * 1024))
    return target


def _expected_checksum(base_url: str, version: str, cache_dir: Path) -> str:
    """Data without a checksum is refused, because nobody could tell whether it is the published data."""
    asset_name = f"{version}.sqlite.gz"
    expected = _checksums(base_url).get(asset_name)
    if not expected:
        versions = ", ".join(name.removesuffix(".sqlite.gz") for name in sorted(_checksums(base_url))) or "none"
        raise SnapshotError(
            f"{base_url}/SHA256SUMS.txt does not list {asset_name}, so there is nothing to download that could be "
            f"checked. Published versions there: {versions}. With an Odoo source folder you can build the data: "
            f"`{data_command('build-v4', version, cache_dir)}`."
        )
    return expected


def _replace(target: Path, version: str, url: str, expected: str, timeout: float) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    _remove_leftovers(target.parent)
    # Two programs can ask for the same file at the same moment, so each one works in its own folder.
    with tempfile.TemporaryDirectory(prefix=_WORK_FOLDER, dir=target.parent, ignore_cleanup_errors=True) as folder:
        packed, database = Path(folder) / f"{target.name}.gz", Path(folder) / target.name
        digest = _save(url, packed, version, timeout)
        if digest != expected:
            raise ValueError(f"the file is damaged: its checksum is {digest[:12]}..., not {expected[:12]}...")
        with gzip.open(packed, "rb") as src, database.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=256 * 1024)
        if not _is_snapshot(database):
            raise ValueError("the file is not a snapshot that this version of sudoo can read")
        os.replace(database, target)


def _save(url: str, path: Path, version: str, timeout: float) -> str:
    """Save a file and return its SHA-256."""
    digest, arrived = hashlib.sha256(), 0
    with _open(url, timeout) as response, path.open("wb") as file:
        size = int(response.headers.get("Content-Length") or 0)
        while chunk := response.read(256 * 1024):
            file.write(chunk)
            digest.update(chunk)
            arrived += len(chunk)
            _ARRIVED[version] = min(arrived / size, 1.0) if size else 0.0
    return digest.hexdigest()


def _what_to_do(version: str, url: str, cache_dir: Path, exc: Exception) -> str:
    """Why there is no data and what the person can do about it."""
    reason: object = exc
    if isinstance(exc, urllib.error.HTTPError):
        url, advice = exc.url or url, "The address was reached, but it did not give the file. Ask again later."
    elif isinstance(exc, _NETWORK_ERRORS):
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ssl.SSLCertVerificationError):
            advice = (
                "A company network often checks the traffic with its own certificate. Set SSL_CERT_FILE to the file "
                "with that certificate, in the settings of this server and in the terminal."
            )
        else:
            advice = (
                "Check the internet connection and ask again. In a company network, set HTTPS_PROXY to the address "
                "of its proxy, in the settings of this server and in the terminal."
            )
    elif isinstance(exc, OSError):
        advice = "Check that there is space on the disk and that the folder can be written."
    else:
        advice = "Ask again, so that it is downloaded once more."
    return (
        f"The data of Odoo {version} is not on this computer yet and could not be downloaded, so there is no answer. "
        f"Reason: {reason}. Address: {url}. Folder: {cache_dir}.\n{advice} "
        f"`{data_command('pull', version, cache_dir)}` in a terminal tries it again. SUDOO_SNAPSHOT_BASE_URL can name "
        "another address with the same files, and SUDOO_CACHE_DIR another folder. With an Odoo source folder, "
        f"`{data_command('build-v4', version, cache_dir)}` builds the data without a download."
    )
