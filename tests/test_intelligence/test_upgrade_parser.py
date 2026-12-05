"""Tests for the upgrade script parser."""

import pytest

from sudoo.intelligence.upgrade_parser import (
    MigrationReportEntry,
    filter_reports_for_version,
    migration_version_target,
    parse_upgrade_reports,
)


@pytest.fixture
def upgrade_tree(temp_dir):
    """Create a fake upgrade script tree with various call patterns."""
    migrations = temp_dir / "migrations"

    # Module: account, version: saas~16.5.1.1
    acct = migrations / "account" / "saas~16.5.1.1"
    acct.mkdir(parents=True)
    (acct / "end-migrate.py").write_text("""\
from odoo.upgrade import util

def migrate(cr, version):
    # Plain string, two positional args
    util.add_to_migration_reports(
        "Journal entries numbering has changed.",
        "Accounting",
    )

    # f-string, three args with format keyword
    count = 42
    util.add_to_migration_reports(
        f"Migrated {count} tax records",
        "Accounting",
        format="html",
    )
""")

    # Module: hr_holidays, version: 17.0.1.0
    hr = migrations / "hr_holidays" / "17.0.1.0"
    hr.mkdir(parents=True)
    (hr / "pre-migrate.py").write_text("""\
from odoo.upgrade import util

def migrate(cr, version):
    # Keyword args only
    util.add_to_migration_reports(
        message="Leave allocation rules have been restructured.",
        category="Human Resources",
        format="md",
    )
""")

    # Module: base, version: 0.0.0
    base = migrations / "base" / "0.0.0"
    base.mkdir(parents=True)
    (base / "pre-views.py").write_text("""\
from odoo.upgrade import util

def migrate(cr, version):
    # Single arg (defaults)
    util.add_to_migration_reports("Some views were updated.")

    # %-formatting
    util.add_to_migration_reports(
        "Found %d broken views" % 5,
        "Views",
    )

    # .format() call
    util.add_to_migration_reports(
        "Module {} was merged into {}".format("old_mod", "new_mod"),
        "Modules",
    )
""")

    # Module: website, version: saas~18.2.1.0 — direct call (no util.)
    ws = migrations / "website" / "saas~18.2.1.0"
    ws.mkdir(parents=True)
    (ws / "post-migrate.py").write_text("""\
from odoo.upgrade.util import add_to_migration_reports

def migrate(cr, version):
    add_to_migration_reports("Website pages migrated.", "Website")
""")

    return temp_dir


