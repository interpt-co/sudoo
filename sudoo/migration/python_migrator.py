"""Python model code migration."""

import re
from pathlib import Path

from sudoo.knowledge.loader import VersionChanges


def migrate_python_file(file_path: Path, knowledge: VersionChanges) -> str:
    """Apply known migration changes to a Python file."""
    content = file_path.read_text()

    # Apply field renames
    for rename in knowledge.field_renames:
        # Replace field references in related fields
        content = re.sub(
            rf"(related\s*=\s*['\"].*?){re.escape(rename.old)}",
            rf"\g<1>{rename.new}",
            content,
        )
        # Replace field references in compute strings
        content = re.sub(
            rf"(compute\s*=\s*['\"].*?){re.escape(rename.old)}",
            rf"\g<1>{rename.new}",
            content,
        )
        # Replace in depends decorators
        content = re.sub(
            rf"(@api\.depends\([^)]*){re.escape(rename.old)}",
            rf"\g<1>{rename.new}",
            content,
        )

    # Apply method renames
    for rename in knowledge.method_renames:
        content = re.sub(
            rf"\bself\.{re.escape(rename.old)}\b",
            f"self.{rename.new}",
            content,
        )
        content = re.sub(
            rf"\bsuper\(\)\.{re.escape(rename.old)}\b",
            f"super().{rename.new}",
            content,
        )
        # Rename method definitions too
        content = re.sub(
            rf"def {re.escape(rename.old)}\(",
            f"def {rename.new}(",
            content,
        )

    # Apply field value changes
    for change in knowledge.field_value_changes:
        content = re.sub(
            rf"(['\"]){re.escape(change.old_value)}(['\"])",
            rf"\g<1>{change.new_value}\g<2>",
            content,
        )

    return content


def get_python_changes(file_path: Path, knowledge: VersionChanges) -> list[dict]:
    """Get a list of changes that would be applied (for dry run)."""
    content = file_path.read_text()
    changes = []

    for rename in knowledge.field_renames:
        if rename.old in content:
            changes.append(
                {
                    "type": "field_rename",
                    "file": str(file_path),
                    "old": rename.old,
                    "new": rename.new,
                    "model": rename.model,
                }
            )

    for rename in knowledge.method_renames:
        if rename.old in content:
            changes.append(
                {
                    "type": "method_rename",
                    "file": str(file_path),
                    "old": rename.old,
                    "new": rename.new,
                    "model": rename.model,
                }
            )

    return changes
