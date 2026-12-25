"""Read the views of Odoo modules from their XML files, the way Odoo loads them into its database.

Odoo keeps one record per xml_id. A later file can change a part of an existing record, for example
switch it off, and the record keeps its place. The order in which views are created decides the order
in which changes with the same priority are applied, so feed the files in the order Odoo loads them.
"""

from __future__ import annotations

import json
import re
from typing import Any

from lxml import etree

VIEW_COLUMNS = (
    "xml_id",
    "bare_id",
    "model",
    "view_type",
    "inherit_id",
    "priority",
    "source_module",
    "load_rank",
    "file_path",
    "line_no",
    "arch",
    "field_refs_json",
    "name",
    "mode",
    "active",
    "seq",
)

# Records of these models come with a view of their own, and Odoo derives its external id from theirs.
_PAGE_MODELS = ("website.page", "website.controller.page")

_RE_LITERAL = re.compile(r"\s*['\"]([\w. -]+)['\"]\s*")
_RE_REF = re.compile(r"ref\(\s*['\"]([^'\"]+)['\"]\s*\)")


class ViewCollector:
    """Collects the views of all modules and gives one row per view for the index."""

    def __init__(self) -> None:
        self._views: dict[str, dict[str, Any]] = {}

    def add_file(self, root: etree._Element, module: str, load_rank: int, file_path: str) -> None:
        """Add the views of one XML file, in the order in which they are written."""
        for node in view_nodes(root):
            parent = node.getparent()
            bare_id = view_id(node)
            if not bare_id or parent is None or parent.tag not in ("odoo", "openerp", "data"):
                continue
            values = read_view(node, module)
            place = {"file_path": file_path, "line_no": node.sourceline or 0}
            xml_id = qualify_xml_id(bare_id, module)
            view = self._views.setdefault(
                xml_id,
                {"xml_id": xml_id, "bare_id": bare_id, "source_module": module, "load_rank": load_rank, **place},
            )
            view.update(values)
            if "arch" in values:
                view.update(place)

    def rows(self) -> list[tuple[Any, ...]]:
        defaults = {
            "model": "",
            "inherit_id": "",
            "priority": 16,
            "field_refs_json": "[]",
            "name": "",
            "active": 1,
            "arch": "<data/>",  # a separate copy that is the same as the original has no XML of its own
        }
        rows: list[tuple[Any, ...]] = []
        for view in self._views.values():
            if "arch" not in view and not view["xml_id"].startswith(f"{view['source_module']}."):
                continue  # a change to a record of a module that is not part of this source tree
            row = {**defaults, **view, "view_type": self._type_of(view), "seq": len(rows)}
            if not row["inherit_id"]:
                row["mode"] = "primary"
            row.setdefault("mode", "extension")
            rows.append(tuple(row[column] for column in VIEW_COLUMNS))
        return rows

    def _type_of(self, view: dict[str, Any]) -> str:
        """The type that is written down, else the one of the view it changes, else its outermost tag."""
        seen: set[str] = set()
        current: dict[str, Any] | None = view
        while current and current["xml_id"] not in seen:
            if current.get("view_type"):
                return current["view_type"]
            if not current.get("inherit_id"):
                return current.get("root_tag", "")
            seen.add(current["xml_id"])
            current = self._views.get(current["inherit_id"])
        return ""


def view_nodes(root: etree._Element) -> list[etree._Element]:
    """The elements of a file that make or change a view, in the order in which they are written."""
    return [
        node
        for node in root.iter("template", "record")
        if node.tag == "template" or node.get("model") == "ir.ui.view" or _brings_own_view(node)
    ]


def _brings_own_view(record: etree._Element) -> bool:
    """A web page has its content in a view. Odoo creates that view when the page does not name one."""
    if record.get("model") not in _PAGE_MODELS:
        return False
    names = {item.get("name") for item in record.findall("field")}
    return "arch" in names and "view_id" not in names


def view_id(node: etree._Element) -> str:
    """The external id of the view an element makes, as it is written, so perhaps without the module."""
    written = (node.get("id") or "").strip()
    return f"{written}_ir_ui_view" if written and node.get("model") in _PAGE_MODELS else written


def read_view(node: etree._Element, module: str) -> dict[str, Any]:
    """The values that an element from `view_nodes` sets. What it leaves out is not in the result."""
    if node.tag == "template":
        return _template_values(node, module)
    values = _record_values(node, module)
    return {"view_type": "qweb", **values} if node.get("model") in _PAGE_MODELS else values


def qualify_xml_id(xml_id: str, module: str) -> str:
    return xml_id if "." in xml_id else f"{module}.{xml_id}"


def _to_int(text: str | None, default: int) -> int:
    try:
        return int((text or "").strip())
    except ValueError:
        return default


def _template_values(template: etree._Element, module: str) -> dict[str, Any]:
    """`<template id="..." inherit_id="...">` is the short way to write a QWeb view."""
    values: dict[str, Any] = {
        "view_type": "qweb",
        "name": template.get("name") or template.get("id"),
        "arch": etree.tostring(template, encoding="unicode", with_tail=False),
    }
    if template.get("inherit_id"):
        values["inherit_id"] = qualify_xml_id(template.get("inherit_id").strip(), module)
    if template.get("priority"):
        values["priority"] = _to_int(template.get("priority"), 16)
    if template.get("primary") == "True":
        values["mode"] = "primary"
    if template.get("active") in ("True", "False"):
        values["active"] = int(template.get("active") == "True")
    if module.startswith("theme_"):
        values["active"] = 0  # only used on a website that has chosen this theme
    return values


def _record_values(record: etree._Element, module: str) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for item in record.findall("field"):
        name = item.get("name")
        # A plain value is written as text or as eval="...", and both are common.
        text = (item.get("eval") or item.text or "").strip()
        if name in ("name", "model"):
            literal = _RE_LITERAL.fullmatch(item.get("eval") or "")
            values[name] = literal.group(1) if literal else (item.text or "").strip()
            if name == "model":
                # Only Odoo itself can work out something like eval="obj().model".
                values["has_computed_model"] = bool(item.get("eval")) and not literal
        elif name == "type":
            values["view_type"] = text.strip("'\"")
        elif name == "mode":
            values["mode"] = text.strip("'\"")
        elif name == "priority":
            values["priority"] = _to_int(text, 16)
        elif name == "active":
            values["active"] = int(text.lower() not in ("", "0", "false", "none"))
        elif name == "inherit_id":
            ref = _RE_REF.search(item.get("eval") or "")
            parent = (item.get("ref") or (ref.group(1) if ref else "")).strip()
            values["inherit_id"] = qualify_xml_id(parent, module) if parent else ""
        elif name == "arch":
            values["arch"] = etree.tostring(item, encoding="unicode", with_tail=False)
            values["root_tag"] = next((child.tag for child in item if isinstance(child.tag, str)), "")
            references = dict.fromkeys(node.get("name") for node in item.iterdescendants("field") if node.get("name"))
            values["field_refs_json"] = json.dumps(list(references)[:120], separators=(",", ":"))
    return values
