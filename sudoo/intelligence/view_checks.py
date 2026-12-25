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
from sudoo.intelligence.field_use_checks import LINKED, OUTER, OWN, FieldUses, is_expression
from sudoo.intelligence.module_scope import Missing, ModuleScope
from sudoo.intelligence.module_source import ModuleSource, qualify
from sudoo.intelligence.view_inheritance import (
    CombinedView,
    ViewChangeError,
    combine_views,
    describe_change,
    find_target,
)
from sudoo.intelligence.view_records import read_view, view_id, view_nodes
from sudoo.intelligence.view_syntax import check_syntax, translated_attribute
from sudoo.knowledge.playbooks import changed_by

# Marks an element that the view under test puts on the screen, with its line in the file. With the name of an attribute
# behind it, it marks an attribute that the view sets on an element of another view.
_LINE = "sudoo-line"
# A list, form, ... inside a field shows the records of that field, so its own fields are looked up there.
_SUBVIEWS = frozenset({"form", "list", "tree", "kanban", "graph", "pivot", "calendar", "search", "activity", "gantt"})
# The view types for which Odoo has an official format file.
_RNG_TYPES = frozenset({"list", "tree", "search", "calendar", "pivot", "graph", "activity"})

# With these attributes an element says its own id, or which view it changes.
_ID_ATTRIBUTES = ("id", "inherit_id", "t-name")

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
        self._lists = changed_by("views_list_not_tree_18", vnum) is not None
        self.report = report
        self._own: dict[str, View] = {}  # views that do not come from Odoo itself, by external id
        self._without_schema: set[str] = set()
        for source in scope.sources:
            if source is not module:
                for _, node in _view_nodes(source):
                    self._load(node, source.name)
        # In which file each view of the module is written, to tell a wrong name from a wrong order.
        written = {qualify(view_id(node), module.name): rel for rel, node in _view_nodes(module)}
        self._file_of = {xml_id: rel for xml_id, rel in written.items() if xml_id.startswith(f"{module.name}.")}

    # ------------------------------------------------------------------
    # The views that are there
    # ------------------------------------------------------------------

    def _load(self, node: etree._Element, module: str) -> View | None:
        """Add a view, or change the one that has this external id already, as Odoo does."""
        xml_id = qualify(view_id(node), module)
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

    def _lineage(self, view: View, installed: frozenset[str] | None = None) -> list[View]:
        """A view with all the views it builds on, the original one first. Empty when one of them is not there."""
        lineage = [view]
        while lineage[0]["inherit_id"]:
            parent = self._view(lineage[0]["inherit_id"], installed)
            if parent is None or any(parent["xml_id"] == v["xml_id"] for v in lineage):
                return []
            lineage.insert(0, parent)
        return lineage

    def _screen(
        self,
        view: View,
        installed: frozenset[str] | None = None,
        without: str = "",
        only_lineage: bool = False,
    ) -> CombinedView | None:
        """The screen a view belongs to with everything loaded so far, or None when its base cannot be read.

        With `only_lineage` it has no other changes than the ones this view builds on.
        """
        installed = installed or self.scope.installed
        lineage = self._lineage(view, installed)
        if not lineage:
            return None
        needed = {v["xml_id"] for v in lineage}

        def changes_of(parent: View) -> list[View]:
            rows = [
                row
                for row in self.db.get_view_changes(parent["xml_id"])
                if row["source_module"] in installed and row["xml_id"] not in self._own
            ]
            rows += [v for v in self._own.values() if v["inherit_id"] == parent["xml_id"] and v["xml_id"] != without]
            if only_lineage:
                rows = [{**row, "active": 1} for row in rows if row["xml_id"] in needed]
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
        is_new = self._view(qualify(view_id(node), self.module.name)) is None
        view = self._load(node, self.module.name)
        if view is not None and is_new and self._is_not_there(rel, node, view):
            return
        arch = _arch_node(node)
        if view is None or arch is None or not view["active"]:
            return
        if not _is_page(view):
            check_syntax(rel, node, arch, self.db.version, self.report)
        if view["inherit_id"] and self._view(view["inherit_id"]) is None:
            self._report_missing_parent(rel, node, view)
            return
        if not self._check_model(rel, node, view):
            return

        anchors = _changes(arch) if view["inherit_id"] else []
        # Such as an option of the web shop. Odoo tests a change to it only when somebody switches the option on, and
        # then switches off the ones it replaces. So it is tested here without any other change.
        option = next((v["xml_id"] for v in self._lineage(view) if v["mode"] != "primary" and not v["active"]), "")
        self._own[view["xml_id"]] = {**view, "arch": _arch_with_lines(arch, anchors)}
        screen = self._screen(self._own[view["xml_id"]], only_lineage=bool(option))
        self._own[view["xml_id"]] = view
        if screen is None:
            text = "the screen it belongs to cannot be read, so it was not checked"
            self._report("warning", "xpath", rel, node, view, text, self.db.outdated_note)
            return
        if not any(applied["xml_id"] == view["xml_id"] for applied in screen.applied):
            return  # a view it builds on does not belong to the screen, and that one is reported
        if view["inherit_id"]:
            self.report.anchors_verified += len(anchors)
            self._check_changes(rel, arch, view, screen, option)
        if not _is_page(screen.applied[0]):
            self._check_fields(rel, node, view, screen)
            self._check_format(rel, node, view, screen)

    def _report(
        self, severity: str, category: str, rel: str, node: etree._Element, view: View, text: str, fix: str = ""
    ) -> None:
        self.report.add(severity, category, rel, node.sourceline, f"View `{view['xml_id']}`: {text}.", fix)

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
            severity, reason = "critical", "this module has no such view"
            if hidden := self.module.unreadable:
                severity, reason = "warning", f"it was not found, and this check cannot read {hidden[0]}"
            self._report(severity, "xpath", rel, node, view, text + reason, fix)
        else:
            missing = self._missing_view(rel, parent)
            self._report(missing.severity, "xpath", rel, node, view, text + missing.reason, missing.fix)

    def _missing_view(self, rel: str, xml_id: str) -> Missing:
        """What to say about a view that is not there, for a file that needs it."""
        row = self.db.get_view(xml_id)
        if row is None and rel not in self.module.data_files:
            return Missing("warning", "it is not in this snapshot, which leaves out Odoo's demo data", "")
        return self.scope.missing(
            xml_id,
            [row["source_module"]] if row else [],
            lambda source: any(qualify(view_id(node), source.name) == xml_id for _, node in _view_nodes(source)),
        )

    def _is_not_there(self, rel: str, node: etree._Element, view: View) -> bool:
        """Report a record that sets some values of a view of another module, when that view cannot be found."""
        owner = view["xml_id"].partition(".")[0]
        is_there = owner in self.scope.installed or any(owner == source.name for source in self.scope.sources)
        # A complete view under the name of an installed module is a new one: Odoo only warns about the name.
        if is_there and (owner == self.module.name or view["model"] or _is_page(view)):
            return False
        missing = self._missing_view(rel, view["xml_id"])
        self._report(
            missing.severity, "xpath", rel, node, view, f"it is changed here, but {missing.reason}", missing.fix
        )
        return True

    def _check_model(self, rel: str, node: etree._Element, view: View) -> bool:
        """Whether the model of a view fits, so that it can be tested on its screen."""
        lineage = self._lineage(view)
        if not lineage or view.get("has_computed_model"):
            return True
        is_page = _is_page(lineage[0])  # a web page or a document has no model
        parent = lineage[-2] if len(lineage) > 1 else view
        right, given = parent["model"], view["model"]
        write = f'Write `<field name="model">{right}</field>`.'
        if not given and not is_page:
            fix = write if right else "Name the model of the screen."
            self._report("critical", "view", rel, node, view, "it names no model, so Odoo refuses it", fix)
            return False
        # When another screen has no model here, this check does not know it.
        if given == right or view["mode"] == "primary" or not (right or is_page):
            return True
        # Odoo leaves it out of the screen it changes. It shows only where something opens it by its id.
        view["mode"] = "primary"
        if self._is_opened(view["xml_id"]):
            return True
        text = (
            f"it changes `{parent['xml_id']}`, which belongs to {f'the model `{right}`' if right else 'no model'}, but "
            f"it names {f'the model `{given}`' if given else 'none'}, so Odoo leaves the change out without a word"
        )
        separate = 'If it is meant as a screen of its own, add `<field name="mode">primary</field>`.'
        fix = f"{write if right else 'Leave the model out.'} {separate}"
        # Code that this check cannot read may be what opens it.
        self._report("warning" if self.module.unreadable else "critical", "view", rel, node, view, text, fix)
        return False

    def _is_opened(self, xml_id: str) -> bool:
        """Whether the module names a view anywhere else than in the view itself and in the changes to it."""
        name = re.compile(rf"\b{re.escape(xml_id.partition('.')[2])}\b")
        scripts = (
            path.read_text(encoding="utf-8", errors="replace") for path in self.module.path.glob("static/**/*.js")
        )
        if any(name.search(code) for code in (*(src.text for src in self.module.python_files), *scripts)):
            return True
        return any(
            name.search(value or "")
            for src in self.module.xml_files
            if src.tree is not None
            for element in src.tree.iter(etree.Element)
            if not (element.tag == "field" and element.get("name") in ("inherit_id", "name"))
            for value in (element.text, *(value for key, value in element.attrib.items() if key not in _ID_ATTRIBUTES))
        )

    def _check_changes(
        self, rel: str, arch: etree._Element, view: View, screen: CombinedView, option: str = ""
    ) -> None:
        """Report every change that finds no place. `option` is a view it builds on that is switched off."""
        base = screen.applied[0]["xml_id"]
        reported = self._check_selectors(rel, arch, view, screen)
        tried: dict[str, CombinedView | None] = {}
        for refusal in _refusals(screen, view, arch):
            if refusal.change in reported:
                continue
            change = refusal.reason.partition("element to move for ")[2] or refusal.change
            name = f"View `{view['xml_id']}`: `{change}`"
            if not refusal.nothing_found:
                self.report.add("critical", "xpath", rel, refusal.line, f"{name}: {refusal.reason}.")
                continue
            look = f"Call `odoo_view('{base}', '{self.db.version}')` to see what is there."
            if option:
                text = f"{name} finds no place when the option `{option}`, which is off by default, is switched on."
                self.report.add("warning", "xpath", rel, refusal.line, text, look)
                continue
            fields = re.findall(r"(?:@name=|^<field name=)['\"](\w+)", change)
            custom = next((field for field in fields if field.startswith("x_")), "")
            missing = self.scope.missing(
                custom,
                self._modules_that_place(view, arch, refusal.change, tried),
                lambda source, change=refusal.change: self._is_placed_by(source, view, arch, change, screen),
            )
            self.report.add(
                missing.severity,
                "xpath",
                rel,
                refusal.line,
                f"{name} finds nothing in `{base}`: {missing.reason}.",
                self._anchor_hint(view, screen, change, fields) or missing.fix or look,
            )

    def _anchor_hint(self, view: View, screen: CombinedView, change: str, fields: list[str]) -> str:
        if self._lists and "/tree" in change:
            return "Replace `/tree` with `/list` in your xpath."
        lists = [field.get("name") or "" for field in screen.root.iter("field") if len(field)]
        for model in [view["model"], *(self.scope.comodel(view["model"], name) for name in lists)]:
            for name in fields:
                if gone := self.scope.renamed(model, name):
                    return f"`{name}`: {gone.fix}"
        return ""

    def _modules_that_place(
        self, view: View, arch: etree._Element, change: str, tried: dict[str, CombinedView | None]
    ) -> list[str]:
        """The Odoo module outside `depends` that puts the element on the screen, if there is one.

        `tried` keeps the screens for the next change of the same view.
        """
        everywhere = None if self.db.outdated_note else self._screen(view, frozenset(self.db.module_depends()))
        changing = (
            [row["source_module"] for row in everywhere.applied if row["xml_id"] not in self._own] if everywhere else ()
        )
        for module in self.scope.nearest(name for name in changing if name not in self.scope.installed):
            if module not in tried:
                tried[module] = self._screen(view, self.scope.installed_with(module))
            if tried[module] and not _refusals(tried[module], view, arch, change):
                return [module]
        return []

    def _is_placed_by(
        self, source: ModuleSource, view: View, arch: etree._Element, change: str, screen: CombinedView
    ) -> bool:
        """Whether the views of another custom module put the element on the screen."""
        own = self._own
        self._own = {}
        for _, node in _view_nodes(source):
            self._load(node, source.name)
        on_screen = {row["xml_id"] for row in screen.applied}
        touches = any(other["inherit_id"] in on_screen for other in self._own.values())
        self._own |= own
        with_source = self._screen(view) if touches else None
        self._own = own
        return with_source is not None and not _refusals(with_source, view, arch, change)

    def _check_selectors(self, rel: str, arch: etree._Element, view: View, screen: CombinedView) -> set[str]:
        """Report the changes that look for a translated text, and return them."""
        reported = set()
        for change in arch.iterdescendants(etree.Element):
            attribute = translated_attribute(change, self.db.version) if change.get("position") else ""
            if not attribute:
                continue
            reported.add(describe_change(change))
            try:
                target = find_target(screen.root, change)
            except ViewChangeError:
                target = None
            name = target.get("name") if target is not None else ""
            self.report.add(
                "critical",
                "xpath",
                rel,
                change.sourceline,
                f"View `{view['xml_id']}`: `{describe_change(change)}` looks for the text of `{attribute}`. Odoo "
                "translates that text, so it refuses to find a place with it.",
                f"Use the name of the element: `//{target.tag}[@name='{name}']`."
                if name
                else "Use the name of the element, or its place, such as `//notebook/page[2]`.",
            )
        return reported

    # ------------------------------------------------------------------
    # Field names and the official format
    # ------------------------------------------------------------------

    def _check_fields(self, rel: str, node: etree._Element, view: View, screen: CombinedView) -> None:
        """Look up every field that the view shows or uses in the model that it belongs to there."""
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
        uses = FieldUses(rel, self.scope, self.report)
        todo = [(screen.root, model, "")]
        while todo:
            element, model, outer = todo.pop()
            name = element.get("name") or ""
            comodel = ""
            if element.tag in ("field", "groupby") and model and re.fullmatch(r"\w+", name):
                comodel = self.scope.comodel(model, name)
                if line := element.get(_LINE):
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
            for attribute, text in element.items():
                if is_expression(attribute) and (line := element.get(_LINE) or element.get(f"{_LINE}-{attribute}")):
                    models = {OWN: model, LINKED: comodel, OUTER: outer}
                    uses.check_attribute(view["xml_id"], element.tag, attribute, text, int(line), models)
            for child in element:
                is_inside = element.tag == "groupby" or (element.tag == "field" and child.tag in _SUBVIEWS)
                todo.append((child, comodel, model) if is_inside else (child, model, outer))

    def _check_format(self, rel: str, node: etree._Element, view: View, screen: CombinedView) -> None:
        """Validate the finished screen with the format file that Odoo uses for this kind of view."""
        kind = screen.root.tag
        if kind not in _RNG_TYPES or kind == ("tree" if self._lists else "list"):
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
            bare_group = changed_by("views_search_group_19", self.vnum)
            if kind == "search" and bare_group and any("element group" in error for error in errors):
                hint = bare_group.do
            text = f"Odoo's official format for `<{kind}>` refuses it: {'; '.join(errors)}"
            self._report("critical", "rng", rel, node, view, text, hint)

    def _format_errors(self, root: etree._Element) -> list[str] | None:
        """Like Odoo, take out the search panel and the views inside fields first: they are not part of the format."""
        for element in root.iter(etree.Element):
            for name in [name for name in element.attrib if name.startswith(_LINE)]:
                del element.attrib[name]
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
    return [(src.rel, node) for src in module.xml_files if src.tree is not None for node in view_nodes(src.tree)]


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
    """The content of a view, with a mark on everything that it puts on the screen.

    An element with a position, or right at the top of a change, only points at an element that is there.
    """
    copied = copy.deepcopy(arch)
    for element, original in list(zip(copied.iterdescendants(etree.Element), arch.iterdescendants(etree.Element))):
        name = original.get("name") or ""
        if original.tag == "attribute" and is_expression(name):
            mark = etree.SubElement(element.getparent(), "attribute", name=f"{_LINE}-{name}")
            mark.text = str(original.sourceline)
        elif not original.get("position") and original not in anchors:
            element.set(_LINE, str(original.sourceline))
    return etree.tostring(copied, encoding="unicode", with_tail=False)
