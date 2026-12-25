"""Checks on the XML data files of a module: records and the fields they set."""

from __future__ import annotations

import re

from lxml import etree

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.class_order import ORM_BASE
from sudoo.intelligence.field_use_checks import FieldUses
from sudoo.intelligence.module_scope import ModuleScope
from sudoo.intelligence.module_source import ModuleSource
from sudoo.intelligence.view_checks import ViewChecker
from sudoo.intelligence.view_records import view_nodes
from sudoo.knowledge.playbooks import changed_by
from sudoo.knowledge.rules import GotchaRule

_OWN_HELPER = re.compile(r"\bself\.(_\w+)\(")


def check_xml_files(module: ModuleSource, scope: ModuleScope, vnum: float, report: ModuleCheckReport) -> None:
    views = ViewChecker(module, scope, vnum, report)
    for src in module.xml_files:
        known = len(report.findings)
        if src.tree is None:
            report.add("critical", "view", src.rel, src.line, src.error)
        else:
            screens = set(view_nodes(src.tree))
            unknown: dict[str, list[etree._Element]] = {}
            for node in src.tree.iter("record", "template", "function", "delete"):
                model = node.get("model") or ""
                if node in screens:
                    views.check(src.rel, node)
                if model and scope.model(model) is None and not _replaced(model, vnum):
                    unknown.setdefault(model, []).append(node)
                elif model:
                    _check_record(node, model, src.rel, scope, vnum, report)
                    FieldUses(src.rel, scope, report).check_record(node, model)
            for model, nodes in unknown.items():
                _report_unknown_model(model, nodes, src.rel, scope, report)
        if src.rel not in module.loaded_files:
            # A file that the manifest does not list does no harm, whatever is in it.
            for finding in report.findings[known:]:
                finding.severity = "warning"


def _read_by_create(model: str, name: str, scope: ModuleScope) -> bool:
    """Some models take extra values that are not fields, such as `prefix` for an account."""

    def code(method: str) -> str:
        # What Odoo runs for every model quotes many names, but it takes no extra values.
        stack = scope.db.get_method_stack(model, method)
        return "".join(entry["source"] for entry in stack if entry["model_name"] not in ("base", ORM_BASE))

    create = code("create")
    return any(f"'{name}'" in source for source in [create, *(code(helper) for helper in _OWN_HELPER.findall(create))])


def _replaced(model: str, vnum: float) -> GotchaRule | None:
    """Newer versions have one model for access rights and record rules in the place of these two."""
    return changed_by("sec_ir_access_20", vnum) if model in ("ir.rule", "ir.model.access") else None


def _report_unknown_model(
    model: str, nodes: list[etree._Element], rel: str, scope: ModuleScope, report: ModuleCheckReport
) -> None:
    """Odoo stops at the first record of a model that is not there, so one finding for all of them is enough."""
    missing = scope.missing_model(model)
    more = f" (and {len(nodes) - 1} more in this file)" if len(nodes) > 1 else ""
    report.add(
        missing.severity,
        "view",
        rel,
        nodes[0].sourceline,
        f'`<{nodes[0].tag} model="{model}">`{more}: {missing.reason}.',
        missing.fix or f"Check the name with `odoo_search('{model}', '{scope.db.version}', kind='model')`.",
    )


def _check_record(
    rec: etree._Element, model: str, rel: str, scope: ModuleScope, vnum: float, report: ModuleCheckReport
) -> None:
    rid = rec.get("id") or ""
    if one_list := _replaced(model, vnum):
        report.add(
            "critical",
            "security",
            rel,
            rec.sourceline,
            f"Record `{rid}` stops the install, because Odoo {one_list.min_version} removed the model `{model}`.",
            one_list.do,
        )
        return

    if model == "mail.template" and "${object." in etree.tostring(rec, encoding="unicode"):
        report.add(
            "critical",
            "view",
            rel,
            rec.sourceline,
            f"`mail.template` record `{rid}` uses legacy Jinja2 `${{object.*}}` syntax.",
            'Use QWeb `<t t-out="object.field"/>` in `body_html` and `{{ object.field }}` in text fields.',
        )

    category = "security" if model.startswith("res.") else "view"
    for fe in rec.findall("field"):
        name = fe.get("name") or ""
        lists = changed_by("views_list_not_tree_18", vnum)
        if model == "ir.actions.act_window" and name == "view_mode" and lists:
            if "tree" in (fe.text or "").split(","):
                report.add(
                    "critical",
                    "view",
                    rel,
                    fe.sourceline,
                    f"Action `{rid}` uses `tree` in `view_mode` (`{fe.text}`).",
                    lists.do,
                )
        opened = (fe.text or "").strip() if (model, name) == ("ir.actions.act_window", "res_model") else ""
        if opened and scope.model(opened) is None:
            missing = scope.missing_model(opened)
            report.add(
                missing.severity,
                "view",
                rel,
                fe.sourceline,
                f"Action `{rid}` opens the model `{opened}`: {missing.reason}.",
                missing.fix or f"Check the name with `odoo_search('{opened}', '{scope.db.version}', kind='model')`.",
            )
        if gone := scope.renamed(model, name):
            text = f"`{model}` record `{rid}` sets the field `{name}`: {gone.reason}."
            report.add(gone.severity, category, rel, fe.sourceline, text, gone.fix)
            continue
        # A name with "@" is a translation of the field before it.
        if (
            name
            and "@" not in name
            and scope.first_missing_field(model, [name])
            and not _read_by_create(model, name, scope)
        ):
            missing = scope.missing_field(model, name)
            report.add(
                missing.severity,
                category,
                rel,
                fe.sourceline,
                f"Record `{rid}` sets the field `{name}` of `{model}`: {missing.reason}.",
                missing.fix or f"Call `odoo_model('{model}', '{scope.db.version}')` to verify exact field names.",
            )
