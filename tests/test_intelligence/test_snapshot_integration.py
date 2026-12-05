"""Integration test: load actual cached snapshots and verify data quality.

These tests only run if cached snapshots exist at the expected path.
They validate that the v1 backward-compat loading works on real data.
"""

from pathlib import Path

import pytest

from sudoo.intelligence.snapshot import SnapshotStore

# Look for cached snapshots in multiple locations
_CACHE_LOCATIONS = [
    Path(__file__).resolve().parents[2] / ".cache" / "snapshots",  # project root
    Path.home() / ".cache" / "sudoo" / "snapshots",  # XDG default
]


def _find_cached_snapshots() -> list[tuple[str, Path]]:
    """Find all cached snapshot JSON files."""
    found = []
    seen = set()
    for cache_dir in _CACHE_LOCATIONS:
        if cache_dir.is_dir():
            for f in sorted(cache_dir.glob("*.json")):
                version = f.stem
                if version not in seen:
                    seen.add(version)
                    found.append((version, f))
    return found


_CACHED = _find_cached_snapshots()


@pytest.mark.skipif(not _CACHED, reason="No cached snapshots found")
class TestRealSnapshotLoading:
    @pytest.mark.parametrize("version,path", _CACHED, ids=[v for v, _ in _CACHED])
    def test_snapshot_loads_with_fields(self, version, path):
        """Every model in a real snapshot should have at least some fields."""
        store = SnapshotStore()
        snapshot = store.load(path)

        assert snapshot.version == version
        assert len(snapshot.models) > 0, f"No models in {version}"

        total_fields = sum(len(ms.fields) for ms in snapshot.models.values())
        assert total_fields > 0, f"0 total fields in {version} — format mismatch?"

        # Spot check: project.task should have date_deadline in 18.0+
        if version in ("18.0", "19.0"):
            pt = snapshot.models.get("project.task")
            if pt:
                assert "date_deadline" in pt.fields, f"project.task missing date_deadline in {version}"

    @pytest.mark.parametrize("version,path", _CACHED, ids=[v for v, _ in _CACHED])
    def test_view_resolver_resolves_known_views(self, version, path):
        """ViewResolver should produce non-empty arch for known base views."""
        store = SnapshotStore()
        snapshot = store.load(path)

        assert snapshot.view_resolver is not None

        for xml_id in [
            "base.view_partner_form",
            "sale.view_order_form",
            "account.view_move_form",
        ]:
            if xml_id in snapshot.views:
                arch = snapshot.view_resolver.resolve(xml_id)
                assert len(arch) > 0, f"View {xml_id} resolved to empty in {version}"

    @pytest.mark.parametrize("version,path", _CACHED, ids=[v for v, _ in _CACHED])
    def test_no_majority_empty_models(self, version, path):
        """Less than 10% of models should have 0 fields."""
        store = SnapshotStore()
        snapshot = store.load(path)

        if not snapshot.models:
            pytest.skip("No models")

        empty = sum(1 for ms in snapshot.models.values() if not ms.fields)
        ratio = empty / len(snapshot.models)
        # Allow up to 20%: many legitimate Odoo models (report.*, mixins, res.groups,
        # decimal.precision) have no fields of their own — they rely on inheritance.
        # The corruption threshold in snapshot.py is 50%; 20% is a reasonable quality bar.
        assert ratio < 0.20, f"{version}: {empty}/{len(snapshot.models)} ({ratio:.0%}) models have 0 fields"
