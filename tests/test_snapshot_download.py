"""Getting the data of an Odoo version: what a person sees when it does not work, and that nothing unchecked is used."""

from __future__ import annotations

import asyncio
import ssl
import threading
import urllib.error
from pathlib import Path

import pytest
from mcp.server.fastmcp import FastMCP

from sudoo.exceptions import SnapshotError
from sudoo.intelligence import snapshot_downloader
from sudoo.mcp import v2_tools
from sudoo.mcp.v2_tools import V4Registry, register_v2_tools
from tests.test_snapshot_revisions import _revision, published, source  # noqa: F401


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Ask a tool as an assistant does, on a computer without any data."""
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "1")
    monkeypatch.setattr(snapshot_downloader, "_CHECKSUM_CACHE", {})
    server = FastMCP("test")
    register_v2_tools(server, V4Registry(tmp_path / "home"))

    def call(tool: str, **arguments: str) -> str:
        result = asyncio.run(server.call_tool(tool, arguments))
        return (result[0] if isinstance(result, tuple) else result)[0].text

    return call


def test_without_internet_the_answer_says_what_to_do(ask, monkeypatch, tmp_path):
    monkeypatch.setenv("SUDOO_SNAPSHOT_BASE_URL", "http://127.0.0.1:9/data")  # nothing answers there
    answer = ask("odoo_model", model="sale.order", version="19.0")
    assert "could not be downloaded, so there is no answer" in answer
    assert "http://127.0.0.1:9/data/19.0.sqlite.gz" in answer
    assert str(tmp_path / "home") in answer
    pull = f"`sudoo snapshot pull 19.0 --output {tmp_path / 'home'}`"  # a terminal does not know the server's folder
    for help_ in ("internet connection", "HTTPS_PROXY", pull, "SUDOO_SNAPSHOT_BASE_URL"):
        assert help_ in answer


@pytest.mark.parametrize(
    ("problem", "advice"),
    [
        (
            urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer certificate")),
            "SSL_CERT_FILE",
        ),
        (TimeoutError("timed out"), "HTTPS_PROXY"),
        (ConnectionResetError("Connection reset by peer"), "HTTPS_PROXY"),
        (urllib.error.HTTPError("https://x/SHA256SUMS.txt", 503, "Unavailable", None, None), "Ask again later"),
        (OSError(28, "No space left on device"), "space on the disk"),
    ],
)
def test_the_advice_fits_the_problem(ask, monkeypatch, problem, advice):
    def refuse(*_arguments):
        raise problem

    monkeypatch.setattr(snapshot_downloader, "_open", refuse)
    answer = ask("odoo_search", query="sale", version="19.0")
    assert advice in answer
    assert "Traceback" not in answer and "urlopen" not in answer


def test_a_download_that_cannot_be_checked_is_refused(published, monkeypatch, tmp_path):  # noqa: F811
    """Without its checksum nobody can tell whether a file is the published one. A second try asks for it again."""
    release, _new, _old = published
    sums = release.previous / "SHA256SUMS.txt"
    text = sums.read_text()
    folder = tmp_path / "home"
    for content in (None, "", text.replace("19.0", "18.0")):
        sums.unlink(missing_ok=True) if content is None else sums.write_text(content)
        snapshot_downloader._CHECKSUM_CACHE.clear()
        with pytest.raises(SnapshotError):
            snapshot_downloader.download_v4_snapshot("19.0", folder)
        assert not folder.exists() or list(folder.iterdir()) == []
    sums.write_text(text)
    snapshot_downloader._CHECKSUM_CACHE.clear()
    assert _revision(snapshot_downloader.download_v4_snapshot("19.0", folder)) == 1


def test_a_failed_request_for_the_checksums_is_not_remembered(published, tmp_path):  # noqa: F811
    release, _new, _old = published
    sums = release.previous / "SHA256SUMS.txt"
    text = sums.read_text()
    sums.unlink()
    with pytest.raises(SnapshotError):
        snapshot_downloader.download_v4_snapshot("19.0", tmp_path / "home")
    sums.write_text(text)
    assert snapshot_downloader.download_v4_snapshot("19.0", tmp_path / "home").is_file()


def test_a_damaged_download_is_refused(published, tmp_path):  # noqa: F811
    release, _new, _old = published
    (release.previous / "19.0.sqlite.gz").write_bytes(b"something else")
    with pytest.raises(SnapshotError, match="the file is damaged"):
        snapshot_downloader.download_v4_snapshot("19.0", tmp_path / "home")
    assert list((tmp_path / "home").iterdir()) == []


def test_a_file_that_an_earlier_sudoo_built_is_replaced(published, monkeypatch, tmp_path):  # noqa: F811
    """Its tool sets wrote another format under the same name, and every question ended in an error."""
    import sqlite3

    folder = tmp_path / "home"
    folder.mkdir()
    with sqlite3.connect(folder / "19.0.sqlite") as conn:
        conn.executescript("CREATE TABLE meta (key TEXT, value TEXT); INSERT INTO meta VALUES ('format', 'sqlite-v3');")
    conn.close()
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "0")
    with pytest.raises(ValueError, match="Expected SQLite v4 schema"):
        V4Registry(folder).get_db("19.0")
    assert _revision(snapshot_downloader.download_v4_snapshot("19.0", folder)) == 1


def test_a_comparison_gets_both_versions_at_the_same_time(monkeypatch, tmp_path):
    both = threading.Barrier(2, timeout=10)

    def download(version: str, folder: Path) -> Path:
        both.wait()
        return folder / version

    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "1")
    monkeypatch.setattr(v2_tools, "download_v4_snapshot", download)
    monkeypatch.setattr(v2_tools, "V4SnapshotDB", lambda path: path.name)
    assert V4Registry(tmp_path).get_dbs("18.0", "19.0") == ["18.0", "19.0"]


def test_a_version_that_is_here_answers_while_another_one_downloads(monkeypatch, tmp_path):
    started, go = threading.Event(), threading.Event()

    def download(version: str, folder: Path) -> Path:
        if version == "18.0":
            started.set()
            assert go.wait(10)
        return folder / version

    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "1")
    monkeypatch.setattr(v2_tools, "download_v4_snapshot", download)
    monkeypatch.setattr(v2_tools, "V4SnapshotDB", lambda path: path.name)
    registry, answers = V4Registry(tmp_path), []
    waiting = [threading.Thread(target=lambda: answers.append(registry.get_db("18.0"))) for _ in range(2)]
    for thread in waiting:
        thread.start()
    assert started.wait(10)
    assert registry.get_db("19.0") == "19.0"
    assert answers == []
    go.set()
    for thread in waiting:
        thread.join(10)
    assert answers == ["18.0", "18.0"]


def test_what_has_arrived_is_known_during_the_download(published, monkeypatch, tmp_path):  # noqa: F811
    seen = []

    class Watched(dict):
        def __setitem__(self, version, part):
            super().__setitem__(version, part)
            seen.append((version, part))

    monkeypatch.setattr(snapshot_downloader, "_ARRIVED", Watched())
    snapshot_downloader.download_v4_snapshot("19.0", tmp_path / "home")
    assert seen[0] == ("19.0", 0.0) and seen[-1] == ("19.0", 1.0)
    assert snapshot_downloader.running_downloads() == {}


def test_older_data_is_renewed_before_the_first_question(published, monkeypatch):  # noqa: F811
    release, new, old = published
    release.publish(release.current, new)
    monkeypatch.setenv("SUDOO_AUTO_DOWNLOAD", "1")
    V4Registry(old.parent).renew_old_data()
    assert _revision(old) == _revision(new)
