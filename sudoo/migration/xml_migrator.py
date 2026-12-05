"""XML view migration."""

import re
from pathlib import Path

from sudoo.knowledge.loader import VersionChanges


def migrate_xml_file(file_path: Path, knowledge: VersionChanges) -> str:
    """Apply known migration changes to an XML file."""
    content = file_path.read_text()

    # Apply view changes
    for change in knowledge.view_changes:
        if change.type == "element_rename" and change.old and change.new:
            # Replace opening tags
            content = content.replace(f"<{change.old.strip('<>')} ", f"<{change.new.strip('<>')} ")
            content = content.replace(f"<{change.old.strip('<>')}>", f"<{change.new.strip('<>')}>")
            # Replace closing tags
            old_tag = change.old.strip("<>").split()[0]
            new_tag = change.new.strip("<>").split()[0]
            content = content.replace(f"</{old_tag}>", f"</{new_tag}>")

        elif change.type == "attribute_removal" and change.element and change.attribute:
            # Remove deprecated attributes
            content = re.sub(
                rf'(\s+){re.escape(change.attribute)}\s*=\s*["\'][^"\']*["\']',
                "",
                content,
            )

    # Apply field removal references in views
    for removal in knowledge.field_removals:
        # Don't auto-remove field elements (too risky), but add XML comments
        if f'name="{removal.field}"' in content:
            content = content.replace(
                f'name="{removal.field}"',
                f'name="{removal.field}" <!-- SUDOO: field removed in target version -->',
            )

    return content


def get_xml_changes(file_path: Path, knowledge: VersionChanges) -> list[dict]:
    """Get a list of changes that would be applied (for dry run)."""
    content = file_path.read_text()
    changes = []

    for change in knowledge.view_changes:
        if change.type == "element_rename" and change.old:
            old_tag = change.old.strip("<>")
            if f"<{old_tag}" in content:
                changes.append(
                    {
                        "type": "element_rename",
                        "file": str(file_path),
                        "old": change.old,
                        "new": change.new,
                    }
                )

    return changes
