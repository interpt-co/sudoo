"""Agent CLI runners (Claude Code CLI & Gemini CLI) with exact token/cost/tool telemetry."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from evals.config import EVAL_DATA_DIR, ODOO_SOURCE_ROOT, SUDOO_PYTHON, SUDOO_REPO_ROOT
from evals.schema import ArmConfig, EvalTask, RunTelemetry

logger = logging.getLogger(__name__)

# Built-in tools to block so agents cannot run odoo-bin in a loop or search the web.
BLOCKED_BUILTIN_TOOLS = "Bash,WebFetch,WebSearch,Agent,Task,NotebookEdit"


def build_arm_prompt(task: EvalTask, arm: ArmConfig, workspace_dir: Path) -> str:
    """Build an apples-to-apples task prompt tailored only with the arm's allowed resources."""
    parts = [
        f"You are developing an Odoo {task.version} module inside `{workspace_dir}`.",
        f"Target Odoo version: **{task.version}**.",
        f"Target module directory: `{workspace_dir / task.module_name}`.",
        "",
        "Rules:",
        "- Edit/create all required files directly inside the workspace.",
        f"- Follow Odoo {task.version} best practices, API conventions, security rules, and coding standards strictly.",
        "- Do NOT rely on external web searches or running shell commands.",
        "- When finished, summarize the exact files you created/modified.",
    ]

    if arm.allow_raw_source:
        src_dir = ODOO_SOURCE_ROOT / task.version
        parts.extend(
            [
                "",
                f"Reference source available: full Odoo {task.version} source code is mounted at `{src_dir}` "
                "(Community in `odoo/addons`, core in `odoo/odoo`, Enterprise in `enterprise`). "
                "You may search and read files there as needed.",
            ]
        )
    elif arm.mcp_profile is not None:
        parts.extend(
            [
                "",
                "You have the `sudoo` MCP server connected with Odoo intelligence tools. "
                "Use the `sudoo` MCP tools to inspect models, fields, methods, views/xpaths, frontend OWL/JS, "
                "security, routes, version conventions, gotchas, and validate your module before finishing. "
                "Do NOT read files outside the workspace directory directly.",
            ]
        )
    else:
        parts.extend(
            [
                "",
                "Work strictly within the workspace directory using your own Odoo knowledge. "
                "Do NOT read files outside the workspace directory.",
            ]
        )

    if arm.extra_instructions:
        parts.extend(["", arm.extra_instructions])

    parts.extend(["", "## Task Specification", "", task.prompt])
    return "\n".join(parts)


def build_mcp_config_dict(arm: ArmConfig, *, include_pythonpath: bool = True) -> dict[str, Any]:
    """Generate the MCP server config JSON for an arm."""
    if arm.mcp_profile is None:
        return {"mcpServers": {}}

    # What a new user has: the downloaded Community data and no Odoo source. Both folders are named here, because the
    # server would look for a source and for older data on this computer otherwise.
    no_source = EVAL_DATA_DIR / "no_odoo_source"
    no_source.mkdir(parents=True, exist_ok=True)
    env = {
        "ODOO_SOURCE_PATH": str(no_source),
        "SUDOO_CACHE_DIR": arm.mcp_cache_dir or str(EVAL_DATA_DIR / "community_data"),
    }
    if include_pythonpath:
        env["PYTHONPATH"] = str(SUDOO_REPO_ROOT)

    return {
        "mcpServers": {
            "sudoo": {
                "command": str(SUDOO_PYTHON),
                "args": ["-m", "sudoo.mcp.server", "--profile", arm.mcp_profile],
                "env": env,
            }
        }
    }


# Published per-1M-token USD pricing for Gemini 3.x API tiers (input, cached_input, output_incl_thinking)
_GEMINI_PRICING_PER_1M: dict[str, tuple[float, float, float]] = {
    "flash-lite": (0.25, 0.025, 1.50),
    "flash": (0.50, 0.05, 3.00),
    "pro": (2.00, 0.20, 12.00),
}


def _estimate_gemini_cost_usd(model: str, input_tokens: int, cached_tokens: int, output_tokens: int) -> float:
    m = (model or "").lower()
    if "lite" in m:
        in_rate, cache_rate, out_rate = _GEMINI_PRICING_PER_1M["flash-lite"]
    elif "pro" in m:
        in_rate, cache_rate, out_rate = _GEMINI_PRICING_PER_1M["pro"]
    else:
        in_rate, cache_rate, out_rate = _GEMINI_PRICING_PER_1M["flash"]
    uncached_in = max(0, input_tokens - cached_tokens)
    cost = (uncached_in * in_rate + cached_tokens * cache_rate + output_tokens * out_rate) / 1_000_000.0
    return round(cost, 6)


