"""What to use instead of a field or a module that Odoo renamed or removed.

A plain comparison with the snapshot says that something is gone. The change lists say what to do about it, also when
the snapshot does not know the model.
"""

from __future__ import annotations

from functools import lru_cache

from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges, bundled_steps, changed_modules

_FIRST_LIST = 16


@lru_cache(maxsize=8)
def _changes(major: int) -> VersionChanges:
    """Everything that changed up to a version, since the oldest one with a list."""
    if major <= _FIRST_LIST:
        return VersionChanges()
    return KnowledgeLoader().load(f"{_FIRST_LIST}.0", f"{major}.0")


@lru_cache(maxsize=8)
def _hints(major: int) -> dict[tuple[str, str], tuple[str, str]]:
    changes = _changes(major)
    hints = {(r.model, r.field): (f"{r.note}.", r.enterprise) for r in changes.field_removals if r.note}
    for r in changes.field_renames:
        hints[r.model, r.old] = f"Use `{r.new}`.{f' {r.note}.' if r.note else ''}", r.enterprise
    return hints


# Every name of a field that Odoo renamed or removed in some version.
RENAMED_NAMES = frozenset(
    name
    for step in bundled_steps()
    for name in (*(r.old for r in step.field_renames), *(r.field for r in step.field_removals))
)


def renamed_field_hint(model: str, field: str, vnum: float) -> tuple[str, str] | None:
    """What to use instead of a field that Odoo no longer has, and the Enterprise module that still has it, if any."""
    return _hints(int(vnum)).get((model, field))


def gone_module(name: str, vnum: float) -> tuple[str, str] | None:
    """What happened to a module that Odoo no longer has under this name, and what to do. None for any other name."""
    changes = changed_modules(_changes(int(vnum)))
    return next(((f"{what} {since}", instead) for module, what, since, instead in changes if module == name), None)
