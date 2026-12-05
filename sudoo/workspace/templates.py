"""Render workspace template files into the .sudoo-workspace directory."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

from jinja2 import BaseLoader, Environment

from sudoo.workspace.context import WorkspaceContext

log = logging.getLogger(__name__)

# Host Claude config files
HOST_CLAUDE_JSON = Path.home() / ".claude.json"
HOST_CLAUDE_CREDENTIALS = Path.home() / ".claude" / ".credentials.json"

# Sudoo project root (contains pyproject.toml when installed in editable mode)
SUDOO_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# All template/static files live here
FILES_DIR = Path(__file__).parent / "files"

# Jinja2 templates (rendered with context)
TEMPLATES = {
    "docker-compose.yml.j2": "docker-compose.yml",
    "odoo.conf.j2": "odoo.conf",
    "claude.json.j2": "claude.json",
    "CLAUDE.md.j2": "CLAUDE.md",
}

# Static files (copied as-is)
STATIC_FILES = [
    "Dockerfile.workspace",
    "entrypoint.sh",
    "prompt_server.py",
    "xstartup-browser.sh",
    "run-playwright-mcp.sh",
    "screencast-relay.js",
    "file-explorer.html",
    "sudoo-cli-wrapper.sh",
    "odoo_conventions.md",
    "odoo_development_process.md",
    "cclsp.json",
    "CLAUDE.md.j2",
]

# Static directories (copied recursively)
STATIC_DIRS = [
    "ui",
]


def _detect_odoo_volumes(prefix: str) -> list[str]:
    """Detect available Docker volumes matching the prefix and extract version suffixes."""
    try:
        result = subprocess.run(
            ["docker", "volume", "ls", "--filter", f"name={prefix}-", "--format", "{{.Name}}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return []
        versions = []
        for name in result.stdout.strip().splitlines():
            suffix = name.removeprefix(f"{prefix}-")
            if suffix != name:  # prefix was actually removed
                versions.append(suffix)
        return sorted(versions)
    except (subprocess.SubprocessError, FileNotFoundError):
        return []


def _template_vars(ctx: WorkspaceContext) -> dict:
    """Build the Jinja2 template variables from a WorkspaceContext."""
    dump_mount = ""
    if ctx.has_dump:
        dump_mount = str(ctx.dump_path)

    module_mount = ""
    module_name = ""
    if ctx.module_path and ctx.module_path.exists():
        module_mount = str(ctx.module_path)
        module_name = ctx.module_path.name

    # Named volume mode: mount individual Docker volumes per Odoo version
    odoo_source_volumes: list[dict[str, str]] = []
    odoo_source_path = ""
    if ctx.use_named_volumes:
        versions = ctx.odoo_source_versions or _detect_odoo_volumes(ctx.odoo_source_volume_prefix)
        odoo_source_volumes = [{"name": f"{ctx.odoo_source_volume_prefix}-{v}", "version": v} for v in versions]
    elif ctx.odoo_source_path and ctx.odoo_source_path.exists():
        # Bind mount mode (local dev)
        odoo_source_path = str(ctx.odoo_source_path)

    # Pre-built snapshots: bind-mount path (local dev) or named Docker volume (platform)
    snapshot_mount = ""
    snapshot_volume = ""
    if ctx.snapshot_volume_name:
        snapshot_volume = ctx.snapshot_volume_name
    elif ctx.snapshot_path and ctx.snapshot_path.is_dir():
        snapshot_mount = str(ctx.snapshot_path)

    return {
        "task_type": ctx.task_type,
        "task_description": ctx.task_description,
        "odoo_version": ctx.odoo_version,
        "from_version": ctx.from_version,
        "to_version": ctx.to_version,
        "db_name": ctx.db_name,
        "has_dump": ctx.has_dump,
        "dump_mount": dump_mount,
        "module_mount": module_mount,
        "module_name": module_name,
        "anthropic_api_key": ctx.anthropic_api_key,
        "odoo_source_path": odoo_source_path,
        "odoo_source_volumes": odoo_source_volumes,
        "use_named_volumes": ctx.use_named_volumes,
        # Ports
        "db_port": ctx.db_port,
        "screencast_port": ctx.screencast_port,
        "ui_port": ctx.ui_port,
        "odoo_port": ctx.odoo_port,
        "saas": ctx.saas,
        "session_token": ctx.session_token,
        "snapshot_mount": snapshot_mount,
        "snapshot_volume": snapshot_volume,
        "model": ctx.model,
        "working_branch": ctx.working_branch,
        "session_id": ctx.session_id,
        "platform_callback_url": ctx.platform_callback_url,
    }


def _merge_host_claude_config(workspace_claude_json: Path, container_work_dirs: list[str]) -> None:
    """Merge the host's ~/.claude.json (OAuth tokens, settings) into the workspace claude.json.

    The workspace template provides container-specific mcpServers config.
    The host file provides OAuth auth tokens so Claude doesn't prompt for login.
    Result: host config as base, with workspace mcpServers merged in, and
    container work directories pre-trusted (skips "Do you trust this project?" dialog).
    """
    try:
        workspace_config = json.loads(workspace_claude_json.read_text())
    except (json.JSONDecodeError, OSError):
        workspace_config = {}

    if HOST_CLAUDE_JSON.exists():
        try:
            host_config = json.loads(HOST_CLAUDE_JSON.read_text())
            if isinstance(host_config, dict):
                # Use host config as base (preserves OAuth tokens, settings, etc.)
                merged = host_config.copy()
                # Merge workspace mcpServers into host config (workspace servers take priority)
                host_servers = host_config.get("mcpServers", {})
                workspace_servers = workspace_config.get("mcpServers", {})
                merged["mcpServers"] = {**host_servers, **workspace_servers}
                workspace_config = merged
        except (json.JSONDecodeError, OSError):
            pass

    # Override host settings that don't apply to the container environment.
    # Claude is installed via npm in the container, not the native installer.
    workspace_config["installMethod"] = "npm"
    workspace_config["autoUpdates"] = False
    workspace_config["autoUpdatesProtectedForNative"] = False
    workspace_config["hasCompletedOnboarding"] = True

    # Pre-trust container work directories to skip "Do you trust this project?" dialog.
    # Claude Code stores trust per-project in projects.<path>.hasTrustDialogAccepted.
    projects = workspace_config.setdefault("projects", {})
    for work_dir in container_work_dirs:
        project_entry = projects.setdefault(work_dir, {})
        project_entry["hasTrustDialogAccepted"] = True
        project_entry.setdefault("allowedTools", [])

    workspace_claude_json.write_text(json.dumps(workspace_config, indent=2) + "\n")


def _copy_claude_credentials(ws: Path) -> None:
    """Copy ~/.claude/.credentials.json (OAuth tokens) to workspace for container mounting.

    Claude Code stores OAuth access/refresh tokens in ~/.claude/.credentials.json,
    separate from the account metadata in ~/.claude.json.
    The file is copied with 644 permissions so the container user can read the bind mount.
    """
    dst = ws / "claude-credentials.json"
    if HOST_CLAUDE_CREDENTIALS.exists():
        try:
            shutil.copy2(HOST_CLAUDE_CREDENTIALS, dst)
            dst.chmod(0o644)  # Ensure container user can read the bind mount
        except OSError:
            pass
    if not dst.exists():
        # Create empty file so Docker volume mount doesn't fail
        dst.write_text("{}\n")


def _copy_sudoo_source(ws: Path) -> bool:
    """Copy sudoo source to workspace build context for container installation.

    Returns True if source was copied (editable install), False otherwise.
    When False, the Dockerfile falls back to pip install from PyPI.
    Always creates sudoo-src/ (empty if no source) so COPY in Dockerfile succeeds.
    """
    dst = ws / "sudoo-src"
    if dst.exists():
        shutil.rmtree(dst)

    if not (SUDOO_PROJECT_ROOT / "pyproject.toml").exists():
        dst.mkdir()  # Empty dir — Dockerfile will fall back to PyPI
        return False

    shutil.copytree(
        SUDOO_PROJECT_ROOT,
        dst,
        ignore=shutil.ignore_patterns(
            ".git",
            "__pycache__",
            "*.pyc",
            ".pytest_cache",
            ".mypy_cache",
            ".ruff_cache",
            "*.egg-info",
            "tests",
            "docs",
            ".venv",
            "node_modules",
            ".cache",
            ".terraform",
            "platform",
        ),
    )
    log.debug("Copied sudoo source to %s", dst)
    return True


def render_workspace(ctx: WorkspaceContext) -> Path:
    """Render all workspace files into ctx.workspace_dir. Returns the workspace dir."""
    ws = ctx.workspace_dir
    ws.mkdir(parents=True, exist_ok=True)

    env = Environment(loader=BaseLoader(), keep_trailing_newline=True)
    variables = _template_vars(ctx)

    # Render Jinja2 templates
    for template_name, output_name in TEMPLATES.items():
        template_path = FILES_DIR / template_name
        template = env.from_string(template_path.read_text())
        rendered = template.render(**variables)
        (ws / output_name).write_text(rendered)

    # Merge host ~/.claude.json auth + pre-trust container work directories
    module_name = variables.get("module_name", "")
    work_dirs = [f"/workspace/{module_name}"] if module_name else ["/workspace"]
    # Also trust /workspace itself (parent dir)
    if "/workspace" not in work_dirs:
        work_dirs.append("/workspace")
    _merge_host_claude_config(ws / "claude.json", work_dirs)

    # Copy OAuth credentials (~/.claude/.credentials.json) for container login
    _copy_claude_credentials(ws)

    # Copy sudoo source for container installation (avoids wrong PyPI package)
    _copy_sudoo_source(ws)

    # Copy static files
    for filename in STATIC_FILES:
        src = FILES_DIR / filename
        shutil.copy2(src, ws / filename)

    # Copy static directories
    for dirname in STATIC_DIRS:
        src_dir = FILES_DIR / dirname
        dst_dir = ws / dirname
        if dst_dir.exists():
            shutil.rmtree(dst_dir)
        shutil.copytree(src_dir, dst_dir)

    return ws
