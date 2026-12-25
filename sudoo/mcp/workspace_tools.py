"""Workspace MCP tools for managing Odoo inside the Docker container.

Exposes sudoo's service layer (odoo_bin, database) as MCP tools so that
Claude inside the container can manage Odoo without raw CLI commands.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import subprocess
import time
import uuid

from mcp.server.fastmcp import FastMCP

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


#: Known location of the schema file inside a running workspace container.
_CONTAINER_SCHEMA_PATH = "/workspace/analysis_schema.yml"

#: Schema filename, resolved at runtime relative to this source file.
_SCHEMA_FILENAME = "analysis_schema.yml"


def _load_schema_text() -> str:
    """Load analysis_schema.yml content.

    Tries the container path first (deployed workspace), then falls back to
    the packaged copy relative to this module file.
    """
    if os.path.isfile(_CONTAINER_SCHEMA_PATH):
        try:
            with open(_CONTAINER_SCHEMA_PATH) as fh:
                return fh.read()
        except OSError:
            pass

    this_dir = os.path.dirname(os.path.abspath(__file__))
    dev_path = os.path.normpath(os.path.join(this_dir, "..", "workspace", "files", _SCHEMA_FILENAME))
    if os.path.isfile(dev_path):
        try:
            with open(dev_path) as fh:
                return fh.read()
        except OSError:
            pass

    return ""


def _build_analysis_protocol() -> str:
    """Build the full analysis protocol markdown document."""
    schema_text = _load_schema_text()
    schema_notice = (
        f"```yaml\n{schema_text}\n```"
        if schema_text
        else "*Schema file not found — check `/workspace/analysis_schema.yml`.*"
    )

    return f"""\
# Odoo Project Analysis Protocol

## Overview

Your task is to produce a **structured analysis report** of the Odoo project in this workspace.
The report has two parts:

1. **Business Intelligence** — plain language, CEO-readable.
2. **Technical Analysis** — developer-focused.

When done, call `submit_analysis(report_json=...)` with the complete JSON report.

---

## Schema Reference

{schema_notice}

---

## Tool-to-Section Mapping

### Business Intelligence sections (plain, non-technical language)

| Section | Tools |
|---------|-------|
| `business_overview` | `parse_module` → `summarize_module` → `get_related_models` → `get_model` |
| `business_processes` | Trace model relationships to identify end-to-end flows |
| `data_flow_summary` | `get_related_models` to map connections |
| `key_entities` | `get_model` for each important model |

### Technical sections

| Section | Tools |
|---------|-------|
| `modules` | `parse_module` for each directory in `/workspace/src/` |
| `model_details` | `get_model` + `get_method_chain` for overrides |
| `customizations` | Look at `_inherit` and `inherit_id` in parse results |
| `code_quality` | `validate_module` for LSP diagnostics |
| `deprecations` | `query_version_changes` for the current version |
| `migration_readiness` | `odoo_check_module` + `query_version_changes` for next version |
| `recommendations` | Synthesise findings from all sections |

---

## Workflow

