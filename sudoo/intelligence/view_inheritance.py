"""Work out what an Odoo screen looks like after all modules have changed it.

An Odoo view is a base XML document plus many small views that change it. This module knows which
changes belong to a screen, in which order they are applied, and what every kind of change does. It
follows the behaviour described in the "View inheritance" chapter of the Odoo documentation and is
written from scratch: Odoo is LGPL-3 and sudoo is MIT, so do not copy Odoo code into this file.

It works on XML only and knows nothing about the snapshot files, so the store, the module check and
the older snapshot tools can all use it.
"""

from __future__ import annotations

import copy
import re
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from lxml import etree

# Attributes that hold a Python expression: `add` and `remove` join them with "and" or "or".
_EXPRESSION_ATTRIBUTES = frozenset({"readonly", "required", "invisible", "column_invisible", "t-if", "t-elif"})
# These versions treat an expression like any other list of values, so they write no parentheses.
_VERSIONS_WITHOUT_EXPRESSIONS = ("16.0", "17.0")

# %(module.xml_id)d stands for the id of another record. Without a module it means the module of the view.
_SHORT_REFERENCE = re.compile(r"(?<!%)%\((\w+)\)([ds])")
_BARE_REFERENCE = re.compile(r"=\s*(%\([\w.]+\)d)")

_PARSER = etree.XMLParser(remove_blank_text=True, remove_comments=True, remove_pis=True)


class ViewChangeError(ValueError):
    """A change that Odoo would refuse, with the reason in plain words."""


# ---------------------------------------------------------------------------
# XPath with Odoo's own hasclass()
# ---------------------------------------------------------------------------


def _hasclass(context: Any, *classes: str) -> bool:
    """`hasclass('a', 'b')` is true for a node that has all these CSS classes."""
    return set(classes) <= set((context.context_node.get("class") or "").split())


etree.FunctionNamespace(None)["hasclass"] = _hasclass


def find_nodes(root: etree._Element, expr: str) -> list[Any]:
    """Evaluate an XPath as Odoo does, including `hasclass()`. Raises etree.XPathError when it is not valid."""
    # Odoo puts a number in the place of %(module.xml_id)d, so it also works without quotes.
    result = etree.ETXPath(_BARE_REFERENCE.sub(r"='\1'", expr))(root)
    return result if isinstance(result, list) else []


# ---------------------------------------------------------------------------
# Reading the stored XML of one view
# ---------------------------------------------------------------------------


def parse_arch(arch: str, xml_id: str = "") -> etree._Element | None:
    """Turn the stored source of a view into the XML that Odoo works with, or None when it cannot be read.

    Accepts plain XML, a `<field name="arch">` element and a `<template>` element. Several changes next to
    each other come back inside one `<data>` element.
    """
    if not arch or not arch.strip():
        return None
    module = xml_id.partition(".")[0]
    if module:
        arch = _SHORT_REFERENCE.sub(rf"%({module}.\1)\2", arch)
    try:
        root = etree.fromstring(arch.encode("utf-8"), _PARSER)
    except etree.XMLSyntaxError:
        try:
            root = etree.fromstring(f"<data>{arch}</data>".encode(), _PARSER)
        except etree.XMLSyntaxError:
            return None
    if root.tag == "field" and root.get("name") == "arch":
        return _single_root(root)
    if root.tag == "template":
        return _template_arch(root, xml_id)
    return root


def _single_root(arch_field: etree._Element) -> etree._Element | None:
    nodes = list(arch_field)
    if len(nodes) == 1:
        # A copy stands alone, so that /form is an absolute path to it.
        return copy.deepcopy(nodes[0])
    if not nodes:
        return None
    data = etree.Element("data")
    data.extend(nodes)
    return data


def _template_arch(template: etree._Element, xml_id: str) -> etree._Element:
    """A `<template>` is short for a QWeb view: `<t t-name="...">`, or `<data>` when it changes another one."""
    for name in ("id", "forcecreate", "context", "groups"):
        template.attrib.pop(name, None)
    if not template.get("inherit_id"):
        template.tag = "t"
        if xml_id:
            template.set("t-name", xml_id)
        return template
    template.tag = "data"
    if template.get("primary") == "True" and xml_id:
        rename = etree.SubElement(template, "xpath", expr=".", position="attributes")
        etree.SubElement(rename, "attribute", name="t-name").text = xml_id
    return template


def format_arch(root: etree._Element) -> str:
    return etree.tostring(root, encoding="unicode", pretty_print=True)


# ---------------------------------------------------------------------------
# Applying the changes of one view
# ---------------------------------------------------------------------------


def describe_change(change: etree._Element) -> str:
    """The opening tag of a change, to name it in a message."""
    attributes = "".join(f' {name}="{value}"' for name, value in change.attrib.items())
    return f"<{change.tag}{attributes}>"


