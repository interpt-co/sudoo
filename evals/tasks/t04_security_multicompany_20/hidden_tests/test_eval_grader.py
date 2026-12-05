from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEvalVaultSecurity20(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env["res.company"].create({"name": "Vault Company B"})
        grp_user = cls.env.ref("eval_vault_security.group_vault_user")
        grp_mgr = cls.env.ref("eval_vault_security.group_vault_manager")

        cls.user_a1 = cls.env["res.users"].create(
            {
                "name": "Vault User A1",
                "login": "vault_u_a1",
                "company_id": cls.company_a.id,
                "company_ids": [(6, 0, [cls.company_a.id])],
                "group_ids": [(6, 0, [grp_user.id])],
            }
        )
        cls.user_a2 = cls.env["res.users"].create(
            {
                "name": "Vault User A2",
                "login": "vault_u_a2",
                "company_id": cls.company_a.id,
                "company_ids": [(6, 0, [cls.company_a.id])],
                "group_ids": [(6, 0, [grp_user.id])],
            }
        )
        cls.manager_a = cls.env["res.users"].create(
            {
                "name": "Vault Manager A",
                "login": "vault_mgr_a",
                "company_id": cls.company_a.id,
                "company_ids": [(6, 0, [cls.company_a.id])],
                "group_ids": [(6, 0, [grp_mgr.id])],
            }
        )
        cls.secret_a1 = cls.env["eval.vault.secret"].create(
            {
                "name": "API Key A1",
                "secret_value": "s3cr3t-a1",
                "company_id": cls.company_a.id,
                "owner_id": cls.user_a1.id,
            }
        )
        cls.secret_b = cls.env["eval.vault.secret"].create(
            {
                "name": "API Key B",
                "secret_value": "s3cr3t-b",
                "company_id": cls.company_b.id,
                "owner_id": cls.user_a1.id,
            }
        )

    def test_01_user_sees_only_own_company_and_own_records(self):
        visible_a1 = self.env["eval.vault.secret"].with_user(self.user_a1).search([])
        self.assertIn(self.secret_a1, visible_a1)
        self.assertNotIn(self.secret_b, visible_a1)

        visible_a2 = self.env["eval.vault.secret"].with_user(self.user_a2).search([])
        self.assertNotIn(self.secret_a1, visible_a2)

    def test_02_user_cannot_unlink(self):
        with self.assertRaises(AccessError):
            self.secret_a1.with_user(self.user_a1).unlink()

    def test_03_manager_sees_all_in_company_and_can_unlink_but_not_other_company(self):
        mgr_env = self.env["eval.vault.secret"].with_user(self.manager_a)
        visible_mgr = mgr_env.search([])
        self.assertIn(self.secret_a1, visible_mgr)
        self.assertNotIn(self.secret_b, visible_mgr)
        self.secret_a1.with_user(self.manager_a).unlink()
        self.assertFalse(self.secret_a1.exists())

    def test_04_group_privilege_hierarchy(self):
        grp_user = self.env.ref("eval_vault_security.group_vault_user")
        grp_mgr = self.env.ref("eval_vault_security.group_vault_manager")
        self.assertTrue(grp_user.privilege_id)
        self.assertEqual(grp_user.privilege_id, grp_mgr.privilege_id)
        self.assertIn(grp_user, grp_mgr.implied_ids)
