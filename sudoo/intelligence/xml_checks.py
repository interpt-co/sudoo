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
                if model and scope.model(model) is None and not _is_replaced(model, vnum):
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


def _is_replaced(model: str, vnum: float) -> bool:
    """Odoo 20.0 has one model for access rights and record rules in the place of these two."""
    return vnum >= 20.0 and model in ("ir.rule", "ir.model.access")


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
    if _is_replaced(model, vnum):
        report.add(
            "critical",
            "security",
            rel,
            rec.sourceline,
            f"`{model}` model was REMOVED in Odoo 20.0 (record `{rid}` will crash with KeyError: '{model}'!).",
            "Unified into `ir.access` (`security/ir.access.csv` with columns `id,name,model_id,group_id/id,operation,domain`). "
            "Empty `group_id/id` = global restriction (e.g. multi-company); non-empty `group_id/id` = group permission with "
            "optional `domain`.",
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
        if model == "ir.actions.act_window" and name == "view_mode" and vnum >= 18.0:
            if "tree" in (fe.text or "").split(","):
                report.add(
                    "critical",
                    "view",
                    rel,
                    fe.sourceline,
                    f"Action `{rid}` uses `tree` in `view_mode` (`{fe.text}`).",
                    "Replace `tree` with `list` in `view_mode`.",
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
        if hint := scope.renamed(model, name):
            report.add(
                "critical",
                category,
                rel,
                fe.sourceline,
                f"`{model}` record `{rid}` sets the field `{name}`, which Odoo {scope.db.version} no longer has.",
                hint,
            )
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