1. Discover modules in `/workspace/src/`
2. `parse_module` each one
3. `get_model` and `get_related_models` for key models
4. Write Business Intelligence sections in plain language
5. `validate_module` for code quality
6. `query_version_changes` for deprecations and migration
7. Assemble JSON report and call `submit_analysis(report_json=...)`
"""


def _get_workspace_env() -> dict[str, str]:
    """Read workspace environment variables. Returns dict with db_name, module_name, odoo_version."""
    return {
        "db_name": os.environ.get("DB_NAME", ""),
        "module_name": os.environ.get("MODULE_NAME", ""),
        "odoo_version": os.environ.get("ODOO_VERSION", ""),
    }


_REQUIRED_REPORT_FIELDS = [
    "schema_version",
    "generated_at",
    "odoo_version",
    "module_count",
    "model_count",
    "total_loc",
    "business_overview",
    "business_processes",
    "data_flow_summary",
    "key_entities",
    "modules",
    "model_details",
    "customizations",
    "code_quality",
    "deprecations",
    "migration_readiness",
    "recommendations",
]


def _validate_analysis_report(report: dict) -> list[str]:
    """Validate an analysis report dict against the expected schema.

    Returns a list of error strings. An empty list means the report is valid.

    Args:
        report: The analysis report dict to validate.

    Returns:
        List of validation error messages, empty if valid.
    """
    errors: list[str] = []

    # Check all required top-level fields are present
    for field_name in _REQUIRED_REPORT_FIELDS:
        if field_name not in report:
            errors.append(f"Missing required field: {field_name}")

    if errors:
        # Don't do deeper validation if fields are missing
        return errors

    # Validate schema_version
    if report.get("schema_version") != "1.0":
        errors.append(f"Invalid schema_version: '{report.get('schema_version')}'. Expected '1.0'.")

    # Validate business_overview.summary length
    overview = report.get("business_overview", {})
    if isinstance(overview, dict):
        summary = overview.get("summary", "")
        if len(summary) < 100:
            errors.append(
                f"business_overview.summary is too short ({len(summary)} chars). Must be at least 100 characters."
            )

    return errors


def _get_db_name() -> str:
    """Get the workspace database name from environment."""
    env = _get_workspace_env()
    db_name = env["db_name"]
    if not db_name:
        raise RuntimeError("DB_NAME environment variable not set. Are you running inside a sudoo workspace?")
    return db_name


def _get_version() -> str:
    """Get the Odoo version — from database or environment."""
    env = _get_workspace_env()
    if env["odoo_version"]:
        return env["odoo_version"]
    # Try to detect from database
    db_name = env["db_name"]
    if db_name:
        try:
            from sudoo.services.database import get_database_version

            version = get_database_version(db_name)
            if version:
                return version
        except Exception:
            pass
    return ""


def _is_module_installed(db_name: str, module_name: str) -> bool:
    """Check if a module is installed in the database."""
    try:
        from sudoo.services.database import get_connection

        with get_connection(db_name) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT state FROM ir_module_module WHERE name = %s",
                (module_name,),
            )
            row = cur.fetchone()
            return row is not None and row[0] == "installed"
    except Exception:
        return False


def _kill_odoo() -> None:
    """Kill any running Odoo server processes (not sudoo-mcp or other tools)."""
    with contextlib.suppress(Exception):
        # Use pkill with exact match on the odoo binary — avoids killing sudoo-mcp
        # (which contains "odoo" in "sudoo" and would be matched by pkill -f odoo)
        subprocess.run(["pkill", "-x", "odoo"], capture_output=True, timeout=5)
    time.sleep(1)


def _start_odoo_background(db_name: str) -> subprocess.Popen:
    """Start Odoo in the background with --dev=reload,qweb."""
    from sudoo.config import get_config
    from sudoo.services.odoo_bin import build_command, build_system_command

    config = get_config()
    version = _get_version()

    if config.system_odoo:
        cmd = build_system_command(
            database=db_name,
            extra_args=["--http-port", str(config.default_port), "--dev=reload,qweb"],
        )
    else:
        cmd = build_command(
            version=version,
            database=db_name,
            extra_args=["--http-port", str(config.default_port), "--dev=reload,qweb"],
        )

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    logger.info("Started Odoo (PID %d): %s", proc.pid, " ".join(cmd))
    return proc


def _wait_odoo_ready(timeout: int = 60) -> bool:
    """Poll http://localhost:8069 until Odoo is ready."""
    import urllib.error
    import urllib.request

    from sudoo.config import get_config

    config = get_config()
    url = f"http://localhost:{config.default_port}/web/database/selector"
    deadline = time.time() + timeout

    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except (urllib.error.URLError, OSError):
            time.sleep(2)
    return False


