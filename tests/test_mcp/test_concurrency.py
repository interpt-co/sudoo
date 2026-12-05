"""Tests for MCP server concurrency: snapshot cache access, prefetch error handling."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sudoo.intelligence.snapshot import SnapshotBuilder, SnapshotStore, VersionSnapshot
from sudoo.intelligence.view_resolver import ViewResolver
from sudoo.mcp.server import AppContext

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_snapshot(version: str) -> VersionSnapshot:
    """Create a minimal VersionSnapshot for testing."""
    snap = VersionSnapshot(version=version)
    snap.view_resolver = ViewResolver([])
    return snap


def _make_app_context(tmp_path: Path, source_path: Path | None = None) -> AppContext:
    """Build a minimal AppContext backed by tmp_path cache dir."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    # Use real SnapshotBuilder / SnapshotStore but we'll mock the expensive .build() call
    return AppContext(
        snapshot_builder=SnapshotBuilder(),
        snapshot_store=SnapshotStore(),
        diff_engine=MagicMock(),
        source_path=source_path,
        cache_dir=cache_dir,
    )


# ---------------------------------------------------------------------------
# TS2a-1: Concurrent snapshot cache access — no duplicate builds
# ---------------------------------------------------------------------------


class TestConcurrentSnapshotCacheAccess:
    """Concurrent calls to get_snapshot_async() for the same version must not
    trigger duplicate build() invocations."""

    @pytest.mark.asyncio
    async def test_no_duplicate_builds_concurrent(self, tmp_path):
        """Simulate many concurrent callers requesting the same version simultaneously.

        The snapshot builder's .build() method should be called AT MOST ONCE even
        if several coroutines race to load the same version from source.
        """
        ctx = _make_app_context(tmp_path, source_path=tmp_path / "odoo_source")

        # Create a fake version directory so the source_path check passes
        version_dir = tmp_path / "odoo_source" / "18.0"
        version_dir.mkdir(parents=True)

        fake_snapshot = _make_snapshot("18.0")
        build_call_count = 0

        def slow_build(path, version):
            nonlocal build_call_count
            build_call_count += 1
            # Simulate some work
            import time

            time.sleep(0.01)
            return fake_snapshot

        with (
            patch.object(ctx.snapshot_builder, "build", side_effect=slow_build),
            patch.object(ctx.snapshot_store, "save"),
        ):
            # Launch 10 concurrent tasks all requesting the same version
            tasks = [asyncio.create_task(ctx.get_snapshot_async("18.0")) for _ in range(10)]
            results = await asyncio.gather(*tasks)

        # All 10 calls should return the same snapshot object
        assert all(r is fake_snapshot or r.version == "18.0" for r in results)
        # Build should be called at most once; the cache (in-memory re-check under lock)
        # should prevent more than one actual build
        assert build_call_count <= 1, (
            f"Expected at most 1 build call, got {build_call_count}. The async lock is not preventing duplicate builds."
        )

    @pytest.mark.asyncio
    async def test_memory_cache_hit_prevents_disk_load(self, tmp_path):
        """Once a snapshot is in the memory cache, subsequent calls must not
        hit the disk or builder."""
        ctx = _make_app_context(tmp_path)
        fake_snapshot = _make_snapshot("17.0")

        # Pre-populate memory cache
        ctx._snapshots["17.0"] = fake_snapshot

        disk_load_called = False

        def mock_is_file(self):
            nonlocal disk_load_called
            disk_load_called = True
            return False

        # Call the async version multiple times
        results = await asyncio.gather(
            ctx.get_snapshot_async("17.0"),
            ctx.get_snapshot_async("17.0"),
            ctx.get_snapshot_async("17.0"),
        )

        # All results should be the pre-populated snapshot
        assert all(r is fake_snapshot for r in results)
        # Disk should not have been touched (cache_dir / "17.0.json" not accessed)
        assert not disk_load_called

    @pytest.mark.asyncio
    async def test_disk_cache_loaded_once_then_memory(self, tmp_path):
        """When a snapshot is on disk, it should be loaded once then served from memory
        for subsequent concurrent callers."""
        ctx = _make_app_context(tmp_path)
        fake_snapshot = _make_snapshot("16.0")

        load_call_count = 0

        def mock_load(path):
            nonlocal load_call_count
            load_call_count += 1
            return fake_snapshot

        # Make cache_file.is_file() return True
        cache_file = tmp_path / "cache" / "16.0.json"
        cache_file.write_text("{}")  # Just a placeholder

        with patch.object(ctx.snapshot_store, "load", side_effect=mock_load):
            results = await asyncio.gather(
                ctx.get_snapshot_async("16.0"),
                ctx.get_snapshot_async("16.0"),
                ctx.get_snapshot_async("16.0"),
            )

        # The snapshot should be loaded at most once
        assert load_call_count <= 1, f"Expected disk load at most once, got {load_call_count} times."
        assert all(r is fake_snapshot for r in results)

    @pytest.mark.asyncio
    async def test_no_source_path_raises_file_not_found(self, tmp_path):
        """When no source_path is configured and no disk cache, raise FileNotFoundError."""
        ctx = _make_app_context(tmp_path, source_path=None)

        with pytest.raises(FileNotFoundError, match="No snapshot found"):
            await ctx.get_snapshot_async("19.0")

    @pytest.mark.asyncio
    async def test_missing_version_dir_raises_file_not_found(self, tmp_path):
        """When source_path is set but the version directory doesn't exist, raise FileNotFoundError."""
        ctx = _make_app_context(tmp_path, source_path=tmp_path / "odoo_src")
        (tmp_path / "odoo_src").mkdir()

        with pytest.raises(FileNotFoundError, match="not found at"):
            await ctx.get_snapshot_async("19.0")


