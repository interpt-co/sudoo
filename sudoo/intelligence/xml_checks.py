"""Checks on the XML data files of a module: records and the fields they set."""

from __future__ import annotations

import re

from lxml import etree

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.module_scope import ModuleScope, ModuleSource
from sudoo.intelligence.view_checks import ViewChecker
from sudoo.knowledge.renamed_fields import renamed_field_hint

_OWN_HELPER = re.compile(r"\bself\.(_\w+)\(")


def check_xml_files(module: ModuleSource, scope: ModuleScope, vnum: float, report: ModuleCheckReport) -> None:
    views = ViewChecker(module, scope, vnum, report)
    for src in module.xml_files:
        known = len(report.findings)
        if src.tree is None:
            report.add("critical", "view", src.rel, src.line, src.error)
        for node in src.tree.iter("record", "template") if src.tree is not None else ():
            model = node.get("model") or ""
            if node.tag == "template" or model == "ir.ui.view":
                views.check(src.rel, node)
            if node.tag == "record":
                _check_record(node, model, src.rel, scope, vnum, report)
        if src.rel not in module.loaded_files:
            # A file that the manifest does not list does no harm, whatever is in it.
            for finding in report.findings[known:]:
                finding.severity = "warning"


def _read_by_create(model: str, name: str, scope: ModuleScope) -> bool:
    """Some models take extra values that are not fields, such as `prefix` for an account."""
    create = "".join(method["source"] for method in scope.db.get_method_stack(model, "create"))
    helpers = [m for helper in _OWN_HELPER.findall(create) for m in scope.db.get_method_stack(model, helper)]
    return any(f"'{name}'" in source for source in [create, *(m["source"] for m in helpers)])


def _check_record(
    rec: etree._Element, model: str, rel: str, scope: ModuleScope, vnum: float, report: ModuleCheckReport
) -> None:
    rid = rec.get("id") or ""
    if model == "ir.rule" and vnum >= 20.0:
        report.add(
            "critical",
            "security",
            rel,
            rec.sourceline,
            f"`ir.rule` model was REMOVED in Odoo 20.0 (record `{rid}` will crash with KeyError: 'ir.rule'!).",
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
        hint = renamed_field_hint(model, name, vnum)
        if hint:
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
