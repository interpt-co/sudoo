"""Report template migration."""

from pathlib import Path

from sudoo.knowledge.loader import VersionChanges


def migrate_report_file(file_path: Path, knowledge: VersionChanges) -> str:
    """Apply known migration changes to a QWeb report template."""
    content = file_path.read_text()

    # Apply field renames in report templates
    for rename in knowledge.field_renames:
        content = content.replace(f".{rename.old}", f".{rename.new}")

    return content


def get_report_changes(file_path: Path, knowledge: VersionChanges) -> list[dict]:
    """Get a list of changes that would be applied."""
    content = file_path.read_text()
    changes = []

    for rename in knowledge.field_renames:
        if f".{rename.old}" in content:
            changes.append(
                {
                    "type": "field_rename_in_report",
                    "file": str(file_path),
                    "old": rename.old,
                    "new": rename.new,
                    "model": rename.model,
                }
            )

    return changes
