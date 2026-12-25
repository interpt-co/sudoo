"""One rule about writing Odoo code, and the versions it is true for."""

from __future__ import annotations

from dataclasses import dataclass


def _ver_num(v: str) -> float:
    s = v.strip()
    if s.isdigit():
        s = f"{s}.0"
    try:
        return float(s)
    except ValueError:
        return 0.0


@dataclass(frozen=True)
class GotchaRule:
    """A concrete, version-scoped Odoo pitfall or best-practice rule."""

    id: str
    title: str
    severity: str  # critical | warning | tip
    topics: tuple[str, ...]
    min_version: str = "16.0"
    max_version: str = "99.0"
    models: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    summary: str = ""
    wrong: str = ""
    right: str = ""
    do: str = ""  # what to write in these versions, in one line
    before: str = ""  # what to write in the versions before min_version, in one line
    code: tuple[str, ...] = ()  # what stands in a file that still has the old form
    maybe: tuple[str, ...] = ()  # what can be the old form, and right code as well
    xpath: str = ""  # finds the old form in the XML of a view

    def applies_to(self, version: str) -> bool:
        vn = _ver_num(version)
        return _ver_num(self.min_version) <= vn <= _ver_num(self.max_version)