def find_target(root: etree._Element, change: etree._Element) -> etree._Element | None:
    """The element a change points at, or None when the screen has no such element."""
    if change.tag == "xpath":
        try:
            nodes = find_nodes(root, change.get("expr") or "")
        except etree.XPathError as exc:
            raise ViewChangeError(f"invalid XPath: {exc}") from exc
        return nodes[0] if nodes and isinstance(nodes[0], etree._Element) else None
    if change.tag == "field":
        wanted = {"name": change.get("name")}
    else:
        wanted = {name: value for name, value in change.attrib.items() if name != "position"}
    for node in root.iter(change.tag):
        if all(node.get(name) == value for name, value in wanted.items()):
            return node
    return None


def apply_changes(root: etree._Element, changes: etree._Element, version: str = "") -> tuple[etree._Element, list[str]]:
    """Apply all changes of one view to a screen, as the given Odoo version does it (without one: the newest).

    Returns the root of the changed screen (a change can replace it) and one message for every change
    that Odoo would refuse. Those are left out and the others still apply.
    """
    problems: list[str] = []
    pending = deque([changes])
    while pending:
        change = pending.popleft()
        if not isinstance(change.tag, str):
            continue
        if change.tag == "data":
            pending.extend(change)
            continue
        label = describe_change(change)
        # An element to move can turn out to be missing halfway, so such a change works on a copy of the screen.
        moves = change.find("*[@position='move']") is not None
        try:
            root = _apply_change(copy.deepcopy(root) if moves else root, change, version)
        except ViewChangeError as exc:
            problems.append(f"{label}: {exc}")
    return root, problems


def _apply_change(root: etree._Element, change: etree._Element, version: str) -> etree._Element:
    target = find_target(root, change)
    if target is None:
        raise ViewChangeError("the screen has no such element")
    position = change.get("position") or "inside"
    if position == "attributes":
        _change_attributes(target, change, version)
    elif position == "inside":
        _insert_at_end(root, target, change)
    elif position == "replace" and change.get("mode") == "inner":
        _replace_inside(root, target, change)
    elif position == "replace":
        return _replace(root, target, change)
    elif position in ("before", "after"):
        _insert_beside(root, target, change, position)
    else:
        raise ViewChangeError(f"unknown position '{position}'")
    return root


def _insert_at_end(root: etree._Element, parent: etree._Element, content: etree._Element) -> None:
    marker = etree.SubElement(parent, "marker")
    _insert_before(root, marker, content)
    _take_out(marker)


def _insert_beside(root: etree._Element, target: etree._Element, content: etree._Element, position: str) -> None:
    if target.getparent() is None:
        raise ViewChangeError(f"nothing can go {position} the outermost element")
    if position == "before":
        _insert_before(root, target, content)
        return
    marker = etree.Element("marker")
    marker.tail, target.tail = target.tail, None
    target.addnext(marker)
    _insert_before(root, marker, content)
    _take_out(marker)


def _insert_before(root: etree._Element, marker: etree._Element, content: etree._Element) -> None:
    """Put the text and the elements of ``content`` right before ``marker``."""
    _add_text_before(marker, content.text)
    for child in list(content):
        node, tail = child, child.tail
        if child.get("position") == "move":
            found = find_target(root, child)
            if found is None or found.getparent() is None or found in marker.iterancestors():
                raise ViewChangeError(f"the screen has no element to move for {describe_change(child)}")
            node = found
            if node is not marker:
                _take_out(node)
        if node is not marker:
            node.tail = tail
            marker.addprevious(node)


def _replace(root: etree._Element, target: etree._Element, content: etree._Element) -> etree._Element:
    # An element that holds only "$0" wraps the old element instead of dropping it.
    for holder in content.xpath(".//*[text()='$0']"):
        holder.text = None
        holder.append(copy.deepcopy(target))
    if target.getparent() is not None:
        content.text = None
        _insert_before(root, target, content)
        target.getparent().remove(target)
        return root
    if not len(content):
        raise ViewChangeError("the outermost element cannot be removed")
    new_root = copy.deepcopy(content[0])
    new_root.tail = None
    if target.get("t-name"):
        new_root.set("t-name", target.get("t-name"))
    return new_root


def _replace_inside(root: etree._Element, target: etree._Element, content: etree._Element) -> None:
    # The old content goes last, so that the new content can keep a part of it with position="move".
    marker = etree.Element("marker")
    target.text = None
    target.insert(0, marker)
    _insert_before(root, marker, content)
    for node in target[target.index(marker) :]:
        target.remove(node)


def _add_text_before(node: etree._Element, text: str | None) -> None:
    if not text:
        return
    previous = node.getprevious()
    if previous is not None:
        previous.tail = (previous.tail or "") + text
    else:
        parent = node.getparent()
        parent.text = (parent.text or "") + text


