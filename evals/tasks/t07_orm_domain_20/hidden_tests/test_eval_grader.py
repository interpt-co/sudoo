from odoo.tests.common import TransactionCase, tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError


@tagged("post_install", "-at_install")
class TestEvalTaskFilter20(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.proj_a = cls.env["project.project"].create({"name": "Filter Project A"})
        cls.proj_b = cls.env["project.project"].create({"name": "Filter Project B"})
        cls.p_skip = cls.env["res.partner"].create({"name": "Excluded Partner"})
        cls.p_keep = cls.env["res.partner"].create({"name": "Included Partner"})

        cls.t1 = cls.env["project.task"].create(
            {
                "name": "Alpha Deployment",
                "project_id": cls.proj_a.id,
                "eval_code": "TK-100",
                "eval_tier": "high",
                "partner_id": cls.p_keep.id,
            }
        )
        cls.t2 = cls.env["project.task"].create(
            {
                "name": "Beta Cleanup",
                "project_id": cls.proj_a.id,
                "eval_code": "TK-ALPHA",
                "eval_tier": "med",
                "partner_id": cls.p_skip.id,
            }
        )
        cls.t3 = cls.env["project.task"].create(
            {
                "name": "Gamma Audit",
                "project_id": cls.proj_b.id,
                "eval_code": "TK-300",
                "eval_tier": "high",
                "partner_id": cls.p_keep.id,
            }
        )

    def test_01_domain_and_or_not_filtering(self):
        Task = self.env["project.task"]
        res = Task.search_filtered_tasks(
            project_ids=[self.proj_a.id],
            keyword="alpha",
            exclude_partner_ids=[self.p_skip.id],
        )
        self.assertEqual(res, self.t1)

    def test_02_keyword_matches_eval_code_or_name(self):
        Task = self.env["project.task"]
        res = Task.search_filtered_tasks(project_ids=[self.proj_a.id], keyword="alpha")
        self.assertEqual(set(res.ids), {self.t1.id, self.t2.id})

    def test_03_count_by_tier_read_group(self):
        Task = self.env["project.task"]
        counts = Task.count_by_tier(domain=[("id", "in", (self.t1 | self.t2 | self.t3).ids)])
        self.assertEqual(counts.get("high"), 2)
        self.assertEqual(counts.get("med"), 1)

    def test_04_unique_eval_code_constraint(self):
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self.env["project.task"].create(
                {"name": "Duplicate Code", "project_id": self.proj_a.id, "eval_code": "TK-100"}
            )
