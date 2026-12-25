"""Snapshot files of the first data revision: they keep working and are replaced when newer data is published."""

from __future__ import annotations

import gzip
import hashlib
import os
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sudoo.cli import app
from sudoo.intelligence import snapshot_downloader
from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4SnapshotDB
from tests.odoo_tree import make_revision_1
from tests.view_tree import Source, after, fields_of, view


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    return Source.with_sales(tmp_path)


def test_a_snapshot_of_the_first_revision_still_works(source: Source):
    page = '<template id="page"><p/></template><template id="more" inherit_id="page"><p position="after"><b/></p></template>'
    off = '<template id="off" inherit_id="page" active="False"><p position="after"><i/></p></template>'
    copy = '<template id="copy" inherit_id="page" primary="True"><p position="after"><u/></p></template>'
    changes = view("form_stock", after("partner", "a") + after("date", "b"), "sale.order_form")
    source.module("web", ["sale"], {"views/v.xml": page + off + copy + changes})
    source.build(community_only=True).close()
    make_revision_1(source.root / "cache" / "19.0.sqlite")
    db = V4SnapshotDB(source.root / "cache" / "19.0.sqlite")
    assert fields_of(db.resolve_view("order")) == ["partner", "a", "date", "b"]
    arch = db.resolve_view("web.page")["arch"]
    assert "<b/>" in arch and "<i/>" not in arch and "<u/>" not in arch
    assert "<u/>" in db.resolve_view("web.copy")["arch"]
    assert "sudoo snapshot pull 19.0" in source.ask("odoo_view", target="order", version="19.0")


def test_a_model_in_a_snapshot_of_the_first_revision(source: Source):
    thread = "class Thread(models.AbstractModel):\n    _name = 'thread'\n    message = fields.Char()\n    def post(self):\n        pass\n"
    order = "class Order(models.Model):\n    _name = 'order'\n    _inherit = ['thread']\n    partner = fields.Many2one('partner', 'Customer', required=True)\n"
    more = "class Order(models.Model):\n    _inherit = 'order'\n    partner = fields.Many2one(string='Client')\n    def post(self):\n        super().post()\n"
    source.module("mail", ["base"], {"models/m.py": thread})
    source.module("shop", ["mail"], {"models/m.py": order})
    source.module("shop_more", ["shop"], {"models/m.py": more})
    source.build(community_only=True).close()
    make_revision_1(source.root / "cache" / "19.0.sqlite")
    db = V4SnapshotDB(source.root / "cache" / "19.0.sqlite")
    fields = db.get_model("order")["fields"]
    partner = fields["partner"]
    assert (partner["comodel_name"], partner["string"], partner["required"]) == ("partner", "Client", True)
    assert fields["message"]["inherited_from"] == "thread"
    assert "create_date" in fields
    assert [entry["source_module"] for entry in db.get_method_stack("order", "post")] == ["mail", "shop_more"]
    for tool, arguments in {"odoo_model": {"model": "order"}, "odoo_security": {"target": "order"}}.items():
        assert source.ask(tool, version="19.0", **arguments).startswith("# ")


def test_the_note_about_old_data_names_the_command_that_helps(source: Source):
    """A download never replaces data that was built with Enterprise, so there only a new build helps."""
    path = source.root / "cache" / "19.0.sqlite"
    source.build(community_only=True).close()
    make_revision_1(path)
    assert f"run `sudoo snapshot pull 19.0 --output {path.parent}` and" in V4SnapshotDB(path).outdated_note

    # As the command does it: the versions stand next to each other in the source folder.
    (source.root / "tree").rename(source.root / "19.0")
    command = ["snapshot", "build-v4", "19.0", "--source", str(source.root), "--output", str(path.parent)]
    assert CliRunner().invoke(app, command).exit_code == 0
    make_revision_1(path)
    note = V4SnapshotDB(path).outdated_note
    assert f"run `sudoo {' '.join(command)}` and" in note
    assert "pull" not in note
    # And the command that is named does help.
    assert CliRunner().invoke(app, command).exit_code == 0
    assert V4SnapshotDB(path).outdated_note == ""


