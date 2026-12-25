"""The benchmark asks for code that works in the version it names, and gives sudoo only what a new user has."""

from __future__ import annotations

from pathlib import Path

from evals.config import TASKS_DIR
from evals.grader import run_static_rubric
from evals.runners import build_mcp_config_dict
from evals.schema import DEFAULT_ARMS, EvalTask

SYSTRAY = "eval_owl_systray"
SERVICE = """
import { registry } from "@web/core/registry";
registry.category("services").add("eval_task_counter", {
    dependencies: ["orm"],
    start(env, { orm }) {
        return { getOpenCount: () => orm.searchCount("project.task", [["stage_id.fold", "=", false]]) };
    },
});
"""
COMPONENT = """
import { Component, onWillStart, %(state)s } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
export class TaskCounterSystray extends Component {
    static template = "eval_owl_systray.TaskCounterSystray";
    %(props)s
    setup() {
        this.counter = useService("eval_task_counter");
        this.action = useService("action");
        this.state = %(state)s({ count: 0 });
        onWillStart(async () => { this.state.count = await this.counter.getOpenCount(); });
    }
    open() {
        this.action.doAction({
            type: "ir.actions.act_window", res_model: "project.task", views: [[false, "list"], [false, "form"]],
        });
    }
}
registry.category("systray").add("eval_owl_systray.TaskCounter", { Component: TaskCounterSystray }, { sequence: 50 });
"""
TEMPLATE = """<templates xml:space="preserve">
    <t t-name="eval_owl_systray.TaskCounterSystray">
        <button class="o_eval_task_counter" t-on-click="%(this)sopen"><t t-out="%(this)sstate.count"/></button>
    </t>
</templates>
"""
OWL_2 = {"state": "useState", "props": "static props = {};", "this": ""}
OWL_3 = {"state": "proxy", "props": "", "this": "this."}


def write_systray_module(workspace: Path, form: dict[str, str]) -> Path:
    files = {
        "__init__.py": "",
        "__manifest__.py": repr(
            {
                "name": "Eval OWL Systray",
                "version": "20.0.1.0.0",
                "depends": ["web", "project"],
                "license": "LGPL-3",
                "installable": True,
                "assets": {"web.assets_backend": [f"{SYSTRAY}/static/src/**/*"]},
            }
        ),
        "static/src/services/task_counter_service.js": SERVICE,
        "static/src/systray/task_counter_systray.js": COMPONENT % form,
        "static/src/systray/task_counter_systray.xml": TEMPLATE % form,
        "static/src/systray/task_counter_systray.scss": ".o_eval_task_counter { font-weight: bold; }\n",
    }
    for name, content in files.items():
        path = workspace / SYSTRAY / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return workspace


def _failed(tmp_path: Path, form: dict[str, str]) -> set[str]:
    task = EvalTask.from_dir(TASKS_DIR / "t08_owl_systray_20")
    return {r.id for r in run_static_rubric(task, write_systray_module(tmp_path, form))[1] if not r.passed}


def test_the_systray_task_wants_the_code_that_opens_in_20(tmp_path):
    assert _failed(tmp_path, OWL_3) == set()


def test_the_systray_task_refuses_the_code_that_crashes_in_20(tmp_path):
    assert _failed(tmp_path, OWL_2) == {"owl3_state", "no_owl2_state", "no_static_props"}


def test_no_task_asks_for_what_its_own_checks_refuse():
    vault = EvalTask.from_dir(TASKS_DIR / "t04_security_multicompany_20")
    assert "ir.model.access" not in vault.prompt
    systray = EvalTask.from_dir(TASKS_DIR / "t08_owl_systray_20")
    assert "useState" not in systray.prompt and "static props" not in systray.prompt


def test_the_sudoo_arm_has_no_odoo_source_and_no_prepared_data():
    server = build_mcp_config_dict(DEFAULT_ARMS["sudoo_v2"])["mcpServers"]["sudoo"]
    assert not {"ODOO_SOURCE_PATH", "SUDOO_CACHE_DIR"} & set(server["env"])
