"""Resolve view inheritance chains to produce final computed views.

Implements Odoo's view resolution algorithm: apply xpath-based inherit views
to produce the final arch of a view, resolve inheritance chains, and track
which views contribute to a given final view.
"""

from __future__ import annotations

import copy
import logging
from typing import TYPE_CHECKING

from lxml import etree

if TYPE_CHECKING:
    from sudoo.intelligence.module_parser import ViewDef

logger = logging.getLogger(__name__)


class ViewResolver:
    """Resolve view inheritance chains to produce final computed views."""

    def __init__(self, views: list[ViewDef]) -> None:
        self._views_by_id: dict[str, ViewDef] = {}
        self._children: dict[str, list[ViewDef]] = {}  # parent_id -> [child views]
        self._bare_to_full: dict[str, str] = {}  # bare id -> full prefixed id
        self._build_index(views)

    def _build_index(self, views: list[ViewDef]) -> None:
        """Build lookup indexes from a flat list of views."""
        for view in views:
            if view.xml_id:
                self._views_by_id[view.xml_id] = view
                # Build bare-to-full mapping for prefixed ids
                if "." in view.xml_id:
                    bare = view.xml_id.split(".", 1)[1]
                    # Only store if the bare id is not already a full id
                    if bare not in self._bare_to_full:
                        self._bare_to_full[bare] = view.xml_id

        for view in views:
            if view.inherit_id:
                # Resolve inherit_id through fallback so bare ids map to the right parent
                resolved_parent = self._resolve_id(view.inherit_id)
                self._children.setdefault(resolved_parent, []).append(view)

        # Sort children by priority for deterministic resolution
        for parent_id in self._children:
            self._children[parent_id].sort(key=lambda v: v.priority)

    def _resolve_id(self, xml_id: str) -> str:
        """Resolve an xml_id, falling back to bare-to-full mapping if needed.

        Handles two mismatch directions:
        - Bare lookup for prefixed id: "view_partner_form" → "base.view_partner_form"
          (xml_id has no dot; checked via _bare_to_full built from prefixed views)
        - Prefixed lookup for bare id: "base.view_partner_form" → "view_partner_form"
          (xml_id has a dot but the view was stored with bare id; try the bare part)
        """
        if not xml_id:
            return xml_id or ""
        if xml_id in self._views_by_id:
            return xml_id
        # Bare id given but view stored with module prefix
        if xml_id in self._bare_to_full:
            return self._bare_to_full[xml_id]
        # Prefixed id given but view stored with bare id (no dot)
        if "." in xml_id:
            bare = xml_id.split(".", 1)[1]
            if bare in self._views_by_id:
                return bare
        return xml_id

    def resolve(self, xml_id: str) -> str:
        """Resolve a view to its final arch by applying all inherit views.

        Returns the final arch XML string, or empty string if the view is not found.
        """
        xml_id = self._resolve_id(xml_id)
        base_view = self._views_by_id.get(xml_id)
        if not base_view or not base_view.arch:
            return ""

        # Parse the base arch
        try:
            base_tree = _parse_arch(base_view.arch)
        except etree.XMLSyntaxError:
            return base_view.arch

        if base_tree is None:
            return base_view.arch

        # Apply all inherit views recursively
        children = self._children.get(xml_id, [])
        for child in children:
            if child.arch:
                try:
                    base_tree = self._apply_inherit(base_tree, child.arch)
                except Exception:
                    logger.debug("Failed to apply inherit view %s to %s", child.xml_id, xml_id)

        return etree.tostring(base_tree, encoding="unicode", pretty_print=True)

    def get_inheritance_chain(self, xml_id: str) -> list[str]:
        """Get the ordered chain of view xml_ids that contribute to a final view.

        Returns [base_view_id, child1_id, child2_id, ...] in application order.
        """
        xml_id = self._resolve_id(xml_id)
        if xml_id not in self._views_by_id:
            return []

        chain = [xml_id]
        self._collect_children(xml_id, chain)
        return chain

    def _collect_children(self, parent_id: str, chain: list[str]) -> None:
        """Recursively collect all child views."""
        parent_id = self._resolve_id(parent_id)
        children = self._children.get(parent_id, [])
        for child in children:
            if child.xml_id:
                chain.append(child.xml_id)
                # Children of this child also contribute
                self._collect_children(child.xml_id, chain)

    def get_children(self, xml_id: str) -> list[ViewDef]:
        """Get all views that directly inherit from this view."""
        xml_id = self._resolve_id(xml_id)
        return list(self._children.get(xml_id, []))

    def get_view(self, xml_id: str) -> ViewDef | None:
        """Get a view by xml_id."""
        xml_id = self._resolve_id(xml_id)
        return self._views_by_id.get(xml_id)

    def get_all_base_views(self) -> list[ViewDef]:
        """Get all views that don't inherit from another view (root views)."""
        return [v for v in self._views_by_id.values() if not v.inherit_id]

    def _apply_inherit(self, base_tree: etree._Element, inherit_arch: str) -> etree._Element:
        """Apply an inherit view's xpath operations to a base arch tree.

        Handles Odoo's view inheritance operators:
        - <xpath expr="..." position="inside|after|before|replace|attributes">
        - <field name="..." position="...">
        - <element position="..."> (match by tag)
        """
        try:
            inherit_tree = _parse_arch(inherit_arch)
        except etree.XMLSyntaxError:
            return base_tree

        if inherit_tree is None:
            return base_tree

        # Process each direct child of the inherit arch as a directive
        for directive in inherit_tree:
            tag = directive.tag if isinstance(directive.tag, str) else ""
            if not tag:
                continue

            if tag == "xpath":
                expr = directive.get("expr", "")
                position = directive.get("position", "inside")
                if expr:
                    targets = base_tree.xpath(expr)
                    if targets:
                        _apply_position(targets[0], directive, position)
            elif tag == "field":
                # Match by <field name="xxx">
                field_name = directive.get("name", "")
                position = directive.get("position", "inside")
                if field_name:
                    targets = base_tree.xpath(f".//field[@name='{field_name}']")
                    if targets:
                        _apply_position(targets[0], directive, position)
            else:
                # Match by tag name (e.g., <sheet position="inside">)
                position = directive.get("position", "")
                if position:
                    targets = base_tree.xpath(f".//{tag}")
                    if targets:
                        _apply_position(targets[0], directive, position)

        return base_tree