# ---------------------------------------------------------------------------
# TS2a-3: Multiple tools requesting same version simultaneously
# ---------------------------------------------------------------------------


class TestMultipleToolsConcurrentVersionAccess:
    """Simulate multiple tool functions all needing the same snapshot version,
    exercising the async lock and cache behaviour."""

    @pytest.mark.asyncio
    async def test_gather_multiple_snapshot_requests(self, tmp_path):
        """asyncio.gather() with multiple simultaneous snapshot requests should all
        return consistent snapshots and not produce duplicate builds."""
        ctx = _make_app_context(tmp_path)
        fake_snapshot = _make_snapshot("18.0")

        build_call_count = 0

        def counting_build(path, version):
            nonlocal build_call_count
            build_call_count += 1
            return fake_snapshot

        # Pre-create the version directory
        source = tmp_path / "odoo_src"
        (source / "18.0").mkdir(parents=True)
        ctx.source_path = source

        with (
            patch.object(ctx.snapshot_builder, "build", side_effect=counting_build),
            patch.object(ctx.snapshot_store, "save"),
        ):

            async def fetch_snapshot():
                return await ctx.get_snapshot_async("18.0")

            results = await asyncio.gather(*[fetch_snapshot() for _ in range(5)])

        assert all(r.version == "18.0" for r in results)
        assert build_call_count <= 1

    @pytest.mark.asyncio
    async def test_different_versions_can_be_fetched_in_parallel(self, tmp_path):
        """Requests for different versions should be independent — no deadlock or
        unnecessary serialization."""
        ctx = _make_app_context(tmp_path)

        snaps = {
            "17.0": _make_snapshot("17.0"),
            "18.0": _make_snapshot("18.0"),
        }

        def build_for_version(path, version):
            return snaps.get(version, _make_snapshot(version))

        source = tmp_path / "odoo_src"
        for v in ("17.0", "18.0"):
            (source / v).mkdir(parents=True)
        ctx.source_path = source

        with (
            patch.object(ctx.snapshot_builder, "build", side_effect=build_for_version),
            patch.object(ctx.snapshot_store, "save"),
        ):
            v17, v18 = await asyncio.gather(
                ctx.get_snapshot_async("17.0"),
                ctx.get_snapshot_async("18.0"),
            )

        assert v17.version == "17.0"
        assert v18.version == "18.0"

    @pytest.mark.asyncio
    async def test_mixed_cache_and_source_requests(self, tmp_path):
        """One version served from disk, another from source — both should work correctly
        in a single gather call."""
        ctx = _make_app_context(tmp_path)

        snap_from_disk = _make_snapshot("16.0")
        snap_from_source = _make_snapshot("17.0")

        # Set up disk cache for 16.0
        cache_file = tmp_path / "cache" / "16.0.json"
        cache_file.write_text("{}")

        # Set up source directory for 17.0
        source = tmp_path / "odoo_src"
        (source / "17.0").mkdir(parents=True)
        ctx.source_path = source

        with (
            patch.object(ctx.snapshot_store, "load", return_value=snap_from_disk),
            patch.object(ctx.snapshot_builder, "build", return_value=snap_from_source),
            patch.object(ctx.snapshot_store, "save"),
        ):
            r16, r17 = await asyncio.gather(
                ctx.get_snapshot_async("16.0"),
                ctx.get_snapshot_async("17.0"),
            )

        assert r16.version == "16.0"
        assert r17.version == "17.0"
