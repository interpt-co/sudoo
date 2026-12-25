"""The lists of what changed between two Odoo versions say what is true in the real versions."""

from __future__ import annotations

import itertools
import json

from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges
from tests.test_knowledge.version_facts import FACTS_FILE, VERSIONS, named_fields, named_models, steps

FACTS = json.loads(FACTS_FILE.read_text())


def missing(names: list[tuple[str, str]], version: str) -> list[str]:
    return [name for kind, name in names if version not in FACTS[kind][name]]


def gone(changes: VersionChanges) -> list[tuple[str, str]]:
    return [
        *(("fields", f"{r.model}:{r.old}") for r in changes.field_renames),
        *(("fields", f"{r.model}:{r.field}") for r in changes.field_removals),
        *(("models", r.old) for r in changes.model_renames),
        *(("models", r.model) for r in changes.model_removals),
        *(("modules", m.old) for m in changes.module_merges),
        *(("modules", m.module) for m in changes.module_removals),
    ]


def test_facts_cover_everything_the_lists_name():
    """Run `python -m tests.test_knowledge.version_facts` after a change to a list."""
    assert named_models(steps()) == set(FACTS["models"])
    assert {f"{model}:{field}" for model, field in named_fields(steps())} == set(FACTS["fields"])


def test_every_upgrade_names_what_is_gone_and_what_to_use_instead():
    for old, new in itertools.combinations(VERSIONS, 2):
        changes = KnowledgeLoader().load(old, new)
        there = [
            *(("fields", f"{r.model}:{r.new}") for r in changes.field_renames),
            *(("models", r.new) for r in changes.model_renames),
            *(("modules", m.new) for m in changes.module_merges),
        ]
        names = gone(changes)
        assert missing(there, new) == [], (old, new)
        assert missing(names, new) == [name for _, name in names], (old, new)


def test_every_step_is_complete_and_starts_from_what_was_there():
    for step in steps():
        old, new = step.from_version, step.to_version
        assert missing(gone(step), old) == [], (old, new)
        lost = {name for name, versions in FACTS["modules"].items() if old in versions and new not in versions}
        assert lost == {name for kind, name in gone(step) if kind == "modules"}
        back = [("fields", f"{r.model}:{r.field}") for r in step.field_returns]
        back += [("modules", r.module) for r in step.module_returns]
        assert missing(back, new) == [] and missing(back, old) == [name for _, name in back], (old, new)
