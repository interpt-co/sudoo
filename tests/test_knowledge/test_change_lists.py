"""The change lists say what is true in the real Odoo versions, and every tool says when a list is missing."""

from __future__ import annotations

import itertools
import json

import pytest

from sudoo.knowledge.loader import KnowledgeLoader
from tests.test_knowledge.version_facts import FACTS_FILE, VERSIONS, named_fields, named_models, steps

FACTS = json.loads(FACTS_FILE.read_text())
STEPS = {(step.from_version, step.to_version): step for step in steps()}


def _exists(kind: str, name: str, version: str) -> bool:
    return version in FACTS[kind][name]


def _wrong(step) -> list[str]:
    """Every claim of a list that is not what the two versions have."""
    old, new = step.from_version, step.to_version
    claims = [
        *(("fields", f"{r.model}:{r.old}", old, new) for r in step.field_renames),
        *(("fields", f"{r.model}:{r.field}", old, new) for r in step.field_removals),
        *(("models", r.old, old, new) for r in step.model_renames),
        *(("models", r.model, old, new) for r in step.model_removals),
        *(("modules", m.old, old, new) for m in step.module_merges),
        *(("modules", m.module, old, new) for m in step.module_removals),
        *(("fields", f"{r.model}:{r.field}", new, old) for r in step.field_returns),
        *(("modules", r.module, new, old) for r in step.module_returns),
    ]
    wrong = [f"{name} is not in {old}" for kind, name, old, _ in claims if not _exists(kind, name, old)]
    wrong += [f"{name} is also in {new}" for kind, name, _, new in claims if _exists(kind, name, new)]
    targets = [
        *(("fields", f"{r.model}:{r.new}") for r in step.field_renames),
        *(("models", r.new) for r in step.model_renames),
        *(("modules", m.new) for m in step.module_merges),
    ]
    return wrong + [f"{name} is not in {new}" for kind, name in targets if not _exists(kind, name, new)]


def test_facts_cover_everything_the_lists_name():
    """Run `python -m tests.test_knowledge.version_facts` after a change to a list."""
    assert named_models(STEPS.values()) == set(FACTS["models"])
    assert {f"{model}:{field}" for model, field in named_fields(STEPS.values())} == set(FACTS["fields"])


@pytest.mark.parametrize("step", STEPS.values(), ids=lambda s: f"{s.from_version}-{s.to_version}")
def test_list_is_true(step):
    assert _wrong(step) == []


@pytest.mark.parametrize("step", STEPS.values(), ids=lambda s: f"{s.from_version}-{s.to_version}")
def test_list_names_every_module_that_is_gone(step):
    gone = {
        name
        for name, versions in FACTS["modules"].items()
        if step.from_version in versions and step.to_version not in versions
    }
    assert gone == {m.old for m in step.module_merges} | {m.module for m in step.module_removals}


@pytest.mark.parametrize(("old", "new"), [p for p in itertools.combinations(VERSIONS, 2) if p not in STEPS])
def test_a_longer_upgrade_is_true_at_its_end(old, new):
    changes = KnowledgeLoader().load(old, new)
    gone = [
        *(("fields", f"{r.model}:{r.old}") for r in changes.field_renames),
        *(("fields", f"{r.model}:{r.field}") for r in changes.field_removals),
        *(("models", r.old) for r in changes.model_renames),
        *(("models", r.model) for r in changes.model_removals),
        *(("modules", m.old) for m in changes.module_merges),
        *(("modules", m.module) for m in changes.module_removals),
    ]
    there = [
        *(("fields", f"{r.model}:{r.new}") for r in changes.field_renames),
        *(("models", r.new) for r in changes.model_renames),
        *(("modules", m.new) for m in changes.module_merges),
    ]
    assert [name for kind, name in gone if _exists(kind, name, new)] == []
    assert [name for kind, name in there if not _exists(kind, name, new)] == []
