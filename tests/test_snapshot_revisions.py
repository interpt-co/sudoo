"""Snapshot files of the first data revision: they keep working and are replaced when newer data is published."""

from __future__ import annotations

import gzip
import hashlib
import sqlite3
from pathlib import Path

import pytest

from sudoo.intelligence import snapshot_downloader
from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4SnapshotDB
from tests.view_tree import Source, after, fields_of, view


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    return Source.with_sales(tmp_path)


def _make_revision_1(path: Path) -> None:
    """Turn a snapshot into one as the first release published it."""
    old = "xml_id, bare_id, model, view_type, inherit_id, priority, source_module, load_rank, file_path, line_no, arch, field_refs_json"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            f"""CREATE TABLE old_views AS SELECT {old} FROM views ORDER BY seq; DROP TABLE views;
            ALTER TABLE old_views RENAME TO views; DELETE FROM meta WHERE key = 'data_revision';"""
        )
    conn.close()


def test_a_snapshot_of_the_first_revision_still_works(source: Source):
    page = '<template id="page"><p/></template><template id="more" inherit_id="page"><p position="after"><b/></p></template>'
    off = '<template id="off" inherit_id="page" active="False"><p position="after"><i/></p></template>'
    copy = '<template id="copy" inherit_id="page" primary="True"><p position="after"><u/></p></template>'
    changes = view("form_stock", after("partner", "a") + after("date", "b"), "sale.order_form")
    source.module("web", ["sale"], {"views/v.xml": page + off + copy + changes})
    source.build(community_only=True).close()
    _make_revision_1(source.root / "cache" / "19.0.sqlite")
    db = V4SnapshotDB(source.root / "cache" / "19.0.sqlite")
    assert fields_of(db.resolve_view("order")) == ["partner", "a", "date", "b"]
    arch = db.resolve_view("web.page")["arch"]
    assert "<b/>" in arch and "<i/>" not in arch and "<u/>" not in arch
    assert "<u/>" in db.resolve_view("web.copy")["arch"]
    assert "sudoo snapshot pull 19.0" in source.ask("odoo_view", target="order", version="19.0")


def test_a_template_that_is_cut_in_old_data_is_not_called_wrong(source: Source):
    source.module(
        "account", ["base"], {"views/r.xml": '<template id="invoice"><div><span id="total"/></div></template>'}
    )
    source.build().close()
    path = source.root / "cache" / "19.0.sqlite"
    _make_revision_1(path)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE views SET arch = substr(arch, 1, 40) WHERE xml_id = 'account.invoice'")
    conn.close()
    answer = source.ask("odoo_view", target="account.invoice", version="19.0", xpath="//span[@id='total']")
    assert "**Not tested: the local data has only a part of this view." in answer
    assert "FAILED" not in answer


class Release:
    """The two download releases, as folders."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.current, self.previous = root / "current", root / "previous"
        monkeypatch.setattr(snapshot_downloader, "DEFAULT_SNAPSHOT_BASE_URL", self.current.as_uri())
        monkeypatch.setattr(snapshot_downloader, "PREVIOUS_SNAPSHOT_BASE_URL", self.previous.as_uri())
        monkeypatch.setattr(snapshot_downloader, "_CHECKSUM_CACHE", {})
        monkeypatch.delenv("SUDOO_SNAPSHOT_BASE_URL", raising=False)

    def publish(self, folder: Path, snapshot: Path) -> None:
        folder.mkdir()
        packed = folder / f"{snapshot.name}.gz"
        packed.write_bytes(gzip.compress(snapshot.read_bytes()))
        (folder / "SHA256SUMS.txt").write_text(f"{hashlib.sha256(packed.read_bytes()).hexdigest()}  {packed.name}\n")


@pytest.fixture
def published(source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Release, Path, Path]:
    """The previous release is published. Gives also a new and an old snapshot file."""
    source.build(community_only=True).close()
    new = tmp_path / "cache" / "19.0.sqlite"
    old = tmp_path / "old" / "19.0.sqlite"
    old.parent.mkdir()
    old.write_bytes(new.read_bytes())
    _make_revision_1(old)
    release = Release(tmp_path, monkeypatch)
    release.publish(release.previous, old)
    return release, new, old


def _revision(path: Path) -> int:
    db = V4SnapshotDB(path)
    db.close()
    return db.data_revision


def test_an_older_download_is_replaced_once_the_new_data_is_published(published, tmp_path: Path):
    release, new, _old = published
    folder = tmp_path / "home"
    # Until the new data is published a new user gets the previous data.
    assert _revision(snapshot_downloader.download_v4_snapshot("19.0", folder)) == 1
    release.publish(release.current, new)
    snapshot_downloader._CHECKSUM_CACHE.clear()
    assert _revision(snapshot_downloader.download_v4_snapshot("19.0", folder)) == V4_DATA_REVISION


def test_an_older_file_stays_in_use_when_the_new_download_fails(published, tmp_path: Path):
    release, new, old = published
    release.publish(release.current, new)
    (release.current / "19.0.sqlite.gz").write_bytes(b"broken")
    assert _revision(snapshot_downloader.download_v4_snapshot("19.0", old.parent)) == 1


def test_data_built_with_enterprise_is_never_replaced_by_a_download(published, source: Source, tmp_path: Path):
    release, new, _old = published
    release.publish(release.current, new)
    source.build().close()
    _make_revision_1(tmp_path / "cache" / "19.0.sqlite")
    assert _revision(snapshot_downloader.download_v4_snapshot("19.0", tmp_path / "cache")) == 1
