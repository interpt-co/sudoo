from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalOwlSystray20(TransactionCase):
    def test_01_assets_bundle_contains_js_xml_scss(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend")
        urls = [f["url"] if isinstance(f, dict) else getattr(f, "url", str(f)) for f in bundle.files]
        self.assertTrue(any("eval_owl_systray/static/src" in u and u.endswith(".js") for u in urls))
        self.assertTrue(any("eval_owl_systray/static/src" in u and u.endswith(".xml") for u in urls))
        self.assertTrue(any("eval_owl_systray/static/src" in u and u.endswith(".scss") for u in urls))

    def _read_raw(self, att):
        raw = att.raw
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw)
        if hasattr(raw, "read_bytes"):
            return raw.read_bytes()
        if hasattr(raw, "read"):
            return raw.read()
        return bytes(raw)

    def test_02_js_bundle_compiles_with_service_and_systray(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend")
        js_att = bundle.js()
        data = self._read_raw(js_att)
        self.assertTrue(data)
        self.assertIn(b"eval_task_counter", data)
        self.assertIn(b"TaskCounterSystray", data)

    def test_03_css_bundle_compiles(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend")
        css_att = bundle.css()
        data = self._read_raw(css_att)
        self.assertTrue(data)
        self.assertIn(b"o_eval_task_counter", data)
