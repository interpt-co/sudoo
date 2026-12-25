"""The module check stops screens for Odoo 20.0 that were written for the OWL of 19.0."""

from __future__ import annotations

from pathlib import Path

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.owl_checks import check_owl

OWL_2 = """
import { Component, useState } from "@odoo/owl";
export class Counter extends Component {
    static template = "mod.Counter";
    static props = {};
    setup() { this.state = useState({ count: 0 }); }
}
"""
OWL_3 = """
import { Component, proxy, t, useProps } from "@odoo/owl";
import { useState } from "./my_store";
export class Counter extends Component {
    static template = "mod.Counter";
    props = useProps({ state: t.string() });
    setup() { this.state = proxy({ count: 0 }); }
}
"""
OWL_3_TEMPLATE = """
<t t-name="mod.Counter">
    <t t-foreach="this.props.states" t-as="state" t-key="state.id"><b t-out="state.name"/></t>
    <i t-if="this.state.count" t-out="'is state.x'"/><i t-else="state.x"/>
</t>
<t t-name="mod.rendered_by_hand"><b t-out="state.name"/></t>
"""


def _refused(tmp_path: Path, version: str, js: str, xml: str) -> str:
    source = tmp_path / "mod" / "static" / "src"
    source.mkdir(parents=True, exist_ok=True)
    (source / "counter.js").write_text(js)
    (source / "counter.xml").write_text(f"<templates>{xml}</templates>")
    report = ModuleCheckReport("mod", version)
    check_owl(tmp_path / "mod", float(version), report)
    return " ".join(f.message for f in report.findings if f.severity == "critical")


def test_owl_2_is_refused_for_20_and_fine_for_19(tmp_path):
    template = '<t t-name="mod.Counter"><b t-out="state.count"/></t>'
    told = _refused(tmp_path, "20.0", OWL_2, template)
    assert "`useState`" in told and "`static props`" in told and "reads `state` without `this.`" in told
    assert _refused(tmp_path, "19.0", OWL_2, template) == ""


def test_owl_3_is_fine_for_20(tmp_path):
    """Also where it has the same words in another meaning."""
    assert _refused(tmp_path, "20.0", OWL_3, OWL_3_TEMPLATE) == ""
