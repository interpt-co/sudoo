"""The module check stops screens for Odoo 20.0 that were written for the OWL of 19.0."""

from __future__ import annotations

from pathlib import Path

import pytest

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.owl_checks import check_owl
from tests.test_evals import OWL_2, OWL_3, SYSTRAY, write_systray_module


def _found(module: Path, version: str, severity: str = "critical") -> list[str]:
    report = ModuleCheckReport(module.name, version)
    check_owl(module, float(version), report)
    assert {f.severity for f in report.findings} <= {severity}
    assert all("proxy" in f.fix or "t-call-slot" in f.fix for f in report.findings)
    return [f.message for f in report.findings]


def _module(tmp_path: Path, js: str = "", xml: str = "") -> Path:
    source = tmp_path / "mod" / "static" / "src"
    source.mkdir(parents=True)
    (source / "a.js").write_text(js)
    (source / "a.xml").write_text(f"<templates>{xml}</templates>")
    return tmp_path / "mod"


def test_owl_2_code_is_refused_for_20_and_fine_for_19(tmp_path):
    module = write_systray_module(tmp_path, OWL_2) / SYSTRAY
    told = " ".join(_found(module, "20.0"))
    assert "`useState`" in told and "`static props`" in told and "reads `state` without `this.`" in told
    assert _found(module, "19.0") == []


def test_owl_3_code_is_fine_for_20(tmp_path):
    assert _found(write_systray_module(tmp_path, OWL_3) / SYSTRAY, "20.0") == []


@pytest.mark.parametrize(
    "js",
    [
        'import { Component, useRef as ref } from "@odoo/owl";',
        "const { Component, useState } = owl;",
        "class A extends Component {\n    static defaultProps = { a: 1 };\n}",
        "MyField.props = { ...standardFieldProps };",
    ],
)
def test_every_way_to_write_it_is_found(tmp_path, js):
    assert len(_found(_module(tmp_path, js), "20.0")) == 1


@pytest.mark.parametrize("directive", ['t-slot="default"', "t-portal=\"'body'\"", 't-raw="this.html"'])
def test_directives_that_are_gone(tmp_path, directive):
    assert len(_found(_module(tmp_path, xml=f'<t t-name="a"><t {directive}/></t>'), "20.0")) == 1


def test_correct_code_with_the_same_words_is_left_alone(tmp_path):
    js = """
import { Component, proxy, t, useProps } from "@odoo/owl";
import { useState } from "./my_store";
export class A extends Component {
    static template = "mod.A";
    props = useProps({ state: t.string() });
}
"""
    xml = """
<t t-name="mod.A">
    <t t-foreach="this.props.states" t-as="state" t-key="state.id"><b t-out="state.name"/></t>
    <i t-if="this.props.state" t-out="'is state.x'"/><i t-else="state.x"/>
</t>
<t t-name="mod.rendered_by_hand"><b t-out="state.name"/></t>
"""
    assert _found(_module(tmp_path, js, xml), "20.0") == []


def test_a_changed_template_may_use_a_name_that_the_template_sets_itself(tmp_path):
    """As `state` in the list of payments of the point of sale."""
    change = '<t t-inherit="web.Other" t-inherit-mode="extension"><xpath expr="//b"><i t-if="state.x"/></xpath></t>'
    assert len(_found(_module(tmp_path, xml=change), "20.0", "warning")) == 1