def _is_raw_odoo_source_path(value: Any) -> bool:
    if isinstance(value, str):
        return "/work/src/odoo" in value or "/odoo/addons/" in value
    if isinstance(value, dict):
        return any(_is_raw_odoo_source_path(v) for v in value.values())
    if isinstance(value, list):
        return any(_is_raw_odoo_source_path(v) for v in value)
    return False


class ClaudeCLIRunner:
    """Runs an evaluation task via headless `claude -p --output-format stream-json`."""

    provider = "claude"

    def run(
        self,
        task: EvalTask,
        arm: ArmConfig,
        model: str,
        workspace_dir: Path,
        transcript_path: Path,
    ) -> RunTelemetry:
        telemetry = RunTelemetry(
            provider=self.provider,
            model=model,
            arm=arm.name,
            task_id=task.id,
            version=task.version,
            layer=task.layer,
        )

        prompt = build_arm_prompt(task, arm, workspace_dir)
        mcp_cfg = build_mcp_config_dict(arm)
        mcp_cfg_path = workspace_dir.parent / f"mcp_config_{arm.name}.json"
        mcp_cfg_path.write_text(json.dumps(mcp_cfg, indent=2), encoding="utf-8")

        cmd = [
            "claude",
            "-p",
            prompt,
            "--model",
            model,
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "bypassPermissions",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--mcp-config",
            str(mcp_cfg_path),
            "--disallowedTools",
            BLOCKED_BUILTIN_TOOLS,
        ]

        if arm.allow_raw_source:
            src_dir = ODOO_SOURCE_ROOT / task.version
            if src_dir.is_dir():
                cmd.extend(["--add-dir", str(src_dir)])

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace_dir),
                capture_output=True,
                text=True,
                timeout=task.timeout_seconds,
            )
            telemetry.wall_seconds = round(time.monotonic() - t0, 2)
        except subprocess.TimeoutExpired as exc:
            telemetry.wall_seconds = round(time.monotonic() - t0, 2)
            telemetry.error = f"Timeout after {task.timeout_seconds}s"
            out_s = (
                exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            )
            err_s = (
                exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            )
            transcript_path.write_text(
                out_s + "\n--- STDERR ---\n" + err_s,
                encoding="utf-8",
            )
            return telemetry

        transcript_path.write_text(
            proc.stdout + ("\n--- STDERR ---\n" + proc.stderr if proc.stderr else ""),
            encoding="utf-8",
        )

        if proc.returncode != 0 and not proc.stdout.strip():
            telemetry.error = f"claude exited with code {proc.returncode}: {proc.stderr[:500]}"
            return telemetry

        # Parse stream-json events
        for raw_line in proc.stdout.splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type == "system" and ev.get("subtype") == "init":
                servers = ev.get("mcp_servers") or []
                for srv in servers:
                    if isinstance(srv, dict) and srv.get("name") == "sudoo" and srv.get("status") == "connected":
                        telemetry.mcp_connected = True
            elif ev_type == "assistant":
                msg = ev.get("message") or {}
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        tname = str(block.get("name") or "unknown")
                        telemetry.tool_calls[tname] = telemetry.tool_calls.get(tname, 0) + 1
                        telemetry.total_tool_calls += 1
                        if tname.startswith("mcp__sudoo__"):
                            telemetry.mcp_calls += 1
                        elif tname in ("Read", "Grep", "Glob") and _is_raw_odoo_source_path(block.get("input")):
                            telemetry.raw_source_reads += 1
            elif ev_type == "result":
                telemetry.api_ms = int(ev.get("duration_api_ms") or 0)
                telemetry.num_turns = int(ev.get("num_turns") or 0)
                telemetry.cost_usd = round(float(ev.get("total_cost_usd") or 0.0), 6)
                usage = ev.get("usage") or {}
                telemetry.input_tokens = int(usage.get("input_tokens") or 0)
                telemetry.output_tokens = int(usage.get("output_tokens") or 0)
                telemetry.cache_read_tokens = int(usage.get("cache_read_input_tokens") or 0)
                telemetry.cache_creation_tokens = int(usage.get("cache_creation_input_tokens") or 0)
                telemetry.total_tokens = (
                    telemetry.input_tokens
                    + telemetry.output_tokens
                    + telemetry.cache_read_tokens
                    + telemetry.cache_creation_tokens
                )
                if ev.get("is_error"):
                    telemetry.error = str(ev.get("result") or "claude returned is_error=true")[:500]

        if arm.mcp_profile is not None and not telemetry.mcp_connected and not telemetry.error:
            telemetry.error = "sudoo MCP server did not report status=connected in Claude init event"

        return telemetry


