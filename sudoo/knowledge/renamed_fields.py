"""What to use instead of a field that Odoo renamed or removed.

A plain comparison with the snapshot says that a field is gone. The change lists say what to do about it, also when
the snapshot does not know the model.
"""

from __future__ import annotations

from functools import lru_cache

from sudoo.knowledge.loader import KnowledgeLoader, bundled_steps

_FIRST_LIST = 16


@lru_cache(maxsize=8)
def _hints(major: int) -> dict[tuple[str, str], str]:
    if major <= _FIRST_LIST:
        return {}
    changes = KnowledgeLoader().load(f"{_FIRST_LIST}.0", f"{major}.0")
    hints = {(r.model, r.field): f"{r.note}." for r in changes.field_removals if r.note}
    for r in changes.field_renames:
        hints[r.model, r.old] = f"Use `{r.new}`.{f' {r.note}.' if r.note else ''}"
    return hints


# Every name of a field that Odoo renamed or removed in some version.
RENAMED_NAMES = frozenset(
    name
    for step in bundled_steps()
    for name in (*(r.old for r in step.field_renames), *(r.field for r in step.field_removals))
)


def renamed_field_hint(model: str, field: str, vnum: float) -> str:
    """What to use instead of a field that this Odoo version no longer has, or ""."""
    return _hints(int(vnum)).get((model, field), "")
