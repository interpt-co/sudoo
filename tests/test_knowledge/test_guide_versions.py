"""Everything a guide says to write works in the version it is for."""

from __future__ import annotations

import re

import pytest

from sudoo.knowledge.playbooks import TOPIC_PLAYBOOKS, render_guide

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
GUIDES = [(topic, version) for topic in TOPIC_PLAYBOOKS for version in range(16, 21)]
# "The name `card` only works from Odoo 18.0" warns about a name, and so does the end of "Write this, never that".
ABOUT_ANOTHER_VERSION = re.compile(r"only (exists?|works?) from|is gone in|is not needed")
WHAT_NOT_TO_WRITE = re.compile(r"(,? (never|not|instead of|without a) |^(- )?Never ).*")


def _advice(guide: str) -> list[str]:
    """What the checklist says to write, and the code to copy."""
    checklist = guide.split("## Checklist")[1].split("\n## ")[0].splitlines()
    sentences = [s for line in checklist for s in re.split(r"(?<=\.) (?=[A-Z`])", line)]
    code = re.findall(r"Canonical:\n```\w*\n(.*?)\n```", guide, re.S)
    return [WHAT_NOT_TO_WRITE.sub("", s) for s in sentences if not ABOUT_ANOTHER_VERSION.search(s)] + code


@pytest.mark.parametrize(("topic", "version"), GUIDES)
def test_a_guide_has_no_advice_that_breaks_in_its_version(topic, version):
    advice = _advice(render_guide(topic, f"{version}.0"))
    broken = [pattern for pattern, (when, limit) in BREAKS.items() if (version >= limit) == (when == "since")]
    assert [(p, line) for p in broken for line in advice if re.search(p, line)] == []


@pytest.mark.parametrize("version", range(16, 21))
def test_the_guide_says_how_to_write_a_screen_and_rights_in_its_version(version):
    views, rights, owl = (render_guide(topic, f"{version}.0") for topic in ("views", "security", "owl"))
    assert ("Write `<list>`" in views) == (version >= 18) and ("Write `<tree>`" in views) == (version < 18)
    assert ("in `security/ir.access.csv`" in rights) == (version >= 20)
    assert ("in `security/ir.model.access.csv`" in rights) == (version < 20)
    assert ("for OWL 3" in owl) == (version >= 20) and ("for OWL 2" in owl) == (version < 20)


def test_the_migration_guide_is_about_one_step_and_names_the_others():
    guide = render_guide("migrations", "20.0")
    assert "ir.access.csv" in guide and "<tree>" not in guide
    assert "from 19.0 to 20.0" in guide and "every version in between" in guide


def test_a_version_without_a_change_list_says_so():
    assert "sudoo has no list of what changed from 15.0 to 16.0" in render_guide("migrations", "16.0")