def _parse_arch(arch_str: str) -> etree._Element | None:
    """Parse arch string into an lxml element, handling the <field name="arch"> wrapper."""
    if not arch_str or not arch_str.strip():
        return None

    arch_bytes = arch_str.encode() if isinstance(arch_str, str) else arch_str

    try:
        return etree.fromstring(arch_bytes)
    except etree.XMLSyntaxError:
        pass

    # The arch might be wrapped in <field name="arch" type="xml">...</field>
    try:
        wrapper = etree.fromstring(arch_bytes)
        if wrapper.tag == "field" and wrapper.get("name") == "arch":
            # Return the first child element
            for child in wrapper:
                if isinstance(child.tag, str):
                    return child
    except etree.XMLSyntaxError:
        pass

    # Try wrapping in <data>
    try:
        return etree.fromstring(f"<data>{arch_str}</data>".encode())
    except etree.XMLSyntaxError:
        return None


def _apply_position(
    target: etree._Element,
    directive: etree._Element,
    position: str,
) -> None:
    """Apply a position operation to a target element."""
    parent = target.getparent()

    if position == "inside":
        # Append children of directive inside target
        for child in directive:
            target.append(copy.deepcopy(child))
        if directive.text and directive.text.strip():
            if target.text:
                target.text += directive.text
            else:
                target.text = directive.text

    elif position == "after":
        if parent is not None:
            idx = list(parent).index(target)
            children = list(directive)
            for _i, child in enumerate(reversed(children)):
                parent.insert(idx + 1, copy.deepcopy(child))

    elif position == "before":
        if parent is not None:
            idx = list(parent).index(target)
            for i, child in enumerate(directive):
                parent.insert(idx + i, copy.deepcopy(child))

    elif position == "replace":
        if parent is not None:
            idx = list(parent).index(target)
            parent.remove(target)
            children = list(directive)
            if children:
                for i, child in enumerate(children):
                    parent.insert(idx + i, copy.deepcopy(child))
            # If no children, the element is simply removed

    elif position == "attributes":
        # Modify attributes of the target element
        for attr_elem in directive:
            if isinstance(attr_elem.tag, str) and attr_elem.tag == "attribute":
                attr_name = attr_elem.get("name", "")
                if attr_name:
                    if attr_elem.text:
                        target.set(attr_name, attr_elem.text)
                    else:
                        # Remove attribute
                        if attr_name in target.attrib:
                            del target.attrib[attr_name]
