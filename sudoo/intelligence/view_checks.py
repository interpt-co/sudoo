"""Checks on the screens of a module: old syntax, places a change points at, field names, official format.

Odoo builds a screen from a base view and the views that change it. The check does the same with the
views of the snapshot, of the modules beside this one and of the module itself, in the order Odoo
loads them. Every change is tested on the screen as it is at that moment, so a change can build on an
earlier change of the same module.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

from lxml import etree

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.module_scope import Missing, ModuleScope, ModuleSource, qualify
from sudoo.intelligence.view_inheritance import CombinedView, combine_views, describe_change
from sudoo.intelligence.view_records import read_view
from sudoo.knowledge.renamed_fields import renamed_field_hint

# Marks a field that the view under test puts on the screen, with its line in the file.
_LINE = "sudoo-line"
# A list, form, ... inside a field shows the records of that field, so its own fields are looked up there.
_SUBVIEWS = frozenset({"form", "list", "tree", "kanban", "graph", "pivot", "calendar", "search", "activity", "gantt"})
# The view types for which Odoo has an official format file.
_RNG_TYPES = frozenset({"list", "tree", "search", "calendar", "pivot", "graph", "activity"})

View = dict[str, Any]


@dataclass
class _Refusal:
    """A change that Odoo would refuse."""

    change: str
    reason: str
    line: int

    @property
    def nothing_found(self) -> bool:
        """The change is fine in itself, but the element it points at is not on the screen."""
        return self.reason.startswith("the screen has no")


class ViewChecker:
    """Loads the views of a module one by one and reports what Odoo would refuse."""

    def __init__(self, module: ModuleSource, scope: ModuleScope, vnum: float, report: ModuleCheckReport) -> None:
        self.module = module
        self.scope = scope
        self.db = scope.db
        self.vnum = vnum
        self.report = report
        self._own: dict[str, View] = {}  # views that do not come from Odoo itself, by external id
        self._without_schema: set[str] = set()
        for source in scope.sources:
            if source is not module:
                for _, node in _view_nodes(source):
                    self._load(node, source.name)
        # In which file each view of the module is written, to tell a wrong name from a wrong order.
        written = {qualify(node.get("id") or "", module.name): rel for rel, node in _view_nodes(module)}
        self._file_of = {xml_id: rel for xml_id, rel in written.items() if xml_id.startswith(f"{module.name}.")}

    # ------------------------------------------------------------------
    # The views that are there
    # ------------------------------------------------------------------

    def _load(self, node: etree._Element, module: str) -> View | None:
        """Add a view, or change the one that has this external id already, as Odoo does."""
        xml_id = qualify(node.get("id") or "", module)
        if not xml_id:
            return None
        values = read_view(node, module)
        view = {"xml_id": xml_id, **(self._view(xml_id) or {"source_module": module}), **values}
        view.setdefault("model", "")
        view.setdefault("inherit_id", "")
        # A copy that changes nothing has no content of its own. Without a parent it is a view this check cannot see.
        view.setdefault("arch", "<data/>" if view["inherit_id"] else "")
        view.setdefault("priority", 16)
        view.setdefault("active", 1)
        view["mode"] = view.get("mode") or "extension" if view["inherit_id"] else "primary"
        self._own[xml_id] = view
        return view

    def _view(self, xml_id: str, installed: frozenset[str] | None = None) -> View | None:
        if xml_id in self._own:
            return self._own[xml_id]
        row = self.db.get_view(xml_id)
        return row if row and row["source_module"] in (installed or self.scope.installed) else None

    def _screen(
        self,
        view: View,
        installed: frozenset[str] | None = None,
        without: str = "",
    ) -> CombinedView | None:
        """The screen a view belongs to with everything loaded so far, or None when its base cannot be read."""
        installed = installed or self.scope.installed
        lineage = [view]
        while lineage[0]["inherit_id"]:
            parent = self._view(lineage[0]["inherit_id"], installed)
            if parent is None or any(parent["xml_id"] == v["xml_id"] for v in lineage):
                return None
            lineage.insert(0, parent)

        def changes_of(parent: View) -> list[View]:
            rows = [
                row
                for row in self.db.get_view_changes(parent["xml_id"])
                if row["source_module"] in installed and row["xml_id"] not in self._own
            ]
            rows += [v for v in self._own.values() if v["inherit_id"] == parent["xml_id"] and v["xml_id"] != without]
            return sorted(rows, key=lambda row: row["priority"])

        lineage = [v for v in lineage if v["mode"] == "primary"]
        screen = combine_views(lineage, changes_of, self.db.version)
        return None if screen.root is None or any(v in screen.unreadable for v in lineage) else screen

    # ------------------------------------------------------------------
    # One view
    # ------------------------------------------------------------------

    def check(self, rel: str, node: etree._Element) -> None:
        """Load the next view of the module and report what is wrong with it."""
        self.report.views_checked += 1
        view = self._load(node, self.module.name)
        arch = _arch_node(node)
        if view is None or arch is None or not view["active"]:
            return
        if not _is_page(view):
            self._check_syntax(rel, node, arch)
        if view["inherit_id"] and self._view(view["inherit_id"]) is None:
            self._report_missing_parent(rel, node, view)
            return

        anchors = _changes(arch) if view["inherit_id"] else []
        self._own[view["xml_id"]] = {**view, "arch": _arch_with_lines(arch, anchors)}
        screen = self._screen(self._own[view["xml_id"]])
        self._own[view["xml_id"]] = view
        if screen is None:
            text = "the screen it belongs to cannot be read, so it was not checked"
            self._report("warning", "xpath", rel, node, view, text, self.db.outdated_note)
            return
        if view["inherit_id"]:
            self.report.anchors_verified += len(anchors)
            self._check_changes(rel, arch, view, screen)
        if not _is_page(screen.applied[0]):
            self._check_fields(rel, node, view, screen)
            self._check_format(rel, node, view, screen)

    def _report(
        self, severity: str, category: str, rel: str, node: etree._Element, view: View, text: str, fix: str = ""
    ) -> None:
        self.report.add(severity, category, rel, node.sourceline, f"View `{view['xml_id']}`: {text}.", fix)

    def _check_syntax(self, rel: str, node: etree._Element, arch: etree._Element) -> None:
        """Tags and attributes that this Odoo version does not know, or not any more."""
        found: dict[str, list[int]] = {}
        for element in arch.iterdescendants(etree.Element):
            changed = (
                element.get("name") if element.tag == "attribute" and (element.text or element.get("add")) else None
            )
            if element.tag in ("tree", "list"):
                found.setdefault(element.tag, []).append(element.sourceline)
            if element.get("attrs") or element.get("states") or changed in ("attrs", "states"):
                found.setdefault("attrs", []).append(element.sourceline)
            if element.get("t-name") == "kanban-box":
                found.setdefault("kanban-box", []).append(element.sourceline)

        def report(kind: str, severity: str, text: str, fix: str) -> None:
            if kind in found:
                lines = ", ".join(str(line) for line in dict.fromkeys(found[kind]))
                message = f"View `{node.get('id') or ''}` {text} (line {lines})."
                self.report.add(severity, "view", rel, found[kind][0], message, fix)

        version = self.db.version
        if self.vnum >= 18.0:
            report(
                "tree",
                "critical",
                f"uses the old `<tree>` tag, which Odoo {version} rejects",
                "Replace `<tree>` with `<list>` (including inside xpaths!).",
            )
        else:
            report(
                "list",
                "critical",
                f"uses the `<list>` tag, which exists only from Odoo 18.0 and not in {version}",
                "Replace `<list>` with `<tree>`.",
            )
        if self.vnum >= 17.0:
            report(
                "attrs",
                "critical",
                "uses `attrs` or `states`, which Odoo 17.0 removed",
                'Replace with inline Python expressions: `invisible="..."`, `readonly="..."`, `required="..."`.',
            )
        if self.vnum >= 19.0:
            report(
                "kanban-box",
                "critical",
                'uses `t-name="kanban-box"`, which Odoo 19.0 removed: the screen does not open',
                'Use `<t t-name="card">`.',
            )
        elif self.vnum >= 18.0:
            report(
                "kanban-box",
                "warning",
                'uses `t-name="kanban-box"`, which still works in Odoo 18.0 but not in 19.0',
                'Nothing has to change now. New screens use `<t t-name="card">`.',
            )

    # ------------------------------------------------------------------
    # The places a change points at
    # ------------------------------------------------------------------

    def _report_missing_parent(self, rel: str, node: etree._Element, view: View) -> None:
        parent = view["inherit_id"]
        text = f"it changes the view `{parent}`, but "
        if parent in self._file_of:
            file = self._file_of[parent]
            if file == rel:
                self._report(
                    "critical", "xpath", rel, node, view, text + "that one is written further down", "Move it up."
                )
            elif file in self.module.loaded_files:
                fix = f"List '{file}' before '{rel}' in the manifest."
                self._report("critical", "xpath", rel, node, view, text + f"the manifest loads '{file}' later", fix)
            else:
                fix = f"Add '{file}' to 'data' in __manifest__.py, before '{rel}'."
                self._report("critical", "xpath", rel, node, view, text + f"the manifest does not load '{file}'", fix)
        elif parent.startswith(f"{self.module.name}."):
            fix = f"Write the complete id of the view, such as `sale.{parent.split('.', 1)[1]}`."
            self._report("critical", "xpath", rel, node, view, text + "this module has no such view", fix)
        else:
            row = self.db.get_view(parent)
            missing = self.scope.missing(parent, [row["source_module"]] if row else [])
            if row is None and rel not in self.module.data_files:
                missing = Missing("warning", "it is not in this snapshot, which leaves out Odoo's demo data", "")
            self._report(missing.severity, "xpath", rel, node, view, text + missing.reason, missing.fix)

    def _check_changes(self, rel: str, arch: etree._Element, view: View, screen: CombinedView) -> None:
        base = screen.applied[0]["xml_id"]
        for refusal in _refusals(screen, view, arch):
            change = refusal.reason.partition("element to move for ")[2] or refusal.change
            name = f"View `{view['xml_id']}`: `{change}`"
            if not refusal.nothing_found:
                self.report.add("critical", "xpath", rel, refusal.line, f"{name}: {refusal.reason}.")
                continue
            fields = re.findall(r"(?:@name=|^<field name=)['\"](\w+)", change)
            custom = next((field for field in fields if field.startswith("x_")), "")
            missing = self.scope.missing(custom, self._modules_that_place(view, arch, refusal.change))
            self.report.add(
                missing.severity,
                "xpath",
                rel,
                refusal.line,
                f"{name} finds nothing in `{base}`: {missing.reason}.",
                self._anchor_hint(view, screen, change, fields)
                or missing.fix
                or f"Call `odoo_view('{base}', '{self.db.version}')` to see what is there.",
            )

    def _anchor_hint(self, view: View, screen: CombinedView, change: str, fields: list[str]) -> str:
        if self.vnum >= 18.0 and "/tree" in change:
            return "Replace `/tree` with `/list` in your xpath."
        lists = [field.get("name") or "" for field in screen.root.iter("field") if len(field)]
        for model in [view["model"], *(self.scope.comodel(view["model"], name) for name in lists)]:
            for name in fields:
                if hint := renamed_field_hint(model, name, self.vnum):
                    return f"`{name}`: {hint}"
        return ""

    def _modules_that_place(self, view: View, arch: etree._Element, change: str) -> list[str]:
        """The first Odoo module outside `depends` that puts the element on the screen, if there is one."""
        everywhere = self._screen(view, frozenset(self.db.module_depends()))
        if everywhere is None or _refusals(everywhere, view, arch, change):
            return []
        for module in dict.fromkeys(v["source_module"] for v in everywhere.applied if v["xml_id"] not in self._own):
            if module not in self.scope.installed:
                screen = self._screen(view, self.scope.installed_with(module))
                if screen and not _refusals(screen, view, arch, change):
                    return [module]
        return []

    # ------------------------------------------------------------------
    # Field names and the official format
    # ------------------------------------------------------------------

    def _check_fields(self, rel: str, node: etree._Element, view: View, screen: CombinedView) -> None:
        """Look up every field the view puts on the screen in the model that the field belongs to there."""
        model = view["model"] or screen.applied[0]["model"]
        if model and self.scope.model(model) is None:
            missing = self.scope.missing_model(model)
            self._report(
                missing.severity,
                "view",
                rel,
                node,
                view,
                f"it shows the model `{model}`: {missing.reason}",
                missing.fix,
            )
            return
        todo = [(screen.root, model)]
        while todo:
            element, model = todo.pop()
            name = element.get("name") or ""
            comodel = ""
            if element.tag in ("field", "groupby") and model and re.fullmatch(r"\w+", name):
                comodel = self.scope.comodel(model, name)
                if line := element.attrib.pop(_LINE, None):
                    self.report.fields_verified += 1
                    if self.scope.first_missing_field(model, [name]):
                        missing = self.scope.missing_field(model, name)
                        self.report.add(
                            missing.severity,
                            "view",
                            rel,
                            int(line),
                            f"View `{view['xml_id']}` shows the field `{name}` of `{model}`: {missing.reason}.",
                            missing.fix
                            or f"Call `odoo_model('{model}', '{self.db.version}')` to verify exact field names.",
                        )
            inner = comodel if element.tag == "groupby" else model
            todo += [(c, comodel if element.tag == "field" and c.tag in _SUBVIEWS else inner) for c in element]

    def _check_format(self, rel: str, node: etree._Element, view: View, screen: CombinedView) -> None:
        """Validate the finished screen with the format file that Odoo uses for this kind of view."""
        kind = screen.root.tag
        if kind not in _RNG_TYPES or kind == ("tree" if self.vnum >= 18.0 else "list"):
            return
        errors = self._format_errors(screen.root)
        if errors is None:
            if kind not in self._without_schema:
                self._without_schema.add(kind)
                text = f"the official format of `<{kind}>` views is not in this snapshot, so it was not checked"
                self._report("warning", "rng", rel, node, view, text)
            return
        self.report.rng_validated += 1
        if errors and view["inherit_id"]:
            before = self._screen(
                self._own.get(view["inherit_id"]) or self._view(view["inherit_id"]), without=view["xml_id"]
            )
            if before is None or self._format_errors(before.root):
                return  # not caused by this view
        if errors:
            hint = ""
            if kind == "search" and self.vnum >= 19.0 and any("element group" in error for error in errors):
                hint = (
                    "In Odoo 19.0+, `<group>` inside `<search>` must have NO `expand` or `string` attributes: "
                    "use a bare `<group>`!"
                )
            text = f"Odoo's official format for `<{kind}>` refuses it: {'; '.join(errors)}"
            self._report("critical", "rng", rel, node, view, text, hint)

    def _format_errors(self, root: etree._Element) -> list[str] | None:
        """Like Odoo, take out the search panel and the views inside fields first: they are not part of the format."""
        for field in root.iter("field"):
            field.attrib.pop(_LINE, None)
        inside = " | ".join(f".//field/{kind}" for kind in ("form", "tree", "list", "kanban", "graph", "calendar"))
        for part in root.xpath(f"{inside} | self::search/searchpanel"):
            part.getparent().remove(part)
        return self.db.validate_view_rng(root)


def _refusals(screen: CombinedView | None, view: View, arch: etree._Element, change: str = "") -> list[_Refusal]:
    """The changes of a view that found no place, or only one of them."""
    refusals = []
    for refused_view, message in screen.refused if screen else ():
        if refused_view["xml_id"] == view["xml_id"]:
            tag, _, reason = message.partition(">: ")
            line = next(
                (n.sourceline for n in arch.iter(etree.Element) if describe_change(n) == f"{tag}>"), arch.sourceline
            )
            refusals.append(_Refusal(f"{tag}>", reason, line or 1))
    return [r for r in refusals if not change or r.change == change]


def _view_nodes(module: ModuleSource) -> list[tuple[str, etree._Element]]:
    """Every view of a module with its file, in the order Odoo loads them."""
    return [
        (src.rel, node)
        for src in module.xml_files
        if src.tree is not None
        for node in src.tree.iter("template", "record")
        if node.tag == "template" or node.get("model") == "ir.ui.view"
    ]


def _arch_node(node: etree._Element) -> etree._Element | None:
    """The element that holds the content of a view, or None when the record only sets other values."""
    if node.tag == "template":
        return node
    arch = next((f for f in node.findall("field") if f.get("name") == "arch"), None)
    return arch if arch is not None and len(arch) else None


def _changes(arch: etree._Element) -> list[etree._Element]:
    nodes = [node for node in arch if isinstance(node.tag, str)]
    return [change for node in nodes for change in (_changes(node) if node.tag == "data" else [node])]


def _is_page(view: View) -> bool:
    """A web page or a document. Those have no model behind them, so there are no fields to look up."""
    return view.get("view_type") == "qweb" or view["arch"].lstrip().startswith("<template")


def _arch_with_lines(arch: etree._Element, anchors: list[etree._Element]) -> str:
    """The content of a view, with a mark on every field it puts on the screen.

    A field with a position, or right at the top of a change, only points at a field that is there.
    """
    copied = copy.deepcopy(arch)
    for field, original in zip(copied.iterdescendants("field"), arch.iterdescendants("field")):
        if not original.get("position") and original not in anchors:
            field.set(_LINE, str(original.sourceline))
    return etree.tostring(copied, encoding="unicode", with_tail=False)
