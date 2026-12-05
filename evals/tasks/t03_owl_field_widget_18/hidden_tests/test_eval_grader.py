from lxml import etree
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalOwlScoreWidget18(TransactionCase):
    def test_01_view_uses_score_pill_widget(self):
        arch = self.env["sale.order"].get_view(view_type="form")["arch"]
        root = etree.fromstring(arch.encode("utf-8"))
        nodes = root.xpath("//field[@name='quality_score' and @widget='score_pill']")
        self.assertTrue(nodes, "quality_score field with widget='score_pill' not found in sale.order form view")

    def test_02_assets_bundle_includes_module_files(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend")
        paths = [a["url"] if isinstance(a, dict) else getattr(a, "url", str(a)) for a in bundle.files]
        self.assertTrue(
            any("eval_owl_score_widget/static/src" in p and p.endswith(".js") for p in paths),
            f"No JS file from eval_owl_score_widget found in web.assets_backend: {len(paths)} total files",
        )
        self.assertTrue(
            any("eval_owl_score_widget/static/src" in p and p.endswith(".xml") for p in paths),
            "No XML template from eval_owl_score_widget found in web.assets_backend",
        )

    def test_03_assets_bundle_compiles_css_and_js(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend")
        js_att = bundle.js()
        css_att = bundle.css()
        self.assertTrue(js_att and js_att.raw, "Compiled JS bundle is empty")
        self.assertIn(b"score_pill", js_att.raw)
        self.assertTrue(css_att and css_att.raw, "Compiled CSS bundle is empty")
