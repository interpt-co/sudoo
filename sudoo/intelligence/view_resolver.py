"""Final views for the snapshots of the older tools, which keep every view in memory.

The rules of Odoo's view inheritance are in ``view_inheritance``. These snapshots do not store whether a
view is a separate copy or switched off, so every view that inherits counts as a change here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sudoo.intelligence.view_inheritance import CombinedView, combine_views, format_arch

if TYPE_CHECKING:
    from sudoo.intelligence.module_parser import ViewDef


class ViewResolver:
    """Resolve view inheritance chains to produce final computed views."""

    def __init__(self, views: list[ViewDef], version: str = "") -> None:
        self._version = version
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

    def _combine(self, view: ViewDef) -> CombinedView:
        def as_row(item: ViewDef) -> dict[str, Any]:
            mode = "extension" if item.inherit_id else "primary"
            return {"xml_id": item.xml_id, "arch": item.arch, "model": item.model, "mode": mode, "active": True}

        def changes_of(row: dict[str, Any]) -> list[dict[str, Any]]:
            return [as_row(child) for child in self.get_children(row["xml_id"])]

        return combine_views([as_row(view)], changes_of, self._version)

    def resolve(self, xml_id: str) -> str:
        """Resolve a view to its final arch by applying all inherit views.

        Returns the final arch XML string, or empty string if the view is not found.
        """
        view = self.get_view(xml_id)
        if view is None or not view.arch:
            return ""
        root = self._combine(view).root
        return view.arch if root is None else format_arch(root)

    def get_inheritance_chain(self, xml_id: str) -> list[str]:
        """Get the ordered chain of view xml_ids that contribute to a final view.

        Returns [base_view_id, child1_id, child2_id, ...] in application order.
        """
        view = self.get_view(xml_id)
        return [row["xml_id"] for row in self._combine(view).applied] if view else []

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
