"""Code that an Odoo version no longer has, as the change lists describe it."""

from __future__ import annotations

import re
from dataclasses import replace

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.module_scope import ModuleScope
from sudoo.intelligence.module_source import ModuleSource
from sudoo.knowledge.old_forms import find_old_forms, is_view_form, line_list, read_module
from sudoo.knowledge.playbooks import GOTCHA_RULES

# The changes that have a check of their own, which knows more than how the old form is written.
_OWN_CHECK = frozenset(
    {
        "ctrl_jsonrpc_19",
        "orm_fields_domain_19_20",
        "orm_models_constraint_19",
        "orm_osv_removed_20",
        "orm_read_group_20",
        "owl_effects_20",
        "owl_patch_two_args",
        "owl_template_directives_20",
        "owl_version_3_20",
        "sec_res_groups_privilege_19",
        "views_date_filter_20",
        "views_inline_modifiers_17",
        "views_kanban_card_19",
        "views_search_group_19",
    }
)


def check_old_forms(module: ModuleSource, scope: ModuleScope, report: ModuleCheckReport) -> None:
    """Report every other change of which the old form still stands in the code. Comes after all checks."""
    version = report.target_version
    rules = [
        # What a change means for the XML of a view is checked with the views.
        replace(rule, xpath="", code=tuple(form for form in rule.code if not is_view_form(form)))
        if rule.xpath
        else rule
        for rule in GOTCHA_RULES
        if rule.severity != "tip" and rule.applies_to(version) and rule.id not in _OWN_CHECK
    ]
    from_others = (src.text for source in scope.sources if source is not module for src in source.python_files)
    known_methods = {name for text in from_others for name in re.findall(r"\bdef (\w+)\(", text)}
    told = {(finding.file, finding.line) for finding in report.findings}
    for rule, places in find_old_forms(read_module(module.path), rules, known_methods):
        for place in places:
            lines = [line for line in place.lines if (place.path, line) not in told]
            if not place.certain or not lines or not module.uses(place.path):
                continue
            where = f" (line {line_list(lines)})" if lines[1:] else ""
            category = {"py": "python", "js": "owl_js"}.get(place.path.rpartition(".")[2], "view")
            report.add(rule.severity, category, place.path, lines[0], f"{rule.title}{where}.", rule.do)
