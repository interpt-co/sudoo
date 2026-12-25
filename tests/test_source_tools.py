"""Reading and searching a local copy of the Odoo source."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.view_tree import ask

ORDER = "odoo/addons/sale/models/sale_order.py"
FILES = {
    ORDER: "class SaleOrder(models.Model):\n    def action_confirm(self):\n        return super().action_confirm()\n",
    "odoo/addons/account/models/move.py": "\n".join(f"def button_{n}(self) -> str: ..." for n in range(30)),
}


@pytest.fixture
def source(tmp_path, monkeypatch) -> Path:
    """The folder of one version. The setting names a link to the folder above it."""
    folder = tmp_path / "src" / "19.0"
    for name, text in FILES.items():
        (folder / name).parent.mkdir(parents=True)
        (folder / name).write_text(text, encoding="utf-8")
    (tmp_path / "linked").symlink_to(tmp_path / "src")
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(tmp_path / "linked"))
    return folder


def search(pattern: str, **arguments) -> str:
    return ask(Path("nowhere"), "odoo_search_source", pattern=pattern, **arguments)


def read(path: str, **arguments) -> str:
    return ask(Path("nowhere"), "odoo_read_source", path=path, **arguments)


def test_only_files_of_this_version_are_read(source):
    secret = source.parent / "19.0-client"
    secret.mkdir()
    (secret / "secret.py").write_text("secret = 1\n")
    (source / "odoo" / "way_out").symlink_to(secret)
    for path in ("../19.0-client/secret.py", "odoo/way_out/secret.py"):
        assert "secret = 1" not in read(path) and "escapes" in read(path), path
        assert "Invalid scope" in search("secret", scope=path), path
    assert "File not found" in read(str(secret / "secret.py"))
    assert "2:     def action_confirm(self):\n3: " in read(ORDER, start_line=2, end_line=3)


@pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep is not installed")
def test_a_search_never_says_that_something_is_missing_when_it_did_not_look(source, monkeypatch):
    for pattern in (r"def action_\w+\(", "def action_confirm(", "action_confirm(self):\n        return"):
        assert f"{ORDER}:" in search(pattern), pattern
    assert "button_" in search("-> str")
    assert "No source matches" in search(r"no_such_function\(")
    for pattern in ("def (action_confirm|action_cancel)(", "no_such_function("):
        answer = search(pattern)
        assert answer.startswith("Error: ") and "is not a valid regular expression" in answer, pattern
    assert search("action_confirm", file_glob="[").startswith("Error: The search could not be completed")
    many = search("def button_")
    assert many.count("move.py:") == 3 and "more matches than the 3 lines per file" in many
    monkeypatch.setenv("PATH", "")
    assert "ripgrep" in search("action_confirm")
    monkeypatch.setenv("ODOO_SOURCE_PATH", str(source / "gone"))
    for answer in (search("x"), read("x")):
        assert "ODOO_SOURCE_PATH is" in answer and "which is not a folder" in answer
