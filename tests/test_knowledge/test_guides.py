"""Everything a guide says to write works in the version it is for, and a warning belongs to the question."""

from __future__ import annotations

import itertools
import re
from pathlib import Path

from sudoo.knowledge.playbooks import TOPIC_PLAYBOOKS, get_matching_gotchas, render_guide, resolve_topic

# What breaks a module, and the versions in which it does. "since" holds from that version on, "before" until it.
BREAKS = {
    r"<tree|//tree|tree,form": ("since", 18),
    r"<list>|//list|list,form|/list/": ("before", 18),
    r"\battrs=": ("since", 17),
    r"invisible=\"(not|state)": ("before", 17),
    r"kanban-box": ("since", 19),
    r"t-name=\"card\"": ("before", 18),
    r"<group>|<group string": ("before", 19),
    r"<group expand": ("since", 19),
    r"<chatter": ("before", 18),
    r"oe_chatter": ("since", 18),
    r"numbercall": ("since", 18),
    r"aggregates=": ("before", 17),
    r"(?<!_)read_group\(": ("since", 20),
    r"models\.Constraint": ("before", 19),
    r"_sql_constraints": ("since", 19),
    r"fields import Domain": ("before", 19),
    r"odoo\.osv|\bexpression\.(AND|OR)": ("since", 20),
    r"group_ids|privilege_id": ("before", 19),
    r"groups_id": ("since", 19),
    r"'tax_ids'|product_uom_id'": ("before", 19),
    r"is_storable": ("before", 18),
    r"detailed_type": ("since", 18),
    r"type='jsonrpc'": ("before", 19),
    r"type='json'": ("since", 19),
    r"ir\.model\.access|ir\.rule": ("since", 20),
    r"ir\.access": ("before", 20),
    r"useState|useRef|static props|t-esc": ("since", 20),
    r"\bproxy\(|\bsignal\(|useProps|t-model\.proxy": ("before", 20),
    r"publicWidget": ("since", 20),
    r"useService\(\"(rpc|user)\"\)": ("since", 18),
    r"prototype, ['\"]|this\._super": ("since", 17),
    r"check_access_rights": ("since", 20),
    r"\.check_access\(": ("before", 18),
    r"b64decode|b64encode|'datas'": ("since", 20),
    r"SavepointCase": ("since", 17),
}
# "The name `card` only works from Odoo 18.0" warns about a name, and so does the end of "Write this, never that".
ABOUT_ANOTHER_VERSION = re.compile(r"only (exists?|works?) from|is gone in|is not needed")
WHAT_NOT_TO_WRITE = re.compile(r"(,? (never|not|instead of|without a) |^(- )?Never ).*")


def _advice(guide: str) -> list[str]:
    """What the checklist says to write, and the code to copy."""
    checklist = guide.split("## Checklist")[1].split("\n## ")[0].splitlines()
    sentences = [s for line in checklist for s in re.split(r"(?<=\.) (?=[A-Z`])", line)]
    code = re.findall(r"Canonical:\n```\w*\n(.*?)\n```", guide, re.S)
    return [WHAT_NOT_TO_WRITE.sub("", s) for s in sentences if not ABOUT_ANOTHER_VERSION.search(s)] + code


def test_a_guide_has_no_advice_that_breaks_in_its_version():
    for topic, version in itertools.product(TOPIC_PLAYBOOKS, range(16, 21)):
        advice = _advice(render_guide(topic, f"{version}.0"))
        broken = [pattern for pattern, (when, limit) in BREAKS.items() if (version >= limit) == (when == "since")]
        assert [(p, line) for p in broken for line in advice if re.search(p, line)] == [], (topic, version)


def test_the_guide_says_how_to_write_a_screen_and_rights_in_its_version():
    for version in range(16, 21):
        views, rights, owl = (render_guide(topic, f"{version}.0") for topic in ("views", "security", "owl"))
        assert ("Write `<list>`" in views) == (version >= 18) and ("Write `<tree>`" in views) == (version < 18)
        assert ("in `security/ir.access.csv`" in rights) == (version >= 20)
        assert ("in `security/ir.model.access.csv`" in rights) == (version < 20)
        assert ("for OWL 3" in owl) == (version >= 20) and ("for OWL 2" in owl) == (version < 20)
    readme = (Path(__file__).parents[2] / "README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if "| `odoo_guide` |" in line)
    for topic in [*re.findall(r"`(\w+)`", row)[1:], "crons", "Widgets", "controller"]:
        assert resolve_topic(topic) in TOPIC_PLAYBOOKS, topic


WARNINGS = {
    "product.template.detailed_type": "orm_product_type_18",
    "sale.order.line.tax_id": "orm_sale_order_line_19",
    "line.order_id.tax_id": "orm_sale_order_line_19",
    "//field[@name='order_line']/list/field[@name='tax_id']": "orm_sale_order_line_19",
    "sale.order": "orm_sale_order_line_19",
    "stock.view_picking_form": "orm_stock_picking_move_ids_19",
    "ir.cron.numbercall": "cron_numbercall_removed_18",
    "ir.actions.report.groups_id": "sec_res_groups_privilege_19",
    "expression.AND": "orm_fields_domain_19_20",
    "how do I write domains": "orm_fields_domain_19_20",
    "models.Constraint": "orm_models_constraint_19",
    "migrate the SQL constraints": "orm_models_constraint_19",
    "@api.model_create_multi": "orm_model_create_multi",
    "FormController.prototype": "owl_patch_two_args",
    "controllers and routes": "ctrl_jsonrpc_19",
    "avoid N+1": "perf_no_nplus1",
    # Only a part of a name, the name of another model or field, or a word with another meaning.
    "report vendor form": None,
    "product.supplierinfo": None,
    "loyalty.card": None,
    "mail.alias.domain": None,
    "account.tax.group": None,
    "res.partner.category_id": None,
    "account.move.line.tax_ids": None,
    "res.partner.search": None,
    "security groups": None,
}


def test_a_warning_comes_with_what_it_is_about_and_with_nothing_else():
    def ids(version: str = "19.0", **about) -> set[str]:
        return {rule.id for rule in get_matching_gotchas(version, limit=20, **about)}

    for query, warning in WARNINGS.items():
        assert warning in ids(query=query) if warning else not ids(query=query), query
    about_move = ids(models=["account.move"], topics=["orm"])
    assert "orm_model_create_multi" in about_move and "orm_sale_order_line_19" not in about_move
    assert "orm_sale_order_line_19" not in ids("18.0", models=["sale.order.line"])
