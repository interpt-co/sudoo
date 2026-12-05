"""Docker compose orchestration for sudoo workspaces."""

from __future__ import annotations

import shutil
import subprocess
import webbrowser
from pathlib import Path

from sudoo.exceptions import DockerNotFound, WorkspaceError
from sudoo.workspace.context import WorkspaceContext
from sudoo.workspace.templates import render_workspace


def _check_docker() -> str:
    """Find docker compose command. Returns the base command string."""
    # Try "docker compose" (v2 plugin)
    try:
        subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True,
            check=True,
        )
        return "docker compose"
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass

    # Try "docker-compose" (standalone v1)
    if shutil.which("docker-compose"):
        return "docker-compose"

    raise DockerNotFound("Docker Compose not found. Install Docker with the compose plugin.")


def _run_compose(
    workspace_dir: Path, *args: str, capture: bool = False, check: bool = True
) -> subprocess.CompletedProcess:
    """Run a docker compose command in the workspace directory."""
    base = _check_docker()
    cmd = base.split() + ["-f", str(workspace_dir / "docker-compose.yml"), "-p", "sudoo-workspace"] + list(args)
    return subprocess.run(cmd, capture_output=capture, text=True, cwd=workspace_dir, check=check)


class WorkspaceManager:
    """Manages the lifecycle of a sudoo Docker workspace."""

    def __init__(self, workspace_dir: Path | None = None):
        self.workspace_dir = workspace_dir or Path.cwd() / ".sudoo-workspace"

    def create(self, ctx: WorkspaceContext) -> Path:
        """Render workspace files and build the Docker image."""
        errors = ctx.validate()
        if errors:
            raise WorkspaceError("Workspace validation failed:\n" + "\n".join(f"  - {e}" for e in errors))

        self.workspace_dir = ctx.workspace_dir
        render_workspace(ctx)
        try:
            _run_compose(self.workspace_dir, "build")
        except subprocess.CalledProcessError as e:
            raise WorkspaceError(f"Docker build failed (exit code {e.returncode})") from e
        return self.workspace_dir

    def up(self) -> None:
        """Start the workspace containers."""
        if not (self.workspace_dir / "docker-compose.yml").exists():
            raise WorkspaceError(f"No workspace found at {self.workspace_dir}")
        _run_compose(self.workspace_dir, "up", "-d")

    def down(self) -> None:
        """Stop and remove workspace containers."""
        if not (self.workspace_dir / "docker-compose.yml").exists():
            raise WorkspaceError(f"No workspace found at {self.workspace_dir}")
        _run_compose(self.workspace_dir, "down")

    def status(self) -> str:
        """Get container status as text."""
        if not (self.workspace_dir / "docker-compose.yml").exists():
            raise WorkspaceError(f"No workspace found at {self.workspace_dir}")
        result = _run_compose(self.workspace_dir, "ps", capture=True, check=False)
        return result.stdout

    def logs(self, follow: bool = False, tail: int = 100) -> subprocess.CompletedProcess:
        """Show container logs."""
        if not (self.workspace_dir / "docker-compose.yml").exists():
            raise WorkspaceError(f"No workspace found at {self.workspace_dir}")
        args = ["logs", "--tail", str(tail)]
        if follow:
            args.append("-f")
        return _run_compose(self.workspace_dir, *args)

    def send_prompt(self, message: str) -> None:
        """Send a prompt to Claude via tmux in the workspace container."""
        if not (self.workspace_dir / "docker-compose.yml").exists():
            raise WorkspaceError(f"No workspace found at {self.workspace_dir}")
        base = _check_docker()
        cmd = base.split() + [
            "-f",
            str(self.workspace_dir / "docker-compose.yml"),
            "-p",
            "sudoo-workspace",
            "exec",
            "workspace",
            "tmux",
            "send-keys",
            "-t",
            "claude",
            message,
            "Enter",
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise WorkspaceError(f"Failed to send prompt: {result.stderr.strip()}")

    def summon(self, ctx: WorkspaceContext, open_browser: bool = True) -> dict[str, str]:
        """Full summon flow: render, build, start, return URLs."""
        self.create(ctx)
        self.up()

        urls = {
            "Web UI": f"http://localhost:{ctx.ui_port}",
            "Odoo": f"http://localhost:{ctx.odoo_port}",
        }

        if open_browser:
            webbrowser.open(urls["Web UI"])

        return urls
