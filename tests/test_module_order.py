"""The order in which Odoo loads modules decides which override runs first."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.view_tree import Source


@pytest.mark.parametrize(
    ("version", "order"),
    [
        ("18.0", ["base", "a", "b", "c_ext", "test_a", "z_ext"]),
        ("19.0", ["base", "a", "test_a", "b", "c_ext", "z_ext"]),
    ],
)
def test_modules_load_by_distance_from_base_and_then_by_name(tmp_path: Path, version: str, order: list[str]):
    source = Source(tmp_path)
    code = "from odoo import models\nclass A(models.Model):\n    _inherit = 'a.model'\n    def go(self):\n        return super().go()\n"
    source.module("base", [])
    source.module("z_ext", ["a"], {"models/m.py": code})
    source.module("c_ext", ["b"], {"models/m.py": code})
    source.module("a", ["base"])
    source.module("b", [])
    source.module("test_a", ["a"])
    db = source.build(version)
    rows = db._conn.execute("SELECT name FROM modules ORDER BY load_rank")
    assert [row["name"] for row in rows] == order
    assert [entry["source_module"] for entry in db.get_method_stack("a.model", "go")] == ["c_ext", "z_ext"]