def test_a_template_that_is_cut_in_old_data_is_not_called_wrong(source: Source):
    source.module(
        "account", ["base"], {"views/r.xml": '<template id="invoice"><div><span id="total"/></div></template>'}
    )
    source.build().close()
    path = source.root / "cache" / "19.0.sqlite"
    make_revision_1(path)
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
    make_revision_1(old)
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


@pytest.mark.parametrize("damage", [lambda packed: b"broken", lambda packed: packed[: len(packed) // 2]])
def test_an_older_file_stays_in_use_when_the_new_download_fails(published, damage):
    release, new, old = published
    release.publish(release.current, new)
    packed = release.current / "19.0.sqlite.gz"
    packed.write_bytes(damage(packed.read_bytes()))
    damaged = f"{hashlib.sha256(packed.read_bytes()).hexdigest()}  {packed.name}\n"
    # Also when the damage is older than the checksum, which then does not find it.
    for sums in ((release.current / "SHA256SUMS.txt").read_text(), damaged):
        (release.current / "SHA256SUMS.txt").write_text(sums)
        snapshot_downloader._CHECKSUM_CACHE.clear()
        path = snapshot_downloader.download_v4_snapshot("19.0", old.parent)
        assert _revision(path) == 1
    assert [file.name for file in old.parent.iterdir()] == ["19.0.sqlite"]


def test_two_programs_can_replace_the_same_file_at_the_same_time(published, monkeypatch: pytest.MonkeyPatch):
    release, new, old = published
    release.publish(release.current, new)
    unpack = gzip.open

    def unpack_after_the_other_program(*arguments):
        monkeypatch.setattr(snapshot_downloader.gzip, "open", unpack)
        snapshot_downloader.download_v4_snapshot("19.0", old.parent, force=True)
        return unpack(*arguments)

    monkeypatch.setattr(snapshot_downloader.gzip, "open", unpack_after_the_other_program)
    path = snapshot_downloader.download_v4_snapshot("19.0", old.parent, force=True)
    assert _revision(path) == V4_DATA_REVISION
    assert [file.name for file in old.parent.iterdir()] == ["19.0.sqlite"]


def test_what_a_stopped_download_left_behind_is_removed(published, tmp_path: Path):
    folder = tmp_path / "home"
    stopped, running = folder / ".download-stopped", folder / ".download-running"
    for work in (stopped, running):
        work.mkdir(parents=True)
        (work / "19.0.sqlite.gz").write_bytes(b"half")
    os.utime(stopped, (0, 0))
    snapshot_downloader.download_v4_snapshot("19.0", folder)
    assert sorted(file.name for file in folder.iterdir()) == [".download-running", "19.0.sqlite"]


def test_an_image_is_not_built_with_older_data(published, tmp_path: Path):
    release, new, _old = published
    pull = ["snapshot", "pull", "19.0", "--output"]
    result = CliRunner().invoke(app, [*pull, str(tmp_path / "home")])
    assert result.exit_code == 0
    assert "has older data" in result.output
    result = CliRunner().invoke(app, [*pull, str(tmp_path / "image"), "--require-current"])
    assert result.exit_code == 1
    # A failed request is not remembered, so the next try gets the new data.
    release.publish(release.current, new)
    result = CliRunner().invoke(app, [*pull, str(tmp_path / "image"), "--require-current"])
    assert result.exit_code == 0
    assert _revision(tmp_path / "image" / "19.0.sqlite") == V4_DATA_REVISION


def test_the_image_asks_for_current_data():
    dockerfile = Path(__file__).parent.parent / "Dockerfile"
    pulls = [line for line in dockerfile.read_text().splitlines() if "sudoo snapshot pull" in line]
    assert len(pulls) == 1
    assert "--require-current" in pulls[0]


def test_data_built_with_enterprise_is_never_replaced_by_a_download(published, source: Source, tmp_path: Path):
    release, new, _old = published
    release.publish(release.current, new)
    source.build().close()
    make_revision_1(tmp_path / "cache" / "19.0.sqlite")
    assert _revision(snapshot_downloader.download_v4_snapshot("19.0", tmp_path / "cache")) == 1
