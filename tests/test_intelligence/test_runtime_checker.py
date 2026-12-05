"""Tests for runtime checker module."""

from unittest.mock import MagicMock

from sudoo.intelligence.runtime_checker import RuntimeChecker, RuntimeCheckReport, RuntimeIssue

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_mock_conn(cursor_data=None):
    """Create a mock database connection with configurable cursor responses."""
    conn = MagicMock()
    conn.info.dbname = "test_db"

    cur = MagicMock()
    if cursor_data is None:
        cursor_data = {}

    # Track execute calls and return appropriate results
    call_index = [0]
    execute_results = cursor_data.get("execute_results", [])

    def mock_fetchall():
        idx = call_index[0]
        if idx < len(execute_results):
            return execute_results[idx]
        return []

    def mock_fetchone():
        idx = call_index[0]
        if idx < len(execute_results):
            result = execute_results[idx]
            return result[0] if result else None
        return None

    def mock_execute(query, params=None):
        call_index[0] += 1

    cur.execute = mock_execute
    cur.fetchall = mock_fetchall
    cur.fetchone = mock_fetchone
    cur.__enter__ = MagicMock(return_value=cur)
    cur.__exit__ = MagicMock(return_value=False)
    conn.cursor.return_value = cur

    return conn


class TestRuntimeChecker:
    def test_empty_database(self):
        """Database with no issues should produce empty report."""
        conn = MagicMock()
        conn.info.dbname = "test_db"
        cur = MagicMock()
        cur.__enter__ = MagicMock(return_value=cur)
        cur.__exit__ = MagicMock(return_value=False)
        conn.cursor.return_value = cur

        # Return values for sequential queries
        returns = iter(
            [
                [("18.0.1.0.0",)],  # version query
                [],  # tables query (no tables)
                [],  # field index
            ]
        )
        cur.fetchall.side_effect = lambda: next(returns, [])
        cur.fetchone.side_effect = lambda: ("18.0.1.0.0",)

        checker = RuntimeChecker()
        report = checker.check(conn)
        assert report.database == "test_db"
        assert report.issues == []


class TestRuntimeIssue:
    def test_issue_fields(self):
        issue = RuntimeIssue(
            category="broken_view",
            severity="high",
            table="ir_ui_view",
            record_id=42,
            record_identifier="studio.test_view",
            description="XPath does not match",
            model="sale.order",
            fix_suggestion="Fix the xpath",
        )
        assert issue.category == "broken_view"
        assert issue.severity == "high"
        assert issue.record_id == 42
        assert issue.model == "sale.order"


class TestRuntimeCheckReport:
    def test_report_fields(self):
        report = RuntimeCheckReport(
            database="test_db",
            odoo_version="18.0",
            issues=[
                RuntimeIssue(
                    category="broken_view",
                    severity="high",
                    table="ir_ui_view",
                    record_id=1,
                    record_identifier="test_view",
                    description="Broken xpath",
                ),
                RuntimeIssue(
                    category="invalid_domain",
                    severity="medium",
                    table="ir_act_window",
                    record_id=2,
                    record_identifier="test_action",
                    description="Invalid domain",
                ),
            ],
            views_checked=10,
            rules_checked=5,
            actions_checked=3,
        )
        assert len(report.issues) == 2
        assert report.views_checked == 10
        assert report.rules_checked == 5
        assert report.actions_checked == 3


class TestCheckBrokenViews:
    def test_broken_xpath_detection(self):
        """A view with an xpath that doesn't match parent should be detected."""
        checker = RuntimeChecker()
        cur = MagicMock()

        parent_arch = '<form><sheet><field name="name"/></sheet></form>'
        child_arch = '<data><xpath expr="//field[@name=\'nonexistent_field\']" position="after"><field name="x_test"/></xpath></data>'

        view_rows = [
            (2, "studio_view", "sale.order", child_arch, 1, parent_arch, "studio.test_view"),
        ]

        # _check_broken_views calls execute() once then fetchall() once
        cur.fetchall.return_value = view_rows

        report = RuntimeCheckReport(database="test_db")
        checker._check_broken_views(cur, report)

        assert report.views_checked == 1
        assert len(report.issues) == 1
        assert report.issues[0].category == "broken_view"
        assert "nonexistent_field" in report.issues[0].description


class TestCheckOrphanedRecords:
    def test_orphaned_record_detection(self):
        """Studio records whose target doesn't exist should be detected."""
        checker = RuntimeChecker()
        cur = MagicMock()

        # Studio model data entries
        studio_entries = [
            (1, "studio_customization.view_1", "ir.ui.view", 999),
        ]

        call_count = [0]

        def mock_execute(query, params=None):
            call_count[0] += 1

        def mock_fetchall():
            if call_count[0] == 1:  # studio entries query
                return studio_entries
            return []

        def mock_fetchone():
            # Target record doesn't exist
            return None

        cur.execute = mock_execute
        cur.fetchall = mock_fetchall
        cur.fetchone = mock_fetchone

        tables = {"ir_ui_view", "ir_model_data", "ir_actions_server"}
        report = RuntimeCheckReport(database="test_db")
        checker._check_orphaned_records(cur, tables, report)

        assert len(report.issues) == 1
        assert report.issues[0].category == "orphaned_record"
        assert "view_1" in report.issues[0].record_identifier


class TestCheckBrokenComputes:
    def test_broken_compute_detection(self):
        """Compute field referencing nonexistent field should be detected."""
        checker = RuntimeChecker()
        cur = MagicMock()

        compute_code = "record.nonexistent_field"
        compute_rows = [
            ("x_studio_computed", "sale.order", compute_code),
        ]

        call_count = [0]

        def mock_execute(query, params=None):
            call_count[0] += 1

        def mock_fetchall():
            return compute_rows

        cur.execute = mock_execute
        cur.fetchall = mock_fetchall

        field_index = {
            "sale.order": {"name", "state", "partner_id"},
        }

        report = RuntimeCheckReport(database="test_db")
        checker._check_broken_computes(cur, field_index, report)

        assert len(report.issues) >= 1
        assert any(i.category == "broken_compute" for i in report.issues)
