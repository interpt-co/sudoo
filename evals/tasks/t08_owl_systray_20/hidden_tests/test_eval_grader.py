from odoo.tests import HttpCase, tagged

OPEN_THE_TASKS = """
(async () => {
    const until = async (what, find) => {
        for (let i = 0; i < 100; i++) {
            if (find()) return;
            await new Promise((done) => setTimeout(done, 100));
        }
        throw new Error("Not on the screen: " + what);
    };
    const item = () => document.querySelector(".o_main_navbar .o_eval_task_counter");
    await until("the number of open tasks", () => (item().textContent.match(/\\d+/) || [])[0] === "%d");
    item().click();
    await until("the tasks", () => document.querySelector(".o_action_manager .o_list_view, .o_action_manager .o_kanban_view"));
    console.log("test successful");
})();
"""


@tagged("post_install", "-at_install")
class TestEvalOwlSystray20(HttpCase):
    def test_01_assets_bundle_contains_js_xml_scss(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend")
        urls = [f["url"] if isinstance(f, dict) else getattr(f, "url", str(f)) for f in bundle.files]
        for suffix in (".js", ".xml", ".scss"):
            self.assertTrue(any("eval_owl_systray/static/src" in u and u.endswith(suffix) for u in urls), suffix)

    def test_02_systray_shows_the_count_and_opens_the_tasks(self):
        """Any error in the console of the browser fails this test as well."""
        project = self.env["project.project"].create({"name": "Eval project"})
        stage = self.env["project.task.type"].create({"name": "Open", "project_ids": project.ids})
        self.env["project.task"].create(
            [{"name": f"Task {i}", "project_id": project.id, "stage_id": stage.id} for i in range(3)]
        )
        page = self.env["ir.qweb"]._get_asset_bundle("web.assets_web")
        page.js(), page.css()  # building them takes longer than the browser waits
        count = (
            self.env["project.task"]
            .with_user(self.env.ref("base.user_admin"))
            .search_count([("stage_id.fold", "=", False)])
        )
        self.browser_js(
            "/odoo/discuss",
            OPEN_THE_TASKS % count,
            ready="!!document.querySelector('.o_main_navbar .o_eval_task_counter')",
            login="admin",
        )

    def test_03_css_bundle_compiles(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend")
        raw = bundle.css().raw
        self.assertIn(b"o_eval_task_counter", getattr(raw, "content", raw))
