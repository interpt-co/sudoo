"""JS/OWL component migration."""

from pathlib import Path

from sudoo.knowledge.loader import VersionChanges


def migrate_js_file(file_path: Path, knowledge: VersionChanges) -> str:
    """Apply known migration changes to a JS file."""
    content = file_path.read_text()

    for change in knowledge.js_changes:
        if change.type == "template_rename" and change.old and change.new:
            content = content.replace(change.old, change.new)

    return content


def get_js_changes(file_path: Path, knowledge: VersionChanges) -> list[dict]:
    """Get a list of changes that would be applied."""
    content = file_path.read_text()
    changes = []

    for change in knowledge.js_changes:
        if change.type == "template_rename" and change.old and change.old in content:
            changes.append(
                {
                    "type": "template_rename",
                    "file": str(file_path),
                    "old": change.old,
                    "new": change.new,
                }
            )

    return changes