class TestParseUpgradeReports:
    def test_finds_all_entries(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        assert len(entries) == 7

    def test_plain_string(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        plain = [e for e in entries if "numbering" in e.message]
        assert len(plain) == 1
        e = plain[0]
        assert e.message == "Journal entries numbering has changed."
        assert e.category == "Accounting"
        assert e.format == "text"
        assert e.is_dynamic is False
        assert e.module == "account"
        assert e.migration_version == "saas~16.5.1.1"

    def test_fstring_detected(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        fstr = [e for e in entries if "tax records" in e.message]
        assert len(fstr) == 1
        e = fstr[0]
        assert e.is_dynamic is True
        assert e.format == "html"
        assert "{...}" in e.message

    def test_keyword_args(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        kw = [e for e in entries if "allocation" in e.message]
        assert len(kw) == 1
        e = kw[0]
        assert e.message == "Leave allocation rules have been restructured."
        assert e.category == "Human Resources"
        assert e.format == "md"
        assert e.is_dynamic is False

    def test_single_arg_defaults(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        single = [e for e in entries if e.message == "Some views were updated."]
        assert len(single) == 1
        assert single[0].category == "Other"
        assert single[0].format == "text"

    def test_percent_formatting(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        pct = [e for e in entries if "broken views" in e.message]
        assert len(pct) == 1
        assert pct[0].is_dynamic is True
        assert pct[0].category == "Views"

    def test_dot_format(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        fmt = [e for e in entries if "merged into" in e.message]
        assert len(fmt) == 1
        assert fmt[0].is_dynamic is True
        assert fmt[0].category == "Modules"

    def test_direct_import_call(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        ws = [e for e in entries if "Website pages" in e.message]
        assert len(ws) == 1
        assert ws[0].module == "website"
        assert ws[0].category == "Website"

    def test_source_file_populated(self, upgrade_tree):
        entries = parse_upgrade_reports(upgrade_tree)
        for e in entries:
            assert e.source_file
            assert "migrations/" in e.source_file

    def test_empty_directory(self, temp_dir):
        empty = temp_dir / "empty"
        empty.mkdir()
        entries = parse_upgrade_reports(empty)
        assert entries == []

    def test_syntax_error_skipped(self, temp_dir):
        migrations = temp_dir / "migrations" / "broken" / "1.0"
        migrations.mkdir(parents=True)
        (migrations / "pre-broken.py").write_text("def migrate(cr,,):\n    pass\n")
        entries = parse_upgrade_reports(temp_dir)
        assert entries == []


class TestMigrationVersionTarget:
    def test_zero_always_run(self):
        assert migration_version_target("0.0.0") == 0

    def test_saas_version(self):
        # saas~16.5 is between 16.0 and 17.0 → targets 17.0
        assert migration_version_target("saas~16.5.1.1") == 17

    def test_saas_version_early(self):
        assert migration_version_target("saas~12.4.1.1") == 13

    def test_prefixed_saas(self):
        # 10.saas~18.1.0 → saas~18 targets 19.0
        assert migration_version_target("10.saas~18.1.0") == 19

    def test_standard_version(self):
        # 16.0.1.2 → targets 16.0
        assert migration_version_target("16.0.1.2") == 16

    def test_standard_version_17(self):
        assert migration_version_target("17.0.1.15") == 17

    def test_unparseable(self):
        assert migration_version_target("garbage") is None


class TestFilterReportsForVersion:
    def _make_entry(self, migration_version: str) -> MigrationReportEntry:
        return MigrationReportEntry(message="test", migration_version=migration_version)

    def test_filter_for_15(self):
        entries = [
            self._make_entry("0.0.0"),  # target 0 → included
            self._make_entry("saas~12.4.1.1"),  # target 13 → included
            self._make_entry("saas~14.5.1.1"),  # target 15 → included
            self._make_entry("15.0.1.2"),  # target 15 → included
            self._make_entry("saas~15.3.1.2"),  # target 16 → excluded
            self._make_entry("16.0.1.2"),  # target 16 → excluded
            self._make_entry("saas~16.5.1.1"),  # target 17 → excluded
        ]
        filtered = filter_reports_for_version(entries, "15.0")
        assert len(filtered) == 4
        versions = [e.migration_version for e in filtered]
        assert "saas~15.3.1.2" not in versions
        assert "16.0.1.2" not in versions

    def test_filter_for_17(self):
        entries = [
            self._make_entry("0.0.0"),
            self._make_entry("saas~16.5.1.1"),  # target 17 → included
            self._make_entry("17.0.1.4"),  # target 17 → included
            self._make_entry("saas~17.5.1.3"),  # target 18 → excluded
        ]
        filtered = filter_reports_for_version(entries, "17.0")
        assert len(filtered) == 3
        assert all(e.migration_version != "saas~17.5.1.3" for e in filtered)

    def test_zero_always_included(self):
        entries = [self._make_entry("0.0.0")]
        filtered = filter_reports_for_version(entries, "14.0")
        assert len(filtered) == 1


class TestMigrationReportEntry:
    def test_defaults(self):
        e = MigrationReportEntry(message="test")
        assert e.category == "Other"
        assert e.format == "text"
        assert e.is_dynamic is False
        assert e.module == ""
        assert e.migration_version == ""
        assert e.source_file == ""
