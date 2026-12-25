"""The data of an Odoo version: nothing unchecked is used, nothing that works is lost, and older data still answers."""

from __future__ import annotations

import gzip
import hashlib
import shutil
import ssl
import threading
import urllib.error
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sudoo.cli import app
from sudoo.exceptions import SnapshotError
from sudoo.intelligence import snapshot_downloader
from sudoo.intelligence.snapshot_downloader import download_v4_snapshot
from sudoo.intelligence.v4_store import V4_DATA_REVISION, V4SnapshotDB
from sudoo.mcp import v2_tools
from sudoo.mcp.v2_tools import V4Registry
from tests.odoo_tree import make_revision_1
from tests.view_tree import Source, after, ask, fields_of, view


class Release:
    """The two download releases, as folders. The previous one is published, with data of the first revision."""

    def __init__(self, root: Path, new: Path, old: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.current, self.previous, self.new = root / "current", root / "previous", new
        monkeypatch.setattr(snapshot_downloader, "DEFAULT_SNAPSHOT_BASE_URL", self.current.as_uri())
        monkeypatch.setattr(snapshot_downloader, "PREVIOUS_SNAPSHOT_BASE_URL", self.previous.as_uri())
        self.publish(self.previous, gzip.compress(old.read_bytes()))

    def publish(self, folder: Path, packed: bytes, sums: bytes | None = None) -> None:
        folder.mkdir(exist_ok=True)
        (folder / "19.0.sqlite.gz").write_bytes(packed)
        (folder / "SHA256SUMS.txt").write_text(f"{hashlib.sha256(sums or packed).hexdigest()}  19.0.sqlite.gz\n")
        snapshot_downloader._CHECKSUM_CACHE.clear()

    def publish_new(self) -> None:
        self.publish(self.current, gzip.compress(self.new.read_bytes()))


@pytest.fixture
def old(odoo, tmp_path) -> Path:
    """Data of the first revision, in the folder of somebody who has used sudoo for long."""
    path = tmp_path / "old" / "19.0.sqlite"
    path.parent.mkdir()
    shutil.copy(odoo(community_only=True).path, path)
    make_revision_1(path)
    return path


@pytest.fixture
def release(odoo, old, tmp_path, monkeypatch) -> Release:
    monkeypatch.setattr(snapshot_downloader, "_CHECKSUM_CACHE", {})
    return Release(tmp_path, odoo(community_only=True).path, old, monkeypatch)


def revision(path: Path) -> int:
    db = V4SnapshotDB(path)
    db.close()
    return db.data_revision


def test_data_that_cannot_be_checked_or_is_damaged_is_refused(release, tmp_path):
    """Without its checksum nobody can tell whether a file is the published one. A failure is not remembered."""
    folder, sums = tmp_path / "home", release.previous / "SHA256SUMS.txt"
    text = sums.read_text()
    for content in (None, "", text.replace("19.0", "18.0"), text.replace(text[:4], "beef")):
        sums.unlink() if content is None else sums.write_text(content)
        snapshot_downloader._CHECKSUM_CACHE.clear()
        with pytest.raises(SnapshotError):
            download_v4_snapshot("19.0", folder)
        assert not folder.exists() or list(folder.iterdir()) == []
    snapshot_downloader._CHECKSUM_CACHE.clear()
    sums.unlink()
    with pytest.raises(SnapshotError):
        download_v4_snapshot("19.0", folder)
    sums.write_text(text)
    assert revision(download_v4_snapshot("19.0", folder)) == 1
    assert snapshot_downloader.running_downloads() == {}


def test_older_data_stays_in_use_until_newer_data_has_arrived_whole(release, old, monkeypatch):
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "1")
    packed = gzip.compress(release.new.read_bytes())
    # Broken on the way, or broken before its checksum was made.
    for damaged, sums in ((b"broken", packed), (packed[: len(packed) // 2], None)):
        release.publish(release.current, damaged, sums)
        assert revision(download_v4_snapshot("19.0", old.parent)) == 1
    release.publish_new()
    V4Registry(old.parent).renew_old_data()
    assert (revision(old), [file.name for file in old.parent.iterdir()]) == (V4_DATA_REVISION, ["19.0.sqlite"])


def test_two_programs_can_replace_the_same_file_at_the_same_time(release, old, monkeypatch):
    release.publish_new()
    unpack = gzip.open

    def unpack_after_the_other_program(*arguments):
        monkeypatch.setattr(snapshot_downloader.gzip, "open", unpack)
        download_v4_snapshot("19.0", old.parent, force=True)
        return unpack(*arguments)

    monkeypatch.setattr(snapshot_downloader.gzip, "open", unpack_after_the_other_program)
    assert revision(download_v4_snapshot("19.0", old.parent, force=True)) == V4_DATA_REVISION
    assert [file.name for file in old.parent.iterdir()] == ["19.0.sqlite"]


def test_data_built_with_enterprise_is_never_replaced_by_a_download(release, odoo, tmp_path):
    release.publish_new()
    path = tmp_path / "19.0.sqlite"
    shutil.copy(odoo().path, path)
    make_revision_1(path)
    assert revision(download_v4_snapshot("19.0", tmp_path)) == 1
    note = V4SnapshotDB(path).outdated_note
    assert "snapshot build-v4 19.0" in note and "pull" not in note  # the command that helps here


def test_an_image_is_not_built_with_older_data(release, tmp_path):
    pull = ["snapshot", "pull", "19.0", "--output", str(tmp_path / "image")]
    assert CliRunner().invoke(app, pull).exit_code == 0
    assert CliRunner().invoke(app, [*pull, "--require-current"]).exit_code == 1
    release.publish_new()
    assert CliRunner().invoke(app, [*pull, "--require-current"]).exit_code == 0


@pytest.mark.parametrize(
    ("problem", "advice"),
    [
        (urllib.error.URLError(ssl.SSLCertVerificationError("no local issuer certificate")), "SSL_CERT_FILE"),
        (TimeoutError("timed out"), "HTTPS_PROXY"),
        (urllib.error.HTTPError("https://x/SHA256SUMS.txt", 503, "Unavailable", None, None), "Ask again later"),
        (OSError(28, "No space left on device"), "space on the disk"),
    ],
)
def test_without_data_the_answer_says_what_to_do(tmp_path, monkeypatch, problem, advice):
    def refuse(*_arguments):
        raise problem

    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "1")
    monkeypatch.setattr(snapshot_downloader, "_CHECKSUM_CACHE", {})
    monkeypatch.setattr(snapshot_downloader, "_open", refuse)
    answer = ask(tmp_path, "odoo_search", query="sale")
    assert "could not be downloaded, so there is no answer" in answer and advice in answer
    assert f"`sudoo snapshot pull 19.0 --output {tmp_path}`" in answer


def test_a_version_that_is_here_answers_while_others_download_together(monkeypatch, tmp_path):
    both, go = threading.Barrier(3, timeout=20), threading.Event()

    def download(version: str, folder: Path) -> Path:
        if version != "19.0":
            both.wait()  # until the other one was asked for as well
            assert go.wait(20)
        return folder / version

    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "1")
    monkeypatch.setattr(v2_tools, "download_v4_snapshot", download)
    monkeypatch.setattr(v2_tools, "V4SnapshotDB", lambda path: path.name)
    registry, answers = V4Registry(tmp_path), []
    waiting = threading.Thread(target=lambda: answers.extend(registry.get_dbs("17.0", "18.0")))
    waiting.start()
    both.wait()
    assert (registry.get_db("19.0"), answers) == ("19.0", [])
    go.set()
    waiting.join(20)
    assert answers == ["17.0", "18.0"]


def test_data_of_the_first_revision_still_answers(tmp_path):
    source = Source.with_sales(tmp_path)
    head = "from odoo import fields, models\n"
    thread = "class Thread(models.AbstractModel):\n    _name = 'thread'\n    message = fields.Char()\n    def post(self): ...\n"
    order = "class Order(models.Model):\n    _name = 'order'\n    _inherit = ['thread']\n    partner = fields.Many2one('partner', required=True)\n"
    more = "class Order(models.Model):\n    _inherit = 'order'\n    partner = fields.Many2one(string='Client')\n    def post(self): super().post()\n"
    files = {
        "models/m.py": head + more,
        "views/v.xml": view("form_more", after("partner", "a") + after("date", "b"), "sale.order_form")
        + '<template id="page"><p/></template>'
        '<template id="off" inherit_id="page" active="False"><p position="after"><i/></p></template>',
    }
    source.module("shop", ["sale"], {"models/m.py": head + thread + order})
    source.module("shop_more", ["shop"], files)
    db = source.build(community_only=True)
    db.close()
    make_revision_1(db.path)
    db = V4SnapshotDB(db.path)
    assert fields_of(db.resolve_view("order")) == ["partner", "a", "date", "b"]
    assert "<i/>" not in db.resolve_view("shop_more.page")["arch"]
    fields = db.get_model("order")["fields"]
    partner = fields["partner"]
    assert (partner["comodel_name"], partner["string"], partner["required"]) == ("partner", "Client", True)
    assert fields["message"]["inherited_from"] == "thread"
    assert [entry["source_module"] for entry in db.get_method_stack("order", "post")] == ["shop", "shop_more"]
    for tool, about in {"odoo_view": "target", "odoo_model": "model", "odoo_security": "target"}.items():
        assert "sudoo snapshot pull 19.0" in source.ask(tool, **{about: "order"})
