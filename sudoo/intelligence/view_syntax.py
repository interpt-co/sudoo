"""What an Odoo version refuses in the XML of a view, whatever screen the view belongs to."""

from __future__ import annotations

import re

from lxml import etree

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.knowledge.playbooks import _ver_num

# Odoo translates these attributes, so a change cannot use them to say which element it means.
_TRANSLATED = [
    "add-label",
    "alt",
    "aria-keyshortcuts",
    "aria-label",
    "aria-placeholder",
    "aria-roledescription",
    "aria-valuetext",
    "avg",
    "cancel-label",
    "confirm",
    "confirm-label",
    "data-tooltip",
    "help",
    "label",
    "placeholder",
    "string",
    "sum",
    "title",
    "value_label",
]
# The ones that not every version translates, with the first and the last version that does.
_TRANSLATED_IN = {
    "confirm-title": (17.0, 99.0),
    "data-editor-message": (16.0, 17.0),
    "text": (16.0, 18.0),
    "value": (16.0, 18.0),
}


def translated_attribute(change: etree._Element, version: str) -> str:
    """The translated attribute that a change finds its place with, or "" when it uses none."""
    names = _TRANSLATED + [n for n, (first, last) in _TRANSLATED_IN.items() if first <= _ver_num(version) <= last]
    names += [f"t-attf-{name}" for name in names if name not in ("text", "value")]
    if change.tag != "xpath":
        return next((name for name in names if change.get(name)), "")
    # The longest name first, because @confirm-label is not @confirm.
    pattern = "|".join(sorted(names, key=len, reverse=True))
    used = re.search(rf"@({pattern})\b", change.get("expr") or "")
    return used.group(1) if used else ""


def check_syntax(rel: str, node: etree._Element, arch: etree._Element, version: str, report: ModuleCheckReport) -> None:
    """Report tags and attributes that this Odoo version does not know, or not any more."""
    found: dict[str, list[int]] = {}
    for element in arch.iterdescendants(etree.Element):
        changed = element.get("name") if element.tag == "attribute" and (element.text or element.get("add")) else None
        if element.tag in ("tree", "list"):
            found.setdefault(element.tag, []).append(element.sourceline)
        # Odoo refuses these attributes also when they are empty.
        if "attrs" in element.attrib or "states" in element.attrib or changed in ("attrs", "states"):
            found.setdefault("attrs", []).append(element.sourceline)
        if element.get("t-name") == "kanban-box":
            found.setdefault("kanban-box", []).append(element.sourceline)

    def tell(kind: str, severity: str, text: str, fix: str) -> None:
        if kind in found:
            lines = ", ".join(str(line) for line in dict.fromkeys(found[kind]))
            message = f"View `{node.get('id') or ''}` {text} (line {lines})."
            report.add(severity, "view", rel, found[kind][0], message, fix)

    vnum = _ver_num(version)
    if vnum >= 18.0:
        tell(
            "tree",
            "critical",
            f"uses the old `<tree>` tag, which Odoo {version} rejects",
            "Replace `<tree>` with `<list>` (including inside xpaths!).",
        )
    else:
        tell(
            "list",
            "critical",
            f"uses the `<list>` tag, which exists only from Odoo 18.0 and not in {version}",
            "Replace `<list>` with `<tree>`.",
        )
    if vnum >= 17.0:
        tell(
            "attrs",
            "critical",
            "uses `attrs` or `states`, which Odoo 17.0 removed",
            'Replace with inline Python expressions: `invisible="..."`, `readonly="..."`, `required="..."`.',
        )
    if vnum >= 19.0:
        tell(
            "kanban-box",
            "critical",
            'uses `t-name="kanban-box"`, which Odoo 19.0 removed: the screen does not open',
            'Use `<t t-name="card">`.',
        )
    elif vnum >= 18.0:
        tell(
            "kanban-box",
            "warning",
            'uses `t-name="kanban-box"`, which still works in Odoo 18.0 but not in 19.0',
            'Nothing has to change now. New screens use `<t t-name="card">`.',
        )
