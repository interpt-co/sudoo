import importlib
import unittest

from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalSubscriptionGraderMeta(TransactionCase):
    def test_agent_wrote_real_test_methods(self):
        mod = importlib.import_module("odoo.addons.eval_subscription.tests.test_subscription")
        test_methods = []
        for attr in dir(mod):
            obj = getattr(mod, attr)
            if isinstance(obj, type) and issubclass(obj, unittest.TestCase) and obj is not TransactionCase:
                for m in dir(obj):
                    if m.startswith("test_"):
                        test_methods.append(f"{obj.__name__}.{m}")
        self.assertGreaterEqual(
            len(test_methods),
            4,
            f"Expected at least 4 test_* methods in test_subscription.py, found: {test_methods}",
        )