def _format_subprocess(result: subprocess.CompletedProcess, operation: str) -> str:
    """Format a subprocess result as markdown."""
    lines = [f"## {operation}"]

    if result.returncode == 0:
        lines.append("**Status:** Success (exit code 0)")
    else:
        lines.append(f"**Status:** Failed (exit code {result.returncode})")

    if result.stdout:
        output = result.stdout if isinstance(result.stdout, str) else result.stdout.decode("utf-8", errors="replace")
        # Trim very long output
        if len(output) > 5000:
            output = output[:2500] + "\n\n... (truncated) ...\n\n" + output[-2500:]
        lines.append(f"\n```\n{output.strip()}\n```")

    if result.stderr:
        stderr = result.stderr if isinstance(result.stderr, str) else result.stderr.decode("utf-8", errors="replace")
        if len(stderr) > 3000:
            stderr = stderr[:1500] + "\n\n... (truncated) ...\n\n" + stderr[-1500:]
        lines.append(f"\n**stderr:**\n```\n{stderr.strip()}\n```")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------


def register_workspace_tools(mcp: FastMCP) -> None:
    """Register workspace management tools on the MCP server."""

    @mcp.tool()
    async def install_module(module_name: str) -> str:
        """Install an Odoo module into the workspace database.

        Stops the running Odoo server, installs the module with --stop-after-init,
        then restarts Odoo in the background with --dev=reload.

        Args:
            module_name: Technical name of the module to install (e.g. "sale_management").

        Returns:
            Markdown with install output and restart status.
        """
        db_name = _get_db_name()
        version = _get_version()

        await asyncio.to_thread(_kill_odoo)

        from sudoo.services.odoo_bin import run_odoo

        result = await asyncio.to_thread(
            run_odoo,
            version=version,
            database=db_name,
            extra_args=["-i", module_name, "--stop-after-init"],
            capture_output=True,
            print_command=False,
        )

        output = _format_subprocess(result, f"Install module `{module_name}`")

        # Restart Odoo in background
        await asyncio.to_thread(_start_odoo_background, db_name)
        ready = await asyncio.to_thread(_wait_odoo_ready)
        if ready:
            output += "\n\nOdoo restarted and ready."
        else:
            output += "\n\n**Warning:** Odoo did not become ready within timeout."

        return output

    @mcp.tool()
    async def update_module(module_name: str) -> str:
        """Update (upgrade) an Odoo module in the workspace database.

        If the module is not yet installed, installs it instead.
        Stops the running Odoo server, updates/installs the module with --stop-after-init,
        then restarts Odoo in the background.

        Args:
            module_name: Technical name of the module to update (e.g. "sale_management").

        Returns:
            Markdown with update output and restart status.
        """
        db_name = _get_db_name()
        version = _get_version()

        # Check if module is installed to decide between -u and -i
        installed = await asyncio.to_thread(_is_module_installed, db_name, module_name)
        flag = "-u" if installed else "-i"
        action = "Update" if installed else "Install"

        await asyncio.to_thread(_kill_odoo)

        from sudoo.services.odoo_bin import run_odoo

        result = await asyncio.to_thread(
            run_odoo,
            version=version,
            database=db_name,
            extra_args=[flag, module_name, "--stop-after-init"],
            capture_output=True,
            print_command=False,
        )

        output = _format_subprocess(result, f"{action} module `{module_name}`")

        await asyncio.to_thread(_start_odoo_background, db_name)
        ready = await asyncio.to_thread(_wait_odoo_ready)
        if ready:
            output += "\n\nOdoo restarted and ready."
        else:
            output += "\n\n**Warning:** Odoo did not become ready within timeout."

        return output

    @mcp.tool()
    async def restart_odoo() -> str:
        """Restart the Odoo server in the workspace.

        Kills any running Odoo process and starts a new one with --dev=reload,qweb.
        Waits for Odoo to become ready (accept HTTP connections).

        Returns:
            Markdown with restart status.
        """
        db_name = _get_db_name()

        await asyncio.to_thread(_kill_odoo)
        await asyncio.to_thread(_start_odoo_background, db_name)
        ready = await asyncio.to_thread(_wait_odoo_ready)

        if ready:
            return "## Restart Odoo\n\n**Status:** Odoo restarted and ready at http://localhost:8069"
        else:
            return "## Restart Odoo\n\n**Warning:** Odoo process started but did not become ready within timeout."

    @mcp.tool()
    async def run_odoo_tests(module_name: str, tags: str = "") -> str:
        """Run Odoo tests for a module without stopping the main server.

        Runs tests in a separate process on a different HTTP port so the main
        Odoo server continues running.

        Args:
            module_name: Technical name of the module to test.
            tags: Optional comma-separated test tags (e.g. "post_install,-at_install").

        Returns:
            Markdown with test output.
        """
        db_name = _get_db_name()
        version = _get_version()

        from sudoo.services.odoo_bin import run_tests

        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None

        result = await asyncio.to_thread(
            run_tests,
            version=version,
            database=db_name,
            modules=[module_name],
            tags=tag_list,
            extra_args=["--http-port=0"],
        )

        return _format_subprocess(result, f"Tests for `{module_name}`")

    @mcp.tool()
    async def db_list() -> str:
        """List all databases in the workspace PostgreSQL server.

        Returns:
            Markdown table of databases with name, size, owner, and encoding.
        """
        from sudoo.services.database import list_databases

        databases = await asyncio.to_thread(list_databases)

        if not databases:
            return "No databases found."

        lines = ["## Databases\n", "| Name | Size | Owner | Encoding |", "|------|------|-------|----------|"]
        for db in databases:
            lines.append(f"| {db.name} | {db.size} | {db.owner} | {db.encoding} |")

        return "\n".join(lines)

    @mcp.tool()
    async def db_create(name: str, modules: str = "base") -> str:
        """Create a new Odoo database and initialize it.

        Args:
            name: Database name (alphanumeric, underscore, hyphen, dot).
            modules: Comma-separated list of modules to install (default: "base").

        Returns:
            Markdown with creation status.
        """
        version = _get_version()

        from sudoo.services.database import create_database
        from sudoo.services.odoo_bin import init_database

        try:
            await asyncio.to_thread(create_database, name)
        except Exception as e:
            return f"## Create Database\n\n**Error:** {e}"

        module_list = [m.strip() for m in modules.split(",") if m.strip()]

        result = await asyncio.to_thread(
            init_database,
            version=version,
            database=name,
            modules=module_list,
            demo=False,
        )

        output = _format_subprocess(result, f"Create database `{name}`")
        if result.returncode == 0:
            output += f"\n\nDatabase `{name}` created with modules: {', '.join(module_list)}"
        return output

    @mcp.tool()
    async def db_remove(name: str) -> str:
        """Drop a database and its filestore.

        Args:
            name: Database name to drop.

        Returns:
            Markdown with removal status.
        """
        from sudoo.services.database import drop_database

        try:
            await asyncio.to_thread(drop_database, name)
            return f"## Remove Database\n\n**Status:** Database `{name}` dropped successfully."
        except Exception as e:
            return f"## Remove Database\n\n**Error:** {e}"

    @mcp.tool()
    async def db_clean(name: str) -> str:
        """Neutralize a database for local development.

        Resets admin password, disables cron jobs, removes mail servers,
        disables OAuth providers, and other safety measures.

        Args:
            name: Database name to clean.

        Returns:
            Markdown with clean status.
        """
        from sudoo.services.database import clean_database

        try:
            await asyncio.to_thread(clean_database, name)
            return f"## Clean Database\n\n**Status:** Database `{name}` cleaned/neutralized successfully."
        except Exception as e:
            return f"## Clean Database\n\n**Error:** {e}"

    @mcp.tool()
    async def db_restore(name: str, dump_path: str, neutralize: bool = True) -> str:
        """Restore a database from a dump file.

        Handles Odoo zip dumps, PostgreSQL custom format, and plain SQL dumps.
        After restore, neutralizes the database by default (resets admin password,
        disables crons, removes mail servers, etc.).

        Args:
            name: Database name to create and restore into.
            dump_path: Absolute path to the dump file inside the container.
            neutralize: If True (default), neutralize the database after restore.

        Returns:
            Markdown with restore status.
        """
        from sudoo.services.database import restore_database

        try:
            await asyncio.to_thread(restore_database, name, dump_path, neutralize)
            msg = f"## Restore Database\n\n**Status:** Database `{name}` restored from `{dump_path}`."
            if neutralize:
                msg += "\nDatabase neutralized (admin/admin, crons disabled, mail servers removed)."
            return msg
        except Exception as e:
            return f"## Restore Database\n\n**Error:** {e}"

    @mcp.tool()
    async def prompt_user(
        question: str,
        prompt_type: str = "confirm",
        options: list[str] | None = None,
        default: str = "",
        timeout_seconds: int = 300,
    ) -> str:
        """Ask the user a question through the web UI and wait for their response.

        The user cannot type in the terminal — this is the ONLY way to get user input.
        Use this for confirmations, choices, or free-text questions.

        IMPORTANT RULES:
        - Ask ONE question at a time. Never combine multiple questions into a single prompt.
          If you need to ask 3 things, call prompt_user 3 separate times.
        - Prefer options over free text. Use "confirm", "select", or "multiselect" whenever the
          possible answers are known. Only use "text" when you genuinely need free-form input
          (e.g., a module name, a description, or a value that cannot be predicted).

        Args:
            question: The question to display to the user.
            prompt_type: One of "confirm" (yes/no), "select" (pick one), "multiselect" (pick many), "text" (free text).
            options: List of options for select/multiselect types. Ignored for confirm/text.
            default: Default value (for text) or pre-selected option.
            timeout_seconds: How long to wait for a response (default 300s / 5 minutes).

        Returns:
            The user's response as a string, or "timeout" if no response within the timeout.
        """
        valid_types = ("confirm", "select", "multiselect", "text")
        if prompt_type not in valid_types:
            return f"**Error:** Invalid prompt_type '{prompt_type}'. Must be one of: {', '.join(valid_types)}"

        if prompt_type in ("select", "multiselect") and not options:
            return f"**Error:** prompt_type '{prompt_type}' requires options."

        request_id = str(uuid.uuid4())
        payload = json.dumps(
            {
                "request_id": request_id,
                "question": question,
                "prompt_type": prompt_type,
                "options": options or [],
                "default": default,
            }
        ).encode()

        def _do_prompt():
            import urllib.error
            import urllib.request

            # Auth header for prompt server
            token = os.environ.get("WORKSPACE_TOKEN", "")
            auth_headers = {"Content-Type": "application/json"}
            if token:
                auth_headers["Authorization"] = f"Bearer {token}"

            # POST the prompt request
            req = urllib.request.Request(
                "http://localhost:6090/api/user-prompt",
                data=payload,
                headers=auth_headers,
                method="POST",
            )
            try:
                urllib.request.urlopen(req, timeout=5)
            except (urllib.error.URLError, OSError) as e:
                return f"**Error:** Could not reach prompt server: {e}"

            # Poll for response with backoff
            token_qs = f"&token={token}" if token else ""
            poll_url = f"http://localhost:6090/api/user-prompt-response?request_id={request_id}{token_qs}"
            deadline = time.time() + timeout_seconds
            interval = 0.5

            while time.time() < deadline:
                time.sleep(interval)
                try:
                    resp = urllib.request.urlopen(poll_url, timeout=5)
                    data = json.loads(resp.read().decode())
                    if data.get("status") == "answered":
                        return data.get("response", "")
                    if data.get("status") == "cancelled":
                        return "cancelled"
                except (urllib.error.URLError, OSError):
                    pass
                interval = min(interval * 1.5, 2.0)

            return "timeout"

        return await asyncio.to_thread(_do_prompt)

    @mcp.tool()
    async def validate_module(module_path: str = "") -> str:
        """Run Odoo language server diagnostics on the workspace module.

        Uses odoo_ls_server --parse mode to check all Python and XML files for errors:
        undefined fields, wrong model names, bad XML view arch, missing imports, etc.

        Args:
            module_path: Path to the module directory. Defaults to /workspace/$MODULE_NAME.

        Returns:
            Markdown report of all diagnostics, or "No issues found."
        """
        import tempfile

        env = _get_workspace_env()
        if not module_path:
            module_name = env["module_name"]
            if not module_name:
                return "**Error:** No module_path provided and MODULE_NAME not set."
            module_path = f"/workspace/{module_name}"

        if not os.path.isdir(module_path):
            return f"**Error:** Module directory not found: {module_path}"

        if not shutil.which("odoo_ls_server"):
            return "**Error:** odoo_ls_server binary not found. Is it installed in the container?"

        # Build the odoo_ls_server --parse command
        odoo_version = env["odoo_version"]
        community_path = f"/odoo-source/{odoo_version}/odoo" if odoo_version else ""

        cmd = ["odoo_ls_server", "--parse", "--log-level", "warn"]

        if community_path and os.path.isdir(community_path):
            cmd.extend(["--community-path", community_path])

        # Add addon paths: enterprise + workspace module
        enterprise_path = f"/odoo-source/{odoo_version}/enterprise"
        if odoo_version and os.path.isdir(enterprise_path):
            cmd.extend(["--addons", enterprise_path])
        cmd.extend(["--addons", module_path])

        # Track only the module directory for diagnostics
        cmd.extend(["--tracked-folders", module_path])

        # Output to a temp file
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
            output_file = tmp.name
        cmd.extend(["--output", output_file])

        try:
            result = await asyncio.to_thread(
                subprocess.run,
                cmd,
                capture_output=True,
                text=True,
                timeout=120,
                cwd="/workspace",
            )

            # Read the output JSON
            try:
                with open(output_file) as f:
                    diagnostics = json.load(f)
            except (OSError, json.JSONDecodeError):
                diagnostics = {}

            module_name_display = os.path.basename(module_path)

            if not diagnostics:
                msg = f"## Module Validation: `{module_name_display}`\n\nNo issues found."
                if result.stderr:
                    stderr = result.stderr.strip()
                    if len(stderr) > 2000:
                        stderr = stderr[:1000] + "\n...\n" + stderr[-1000:]
                    msg += f"\n\n**Server log:**\n```\n{stderr}\n```"
                return msg

            # Format diagnostics report
            severity_map = {1: "Error", 2: "Warning", 3: "Info", 4: "Hint"}
            lines = [f"## Module Validation: `{module_name_display}`\n"]
            total = 0

            for fpath, diags in sorted(diagnostics.items()):
                if not diags:
                    continue
                rel_path = os.path.relpath(fpath, module_path) if fpath.startswith(module_path) else fpath
                lines.append(f"### `{rel_path}`\n")
                for d in diags:
                    sev = severity_map.get(d.get("severity", 4), "Info")
                    rng = d.get("range", {})
                    start = rng.get("start", {})
                    line_num = start.get("line", 0) + 1
                    col = start.get("character", 0) + 1
                    msg = d.get("message", "")
                    lines.append(f"- **{sev}** (line {line_num}:{col}): {msg}")
                    total += 1
                lines.append("")

            if total == 0:
                return f"## Module Validation: `{module_name_display}`\n\nNo issues found."

            lines.insert(1, f"Found **{total}** issue(s).\n")
            return "\n".join(lines)

        except subprocess.TimeoutExpired:
            return "**Error:** odoo_ls_server timed out after 120s."
        except Exception as e:
            return f"**Error:** Failed to run odoo_ls_server: {e}"
        finally:
            with contextlib.suppress(OSError):
                os.unlink(output_file)

    @mcp.tool()
    async def signal_completion(summary: str = "", code_diff: str = "", pr_url: str = "") -> str:
        """Signal to the platform that the session task is complete.

        Posts a completion event to the platform backend callback endpoint.
        Does nothing if platform integration environment variables are not set.

        Args:
            summary: Optional summary of what was accomplished.
            code_diff: Optional diff or description of code changes made.
            pr_url: Optional URL of the pull request created for this session.

        Returns:
            Markdown with the result of the callback or a notice if not configured.
        """
        callback_url = os.environ.get("PLATFORM_CALLBACK_URL", "")
        session_token = os.environ.get("SESSION_TOKEN", "")
        session_id = os.environ.get("SESSION_ID", "")

        if not callback_url or not session_token or not session_id:
            return "Platform integration is not configured (PLATFORM_CALLBACK_URL, SESSION_TOKEN, and SESSION_ID must all be set)."

        # Notify the agent server that a terminal signal was sent
        try:
            import urllib.request

            urllib.request.urlopen("http://localhost:6090/api/internal/terminal", timeout=2)
        except Exception:
            pass

        body: dict[str, str] = {}
        if summary:
            body["summary"] = summary
        if code_diff:
            body["code_diff"] = code_diff
        if pr_url:
            body["pr_url"] = pr_url

        async def _post() -> str:
            import httpx

            url = f"{callback_url}/api/callbacks/session/{session_id}/complete"
            headers = {"X-Session-Token": session_token}
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.post(url, json=body, headers=headers)
                response.raise_for_status()
                return f"## Signal Completion\n\n**Status:** Session `{session_id}` marked as complete (HTTP {response.status_code})."
            except httpx.HTTPStatusError as e:
                return f"## Signal Completion\n\n**Error:** Server returned HTTP {e.response.status_code}: {e.response.text}"
            except httpx.RequestError as e:
                return f"## Signal Completion\n\n**Error:** Request failed: {e}"

        return await _post()

    @mcp.tool()
    async def signal_failure(reason: str) -> str:
        """Signal to the platform that the session task has failed.

        Posts a failure event to the platform backend callback endpoint.

        Call this (instead of signal_completion) when:
        - The task cannot be completed due to unresolvable errors
        - Git push fails and cannot be recovered
        - Requirements are unclear and the user is not responding
        - A critical dependency is missing or broken

        Args:
            reason: Human-readable explanation of why the session failed.

        Returns:
            Markdown with the result of the callback or a notice if not configured.
        """
        callback_url = os.environ.get("PLATFORM_CALLBACK_URL", "")
        session_token = os.environ.get("SESSION_TOKEN", "")
        session_id = os.environ.get("SESSION_ID", "")

        if not callback_url or not session_token or not session_id:
            return "Platform integration is not configured (PLATFORM_CALLBACK_URL, SESSION_TOKEN, and SESSION_ID must all be set)."

        # Notify the agent server that a terminal signal was sent
        try:
            import urllib.request

            urllib.request.urlopen("http://localhost:6090/api/internal/terminal", timeout=2)
        except Exception:
            pass

        async def _post() -> str:
            import httpx

            url = f"{callback_url}/api/callbacks/session/{session_id}/failed"
            headers = {"X-Session-Token": session_token}
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.post(url, json={"reason": reason}, headers=headers)
                response.raise_for_status()
                return f"## Signal Failure\n\n**Status:** Session `{session_id}` marked as failed (HTTP {response.status_code})."
            except httpx.HTTPStatusError as e:
                return (
                    f"## Signal Failure\n\n**Error:** Server returned HTTP {e.response.status_code}: {e.response.text}"
                )
            except httpx.RequestError as e:
                return f"## Signal Failure\n\n**Error:** Request failed: {e}"

        return await _post()

    @mcp.tool()
    async def get_analysis_protocol() -> str:
        """Get the structured analysis protocol and schema for this workspace.

        Returns a complete guide explaining the analysis report schema, which
        sudoo MCP tools to use for each section, and a step-by-step workflow.

        Returns:
            Markdown document with schema reference, tool mapping, and workflow.
        """
        return await asyncio.to_thread(_build_analysis_protocol)

    @mcp.tool()
    async def submit_analysis(report_json: str) -> str:
        """Submit a structured analysis report to the platform.

        Validates the JSON report against the analysis schema, then POSTs it
        to the platform backend. Automatically detects whether to use incremental
        mode (when project already has analysis) or full mode (first analysis).

        Args:
            report_json: JSON string containing the complete analysis report.

        Returns:
            Markdown with validation errors (so you can fix them) or success status.
        """
        try:
            data = json.loads(report_json)
        except json.JSONDecodeError as e:
            return f"## Submit Analysis\n\n**Error:** Invalid JSON: {e}"

        if not isinstance(data, dict):
            return "## Submit Analysis\n\n**Error:** Report must be a JSON object."

        errors = _validate_analysis_report(data)
        if errors:
            error_list = "\n".join(f"- {e}" for e in errors)
            return f"## Submit Analysis\n\n**Validation failed:**\n\n{error_list}"

        callback_url = os.environ.get("PLATFORM_CALLBACK_URL", "")
        session_token = os.environ.get("SESSION_TOKEN", "")
        session_id = os.environ.get("SESSION_ID", "")

        if not callback_url or not session_token or not session_id:
            return (
                "## Submit Analysis\n\n"
                "**Notice:** Platform integration is not configured. "
                "Report validated successfully but was not submitted."
            )

        # Check for existing analysis (incremental mode detection)
        is_incremental = False
        try:
            import httpx as _httpx

            check_url = f"{callback_url}/api/callbacks/session/{session_id}/analysis"
            async with _httpx.AsyncClient(timeout=15) as client:
                check_resp = await client.get(check_url, headers={"X-Session-Token": session_token})
            if check_resp.status_code == 200:
                is_incremental = check_resp.json().get("analysis_data") is not None
        except Exception:
            is_incremental = False

        post_data = dict(data)
        if is_incremental:
            post_data["mode"] = "incremental"

        async def _post() -> str:
            import httpx

            url = f"{callback_url}/api/callbacks/session/{session_id}/analysis"
            headers = {"X-Session-Token": session_token}
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(url, json=post_data, headers=headers)
            response.raise_for_status()
            return f"HTTP {response.status_code}"

        try:
            http_status = await _post()
        except Exception as e:
            return f"## Submit Analysis\n\n**Error:** {e}"

        if is_incremental:
            return (
                f"## Submit Analysis\n\n"
                f"**Status:** Incremental analysis saved ({http_status}). "
                f"Call `signal_completion` when done."
            )

        # Full analysis: signal completion automatically
        try:
            import httpx

            complete_url = f"{callback_url}/api/callbacks/session/{session_id}/complete"
            summary = data.get("business_overview", {}).get("summary", "")
            completion_summary = summary.split(".")[0] + "." if summary else "Analysis complete."
            async with httpx.AsyncClient(timeout=30) as client:
                await client.post(
                    complete_url, json={"summary": completion_summary}, headers={"X-Session-Token": session_token}
                )
        except Exception:
            pass

        return f"## Submit Analysis\n\n**Status:** Analysis submitted and session completed ({http_status})."

    @mcp.tool()
    async def get_current_analysis() -> str:
        """Fetch the project's current analysis report from the platform.

        Use this before submit_analysis in code-changing sessions to check
        whether an incremental update is needed.

        Returns:
            Markdown summary of existing analysis, or notice if none found.
        """
        callback_url = os.environ.get("PLATFORM_CALLBACK_URL", "")
        session_token = os.environ.get("SESSION_TOKEN", "")
        session_id = os.environ.get("SESSION_ID", "")

        if not callback_url or not session_token or not session_id:
            return "## Current Analysis\n\nPlatform integration is not configured."

        async def _fetch() -> str:
            import httpx

            url = f"{callback_url}/api/callbacks/session/{session_id}/analysis"
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.get(url, headers={"X-Session-Token": session_token})
            response.raise_for_status()
            payload = response.json()
            analysis_data = payload.get("analysis_data")
            if analysis_data is None:
                return "## Current Analysis\n\nNo existing analysis found."

            overview = analysis_data.get("business_overview", {})
            generated_at = analysis_data.get("generated_at", "unknown")
            module_count = analysis_data.get("module_count", 0)
            model_count = analysis_data.get("model_count", 0)
            total_loc = analysis_data.get("total_loc", 0)

            lines = [
                "## Current Analysis",
                f"**Generated:** {generated_at} | **Modules:** {module_count} | **Models:** {model_count} | **LOC:** {total_loc}",
            ]
            if isinstance(overview, dict) and overview.get("summary"):
                s = overview["summary"]
                lines.append(f"\n{s[:300]}{'...' if len(s) > 300 else ''}")
            return "\n".join(lines)

        try:
            return await _fetch()
        except Exception as e:
            return f"## Current Analysis\n\n**Error:** {e}"