class GeminiCLIRunner:
    """Runs an evaluation task via headless `gemini -p -o stream-json`."""

    provider = "gemini"

    def run(
        self,
        task: EvalTask,
        arm: ArmConfig,
        model: str,
        workspace_dir: Path,
        transcript_path: Path,
    ) -> RunTelemetry:
        telemetry = RunTelemetry(
            provider=self.provider,
            model=model,
            arm=arm.name,
            task_id=task.id,
            version=task.version,
            layer=task.layer,
        )

        prompt = build_arm_prompt(task, arm, workspace_dir)
        mcp_cfg = build_mcp_config_dict(arm, include_pythonpath=False)

        # Write project-local .gemini/settings.json inside the isolated workspace
        gemini_dir = workspace_dir / ".gemini"
        gemini_dir.mkdir(parents=True, exist_ok=True)
        settings_payload: dict[str, Any] = {
            "mcpServers": mcp_cfg.get("mcpServers", {}),
            "tools": {"exclude": ["run_shell_command", "google_web_search", "web_fetch"]},
        }
        if os.environ.get("GEMINI_API_KEY"):
            settings_payload["security"] = {"auth": {"selectedType": "gemini-api-key"}}
        (gemini_dir / "settings.json").write_text(json.dumps(settings_payload, indent=2), encoding="utf-8")

        cmd = [
            "gemini",
            "-p",
            prompt,
            "-m",
            model,
            "-o",
            "stream-json",
            "--approval-mode",
            "yolo",
            "--skip-trust",
        ]
        if arm.mcp_profile is not None:
            cmd.extend(["--allowed-mcp-server-names", "sudoo"])
        if arm.allow_raw_source:
            src_dir = ODOO_SOURCE_ROOT / task.version
            if src_dir.is_dir():
                cmd.extend(["--include-directories", str(src_dir)])

        env = os.environ.copy()
        env["GEMINI_CLI_TRUST_WORKSPACE"] = "true"

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace_dir),
                capture_output=True,
                text=True,
                env=env,
                timeout=task.timeout_seconds,
            )
            telemetry.wall_seconds = round(time.monotonic() - t0, 2)
        except subprocess.TimeoutExpired as exc:
            telemetry.wall_seconds = round(time.monotonic() - t0, 2)
            telemetry.error = f"Timeout after {task.timeout_seconds}s"
            out_s = (
                exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            )
            err_s = (
                exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            )
            transcript_path.write_text(
                out_s + "\n--- STDERR ---\n" + err_s,
                encoding="utf-8",
            )
            return telemetry

        transcript_path.write_text(
            proc.stdout + ("\n--- STDERR ---\n" + proc.stderr if proc.stderr else ""),
            encoding="utf-8",
        )

        # Clean up temporary .gemini settings before grading
        settings_file = gemini_dir / "settings.json"
        if settings_file.is_file():
            settings_file.unlink()
        with contextlib.suppress(OSError):
            gemini_dir.rmdir()

        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout).strip()[:600]
            telemetry.error = f"gemini exited with code {proc.returncode}: {err_msg}"
            return telemetry

        for raw_line in proc.stdout.splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type == "tool_use":
                tname = str(ev.get("tool_name") or ev.get("name") or "unknown")
                telemetry.tool_calls[tname] = telemetry.tool_calls.get(tname, 0) + 1
                telemetry.total_tool_calls += 1
                if "sudoo" in tname or tname.startswith("odoo_"):
                    telemetry.mcp_calls += 1
                    telemetry.mcp_connected = True
                elif _is_raw_odoo_source_path(ev.get("parameters") or ev.get("args")):
                    telemetry.raw_source_reads += 1
            elif ev_type == "result":
                if ev.get("status") == "error":
                    err_obj = ev.get("error") or {}
                    telemetry.error = str(err_obj.get("message") or err_obj)[:500]
                stats = ev.get("stats") or {}
                telemetry.input_tokens = int(stats.get("input_tokens") or 0)
                telemetry.output_tokens = int(stats.get("output_tokens") or 0)
                telemetry.cache_read_tokens = int(stats.get("cached") or 0)
                telemetry.total_tokens = int(
                    stats.get("total_tokens") or (telemetry.input_tokens + telemetry.output_tokens)
                )
                # Billable output includes thinking tokens (total_tokens - input_tokens) when > output_tokens
                billable_out = max(telemetry.output_tokens, max(0, telemetry.total_tokens - telemetry.input_tokens))
                telemetry.cost_usd = _estimate_gemini_cost_usd(
                    model, telemetry.input_tokens, telemetry.cache_read_tokens, billable_out
                )
                telemetry.api_ms = int(stats.get("duration_ms") or 0)
                telemetry.num_turns = int(stats.get("tool_calls") or 0) + 1

        return telemetry


def get_runner(provider: str) -> ClaudeCLIRunner | GeminiCLIRunner:
    p = provider.strip().lower()
    if p == "claude":
        return ClaudeCLIRunner()
    if p == "gemini":
        return GeminiCLIRunner()
    raise ValueError(f"Unknown provider '{provider}'. Supported: claude, gemini")
