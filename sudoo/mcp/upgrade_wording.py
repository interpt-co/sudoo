"""Says a finding of the module check in the language of an upgrade plan.

The check speaks English. The sentences that come up most in an upgrade are recognised here and said again, all
others stay as they are.
"""

from __future__ import annotations

import re
from dataclasses import replace

from sudoo.mcp.sent_modules import Finding
from sudoo.mcp.upgrade_texts import text

_WHAT = {
    "the_field": (
        re.compile(r"[Ff]ield `(?P<name>\w+)` of `(?P<model>[\w.]+)`(?P<why>.*)"),
        re.compile(r"`(?P<model>[\w.]+)` record `[^`]*` sets the field `(?P<name>\w+)`(?P<why>.*)"),
    ),
    "the_place": (re.compile(r"`(?P<name>[^`]+)` finds nothing in `(?P<model>[^`]+)`(?P<why>.*)"),),
    "the_view": (re.compile(r"changes the view `(?P<name>[^`]+)`, but (?P<why>.*)"),),
    "the_model": (
        re.compile(r"model `(?P<name>[\w.]+)`(?P<why>.*)"),
        re.compile(r"`<\w+ model=\"(?P<name>[\w.]+)\">`(?P<why>.*)"),
    ),
}
_GONE = re.compile(r"does not exist in|no longer has")
_ELSEWHERE = re.compile(r"comes from the Odoo module `(\w+)`")
_RENAMED = re.compile(r"Renamed to `(\w+)`")


def _recognise(message: str) -> tuple[str, dict[str, str]]:
    """What a sentence of the check is about, or "" when it is none of the usual ones."""
    for kind, patterns in _WHAT.items():
        for pattern in patterns:
            if match := pattern.search(message):
                return kind, match.groupdict()
    return "", {}


def in_language(lang: str, finding: Finding, to: str, detail: str = "") -> Finding:
    """The finding in ``lang``. ``detail`` is the text of a known change that the finding is about, if there is one."""
    kind, found = _recognise(finding.message)
    if not kind:
        return finding
    what = text(lang, kind, name=found["name"], model=found.get("model", ""))
    if _GONE.search(found["why"]):
        renamed = _RENAMED.match(finding.fix) if kind == "the_field" else None
        if renamed and not detail:
            new, model = renamed.group(1), f"`{found['model']}`"
            detail = text(lang, "renamed", old=found["name"], new=new, model=model, to=to)
        title, fix = text(lang, "is_gone", what=what, to=to), detail or text(lang, "change_it")
    elif home := _ELSEWHERE.search(found["why"]):
        title = text(lang, "is_elsewhere", what=what, home=home.group(1), to=to)
        fix = text(lang, "add_module", home=home.group(1))
    elif "was not found" in found["why"]:
        title, fix = text(lang, "is_unsure", what=what, to=to), text(lang, "look_first")
    else:
        return finding
    return replace(finding, message=title, fix=fix)
