"""Workspace context — all parameters for a Docker workspace session."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from sudoo.config import get_config


@dataclass
class WorkspaceContext:
    """All parameters needed to create and run a workspace."""

    # Task info
    task_type: str  # "scaffold" | "migrate"
    task_description: str  # Natural language or module path
    odoo_version: str  # e.g. "19.0"

    # Migration-specific
    from_version: str = ""
    to_version: str = ""

    # Paths
    module_path: Path | None = None
    dump_path: Path | None = None  # Host path to dump file
    saas: bool = False  # Target is Odoo SaaS/Online (XML-only modules, no Python)
    odoo_source_path: Path = field(default_factory=lambda: get_config().odoo_source_path)
    snapshot_path: Path | None = None  # Pre-built snapshots directory
    use_named_volumes: bool = False  # Use named Docker volumes instead of bind mount for odoo source
    odoo_source_volume_prefix: str = "odoo-source"  # Volume naming: {prefix}-{version}
    odoo_source_versions: list[str] = field(default_factory=list)  # Versions to mount (empty = auto-detect)
    workspace_dir: Path = field(default_factory=lambda: Path.cwd() / ".sudoo-workspace")

    # Auth
    anthropic_api_key: str = field(
        default_factory=lambda: os.environ.get("ANTHROPIC_API_KEY", "") or get_config().anthropic_api_key
    )
    session_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))

    # Agent model
    model: str = "claude-sonnet-4-5-20250929"

    # Ports (exposed on host)
    db_port: int = field(default_factory=lambda: get_config().workspace_db_port)
    screencast_port: int = field(default_factory=lambda: get_config().workspace_screencast_port)
    ui_port: int = field(default_factory=lambda: get_config().workspace_ui_port)
    odoo_port: int = field(default_factory=lambda: get_config().workspace_odoo_port)

    # Platform integration (used by platform backend, ignored by CLI)
    repo_path: Path | None = None  # Cloned repo directory
    project_name: str = "sudoo-workspace"  # Docker compose project name (replaces @property)
    session_id: str = ""  # Platform session ID
    platform_callback_url: str = ""  # Callback URL for session events
    session_budget_usd: float | None = None  # Credit budget
    working_branch: str = ""  # Git branch the session works on
    user_cost_markup: float = 2.5  # Cost display multiplier
    snapshot_volume_name: str = ""  # Named volume for pre-built snapshots

    @property
    def db_name(self) -> str:
        return "sudoo_workspace"

    @property
    def has_dump(self) -> bool:
        return self.dump_path is not None and self.dump_path.exists()

    @property
    def has_host_claude_auth(self) -> bool:
        """Check if the host has Claude OAuth credentials."""
        credentials = Path.home() / ".claude" / ".credentials.json"
        if not credentials.exists():
            return False
        try:
            data = json.loads(credentials.read_text())
            return bool(data.get("claudeAiOauth"))
        except (json.JSONDecodeError, OSError):
            return False

    def validate(self) -> list[str]:
        """Return a list of validation errors, empty if valid."""
        errors = []
        if not self.anthropic_api_key and not self.has_host_claude_auth:
            errors.append("No auth: set ANTHROPIC_API_KEY or log in with `claude` first")
        if self.dump_path and not self.dump_path.exists():
            errors.append(f"Dump file not found: {self.dump_path}")
        if self.task_type not in ("scaffold", "migrate", "analyze", "fix", "feature", "test"):
            errors.append(f"Invalid task type: {self.task_type}")
        if self.task_type == "migrate" and (not self.from_version or not self.to_version):
            errors.append("Migration requires --from and --to versions")
        return errors