def _take_out(node: etree._Element) -> None:
    """Remove an element and leave the text that follows it in place."""
    _add_text_before(node, node.tail)
    node.tail = None
    node.getparent().remove(node)


# ---------------------------------------------------------------------------
# position="attributes"
# ---------------------------------------------------------------------------


def _change_attributes(target: etree._Element, change: etree._Element, version: str) -> None:
    items = list(change.iter("attribute"))
    if not all(item.get("name") for item in items):
        raise ViewChangeError("an <attribute> without a name")
    for item in items:
        name = item.get("name") or ""
        add, remove = item.get("add") or "", item.get("remove") or ""
        separator = item.get("separator") or ","
        is_expression = version not in _VERSIONS_WITHOUT_EXPRESSIONS and (
            name in _EXPRESSION_ATTRIBUTES or name.startswith("decoration-")
        )
        if not add and not remove:
            value = item.text or ""
        elif is_expression and separator.strip() in ("and", "or"):
            value = _edit_expression(target.get(name) or "", add, remove, separator.strip())
        else:
            value = _edit_list(target.get(name) or "", add, remove, separator)
        if value:
            target.set(name, value)
        else:
            target.attrib.pop(name, None)


def _edit_list(value: str, add: str, remove: str, separator: str) -> str:
    def split(text: str) -> list[str]:
        parts = text.split() if separator == " " else (part.strip() for part in text.split(separator))
        return [part for part in parts if part]

    dropped = set(split(remove))
    return separator.join([part for part in split(value) if part not in dropped] + split(add))


def _edit_expression(value: str, add: str, remove: str, operator: str) -> str:
    if remove and re.fullmatch(rf"\(*{re.escape(remove)}\)*", value):
        value = ""
    elif remove:
        pieces = [
            f"({remove}) {operator} ",
            f" {operator} ({remove})",
            f"{remove} {operator} ",
            f" {operator} {remove}",
        ]
        value = value.replace(next((piece for piece in pieces if piece in value), ""), "", 1)
    if not add:
        return value
    return f"({value}) {operator} ({add})" if value else add


# ---------------------------------------------------------------------------
# Which changes belong to a screen, and in which order
# ---------------------------------------------------------------------------


@dataclass
class CombinedView:
    """A screen with every change that belongs to it.

    The views are plain rows with the keys xml_id, arch, model, mode and active.
    """

    root: etree._Element | None = None
    applied: list[dict[str, Any]] = field(default_factory=list)
    # Separate screens that start as a copy of this one (mode="primary"): their changes stay their own.
    copies: list[dict[str, Any]] = field(default_factory=list)
    # Changes that Odoo ships switched off.
    switched_off: list[dict[str, Any]] = field(default_factory=list)
    # (view, message) for every change that found no place.
    refused: list[tuple[dict[str, Any], str]] = field(default_factory=list)
    # Views whose stored XML cannot be read.
    unreadable: list[dict[str, Any]] = field(default_factory=list)


def combine_views(
    lineage: Iterable[dict[str, Any]],
    changes_of: Callable[[dict[str, Any]], Iterable[dict[str, Any]]],
    version: str = "",
) -> CombinedView:
    """Build a screen from its lineage: the original view first, then every separate copy down to the screen.

    ``changes_of`` returns the views that inherit directly from a view, in the order Odoo loads them.
    Each view is followed by the changes made to it, before the next change of the same parent.
    ``version`` is the Odoo version of the views, for the few rules that differ between versions.
    """
    result = CombinedView()
    lineage = list(lineage)
    seen = {view["xml_id"] for view in lineage}
    for screen in lineage:
        # A copy starts from its parent with all changes, so only the copies of the last one are of interest.
        result.copies.clear()
        pending = [screen]
        while pending:
            view = pending.pop()
            _apply_view(result, view, version)
            changes = []
            for child in changes_of(view):
                if child["xml_id"] in seen or (
                    child["mode"] != "primary" and child["model"] and view["model"] and child["model"] != view["model"]
                ):
                    continue
                seen.add(child["xml_id"])
                if not child["active"]:
                    result.switched_off.append(child)
                elif child["mode"] == "primary":
                    result.copies.append(child)
                else:
                    changes.append(child)
            pending.extend(reversed(changes))
    return result


def _apply_view(result: CombinedView, view: dict[str, Any], version: str) -> None:
    result.applied.append(view)
    arch = parse_arch(view["arch"], view["xml_id"])
    if arch is None:
        result.unreadable.append(view)
    elif len(result.applied) == 1:
        result.root = arch
    elif result.root is not None:
        result.root, problems = apply_changes(result.root, arch, version)
        result.refused.extend((view, problem) for problem in problems)
