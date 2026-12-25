"""Look up in real Odoo versions what the change lists claim.

`python -m tests.test_knowledge.version_facts [folder]` reads the Community snapshots (`sudoo snapshot pull --all`) and
writes version_facts.json: in which versions each model, field and module exists that a change list names. The tests
compare the lists with that file, so they need no snapshots. CI writes the file again and fails when it is different.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Iterable
from pathlib import Path

from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges

FACTS_FILE = Path(__file__).with_name("version_facts.json")
VERSIONS = ("16.0", "17.0", "18.0", "19.0", "20.0")


def steps() -> list[VersionChanges]:
    return [KnowledgeLoader().load(old, new) for old, new in zip(VERSIONS, VERSIONS[1:], strict=False)]


def named_models(changes: Iterable[VersionChanges]) -> set[str]:
    names: set[str] = set()
    for step in changes:
        names |= {name for r in step.model_renames for name in (r.old, r.new)}
        names |= {r.model for r in (*step.model_removals, *step.field_renames, *step.field_removals)}
        names |= {model for rule in step.rules for model in rule.models}
    return names


def named_fields(changes: Iterable[VersionChanges]) -> set[tuple[str, str]]:
    names: set[tuple[str, str]] = set()
    for step in changes:
        names |= {(r.model, name) for r in step.field_renames for name in (r.old, r.new)}
        names |= {(r.model, r.field) for r in step.field_removals}
    return names


def _has_field(db: sqlite3.Connection, model: str, field: str, seen: frozenset[str] = frozenset()) -> bool:
    """Whether the model has the field itself, from a mixin, or from the record it is built on."""
    if db.execute("SELECT 1 FROM model_fields WHERE model_name = ? AND field_name = ?", (model, field)).fetchone():
        return True
    row = db.execute("SELECT inherit_chain_json, inherits_map_json FROM models WHERE name = ?", (model,)).fetchone()
    parents = {*json.loads(row[0]), *json.loads(row[1])} - seen - {model} if row else set()
    return any(_has_field(db, parent, field, seen | {model}) for parent in parents)


def collect(folder: Path) -> dict[str, dict[str, list[str]]]:
    changes = steps()
    facts: dict[str, dict[str, list[str]]] = {
        "models": {name: [] for name in sorted(named_models(changes))},
        "fields": {f"{model}:{field}": [] for model, field in sorted(named_fields(changes))},
        "modules": {},
    }
    for version in VERSIONS:
        db = sqlite3.connect(f"file:{folder / f'{version}.sqlite'}?mode=ro", uri=True)
        if db.execute("SELECT 1 FROM modules WHERE edition = 'enterprise'").fetchone():
            sys.exit(
                f"{folder} has Enterprise data. Pull the Community snapshots into another folder and name it here."
            )
        models = {name for (name,) in db.execute("SELECT name FROM models")}
        for name in facts["models"].keys() & models:
            facts["models"][name].append(version)
        for key, found in facts["fields"].items():
            if _has_field(db, *key.split(":")):
                found.append(version)
        for (name,) in db.execute("SELECT name FROM modules WHERE name NOT LIKE 'test%' ORDER BY name"):
            facts["modules"].setdefault(name, []).append(version)
        db.close()
    return facts


if __name__ == "__main__":
    source = Path(sys.argv[1] if len(sys.argv) > 1 else "~/.cache/sudoo/snapshots_v4").expanduser()
    lines = json.dumps(collect(source), indent=1, sort_keys=True)
    FACTS_FILE.write_text(lines.replace('\n   "', ' "').replace('"\n  ]', '" ]') + "\n")
    print(f"Wrote {FACTS_FILE}")
