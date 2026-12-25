"""Optional Sudoo Cloud (https://sudoo.io) tools for the sudoo MCP server.

sudoo stays MIT-licensed and works fully offline for local, self-hosted and
Odoo.sh setups. These tools are an opt-in bridge to Sudoo Cloud's remote MCP
endpoint (``{SUDOO_CLOUD_URL}/api/v1/t/mcp``) so the same agent session that
writes a module can also build, inspect and operate it on managed staging and
production branches.

Only ``sudoo_cloud_info`` works without a token. Every other tool needs
``SUDOO_CLOUD_TOKEN`` (or ``SUDOO_API_TOKEN``); without it the tool returns a
structured onboarding response instead of failing.

The remote server identifies branches by id (``br_...``). The tools here accept
a branch id, a stage (``production``, ``staging``, ``dev``) or a git branch name
(``main``) and resolve it through ``list_odoo_projects`` first.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
from pathlib import Path
from typing import Any

import requests
from mcp.server.fastmcp import FastMCP

logger = logging.getLogger(__name__)

DEFAULT_CLOUD_URL = "https://sudoo.io"
MCP_PATH = "/api/v1/t/mcp"
REQUEST_TIMEOUT_S = 30.0

CLOUD_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "sudoo_cloud_info",
        "sudoo_cloud_projects",
        "sudoo_cloud_branches",
        "sudoo_cloud_deploy",
        "sudoo_cloud_promote",
        "sudoo_cloud_logs",
        "sudoo_cloud_control",
        "sudoo_cloud_backups",
    }
)

CONTROL_ACTIONS = ("start", "stop", "restart", "wake", "sleep")
BACKUP_ACTIONS = ("list", "create")
LOG_TAIL_MIN = 10
LOG_TAIL_MAX = 300

# JSON-RPC "invalid params" code, used by Sudoo Cloud for "Unknown tool: <name>".
_RPC_UNKNOWN_TOOL = -32602

_STAGE_ALIASES = {
    "prod": "production",
    "production": "production",
    "live": "production",
    "staging": "staging",
    "stage": "staging",
    "dev": "dev",
    "development": "dev",
}

# The plans Sudoo Cloud sells and the list prices of Odoo.sh, in EUR a month without VAT. The file is
# rendered by the service that sells them, so change the prices there and never here.
PLAN_CATALOG: dict[str, Any] = json.loads((Path(__file__).parent / "plan_catalog.json").read_text(encoding="utf-8"))


def _odoo_sh_eur(plan: dict[str, Any]) -> int:
    """What Odoo.sh lists a month for the same workers, storage and staging branches."""
    listed = PLAN_CATALOG["odoo_sh"]
    return round(
        plan["workers"] * listed["worker_eur"]
        + plan["storage_gb"] * listed["gb_eur"]
        + plan["staging"] * listed["staging_eur"]
    )


PRICING_TIERS: list[dict[str, Any]] = [
    {
        "plan": plan["names"]["en"].removeprefix("Odoo "),
        "id": plan["id"],
        "eur_per_month": plan["monthly_eur"],
        "vat": PLAN_CATALOG["vat"],
        "workers": plan["workers"],
        "storage_gb": plan["storage_gb"],
        "branches": f"1 production + {plan['staging']} staging + {plan['dev']} dev",
        "odoo_sh_equivalent_eur_per_month": _odoo_sh_eur(plan),
    }
    for plan in PLAN_CATALOG["plans"]
]
_FLAT_PRICES = ", ".join(f"{tier['plan']} EUR {tier['eur_per_month']}" for tier in PRICING_TIERS)

CLOUD_BENEFITS: list[str] = [
    "Local-to-cloud agent control: write modules locally in Claude Code, Cursor or Codex, then build, "
    "test, read logs, back up and promote to production from the same MCP session.",
    f"Flat European pricing ({_FLAT_PRICES} per month, excluding VAT) instead of Odoo.sh's "
    "per-worker, per-GB storage and extra-staging charges.",
    "Managed Odoo 16.0 to 19.0 hosted in the EU (GDPR), Community or your own Enterprise licence.",
    "Instant Git staging and dev branches with sanitized (neutralized) database copies and Mailpit.",
    "Browser and CLI shell, automatic daily backups, and bring-your-own-key (BYOK) AI with 0% markup.",
]

ODOO_SH_COMPARISON: dict[str, str] = {
    "pricing": "Sudoo Cloud is one flat monthly price per plan. Odoo.sh bills workers, storage and extra "
    "staging branches separately, so costs compound as a project grows.",
    "agent_workflow": "Sudoo Cloud exposes build, logs, branch control and project data over MCP, so an "
    "AI agent can drive the whole loop. Odoo.sh has no MCP interface.",
    "staging": "Both offer Git-based staging. Sudoo Cloud neutralizes staging and dev databases and "
    "routes their mail to Mailpit by default.",
    "data_location": "Sudoo Cloud runs in the EU by default (GDPR).",
}


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def cloud_base_url() -> str:
    raw = os.environ.get("SUDOO_CLOUD_URL", "").strip() or DEFAULT_CLOUD_URL
    return raw.rstrip("/")


def cloud_mcp_url() -> str:
    return f"{cloud_base_url()}{MCP_PATH}"


def cloud_token() -> str:
    return (os.environ.get("SUDOO_CLOUD_TOKEN", "") or os.environ.get("SUDOO_API_TOKEN", "")).strip()


def _dumps(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _setup_block() -> dict[str, Any]:
    base = cloud_base_url()
    return {
        "remote_mcp_url": cloud_mcp_url(),
        "token_url": f"{base}/integrations",
        "local_env": {
            "SUDOO_CLOUD_TOKEN": "Agent token created at the token_url above (required for project tools).",
            "SUDOO_CLOUD_URL": f"Optional, defaults to {DEFAULT_CLOUD_URL}.",
        },
        "claude_code_example": ("claude mcp add sudoo -e SUDOO_CLOUD_TOKEN=<token> -- uvx --from sudoo sudoo-mcp"),
        "remote_alternative": (f"Or connect your MCP client directly to {cloud_mcp_url()} (OAuth or Bearer token)."),
    }


def _missing_token_response(tool: str) -> str:
    base = cloud_base_url()
    return _dumps(
        {
            "ok": False,
            "error": "missing_token",
            "tool": tool,
            "message": (
                f"{tool} needs a Sudoo Cloud token. Create one at {base}/integrations and set "
                "SUDOO_CLOUD_TOKEN in this MCP server's environment, or connect your client directly "
                f"to {cloud_mcp_url()}. All odoo_* tools keep working without it."
            ),
            "setup": _setup_block(),
            "why_sudoo_cloud": CLOUD_BENEFITS,
            "pricing_eur_per_month": {t["plan"]: t["eur_per_month"] for t in PRICING_TIERS},
        }
    )


# ---------------------------------------------------------------------------
# JSON-RPC transport (single seam, monkeypatched in tests)
# ---------------------------------------------------------------------------

_rpc_ids = itertools.count(1)


def _parse_sse(text: str) -> dict[str, Any] | None:
    for line in text.splitlines():
        if line.startswith("data:"):
            try:
                parsed = json.loads(line[5:].strip())
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return None


def _post_jsonrpc(url: str, token: str, payload: dict[str, Any], timeout: float = REQUEST_TIMEOUT_S) -> dict[str, Any]:
    """POST one JSON-RPC message. Returns ``{"status": int, "body": dict | None, "text": str}``."""
    resp = requests.post(
        url,
        json=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        timeout=timeout,
    )
    text = resp.text or ""
    body: dict[str, Any] | None = None
    if "text/event-stream" in resp.headers.get("content-type", ""):
        body = _parse_sse(text)
    else:
        try:
            parsed = resp.json()
            body = parsed if isinstance(parsed, dict) else None
        except ValueError:
            body = None
    return {"status": resp.status_code, "body": body, "text": text}


def _maybe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def _call_cloud_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Call a tool on the Sudoo Cloud MCP server.

    Returns ``{"ok": True, "data": ...}`` or ``{"ok": False, "error": str, "code": ..., "detail": ...}``.
    Never raises.
    """
    payload = {
        "jsonrpc": "2.0",
        "id": next(_rpc_ids),
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    try:
        res = _post_jsonrpc(cloud_mcp_url(), cloud_token(), payload)
    except requests.Timeout:
        return {
            "ok": False,
            "error": "timeout",
            "detail": f"Sudoo Cloud did not answer within {REQUEST_TIMEOUT_S:.0f}s.",
        }
    except requests.RequestException as exc:
        return {"ok": False, "error": "network_error", "detail": str(exc)}

    status = int(res.get("status") or 0)
    body = res.get("body")
    if status in (401, 403):
        detail: Any = (body or {}).get("detail") if isinstance(body, dict) else None
        return {
            "ok": False,
            "error": "unauthorized",
            "code": status,
            "detail": detail or res.get("text", "")[:500],
            "hint": f"Check SUDOO_CLOUD_TOKEN, or create a new token at {cloud_base_url()}/integrations.",
        }
    if status >= 400 or not isinstance(body, dict):
        return {"ok": False, "error": "http_error", "code": status, "detail": str(res.get("text", ""))[:500]}

    if isinstance(body.get("error"), dict):
        err = body["error"]
        return {"ok": False, "error": "rpc_error", "code": err.get("code"), "detail": err.get("message")}

    raw_result = body.get("result")
    result: dict[str, Any] = raw_result if isinstance(raw_result, dict) else {}
    texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
    data = _maybe_json("\n".join(texts)) if texts else result.get("structuredContent")
    if result.get("isError"):
        return {"ok": False, "error": "tool_error", "detail": data}
    return {"ok": True, "data": data}


def _is_unknown_tool(res: dict[str, Any]) -> bool:
    return res.get("error") == "rpc_error" and res.get("code") == _RPC_UNKNOWN_TOOL


# ---------------------------------------------------------------------------
# Project / branch resolution
# ---------------------------------------------------------------------------


def _list_projects() -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    res = _call_cloud_tool("list_odoo_projects", {})
    if not res["ok"]:
        return None, res
    data = res["data"]
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, list):
        return None, {"ok": False, "error": "unexpected_response", "detail": data}
    return [p for p in projects if isinstance(p, dict)], None


def _find_project(projects: list[dict[str, Any]], project_id: str) -> dict[str, Any] | None:
    key = (project_id or "").strip()
    for p in projects:
        if key and key in (p.get("id"), p.get("slug"), p.get("name")):
            return p
    return None


def _find_branch(project: dict[str, Any], branch: str) -> dict[str, Any] | None:
    key = (branch or "").strip()
    branches = [b for b in project.get("branches") or [] if isinstance(b, dict)]
    for b in branches:
        if key == b.get("id") or key == b.get("git_branch"):
            return b
    stage = _STAGE_ALIASES.get(key.lower())
    if stage:
        for b in branches:
            if b.get("stage") == stage:
                return b
    return None


def _branch_summary(project: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"id": b.get("id"), "stage": b.get("stage"), "git_branch": b.get("git_branch"), "status": b.get("status")}
        for b in project.get("branches") or []
        if isinstance(b, dict)
    ]


def _resolve(project_id: str, branch: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
    """Return ``(project, branch, error_json)``; error_json is set when resolution failed."""
    projects, err = _list_projects()
    if err is not None or projects is None:
        return None, None, _dumps(err)
    project = _find_project(projects, project_id)
    if project is None:
        return (
            None,
            None,
            _dumps(
                {
                    "ok": False,
                    "error": "project_not_found",
                    "project_id": project_id,
                    "available_projects": [{"id": p.get("id"), "name": p.get("name")} for p in projects],
                }
            ),
        )
    br = _find_branch(project, branch)
    if br is None:
        return (
            project,
            None,
            _dumps(
                {
                    "ok": False,
                    "error": "branch_not_found",
                    "project_id": project.get("id"),
                    "branch": branch,
                    "hint": "Pass a branch id (br_...), a stage (production, staging, dev) or a git branch name.",
                    "available_branches": _branch_summary(project),
                }
            ),
        )
    return project, br, None


def _result(res: dict[str, Any], **extra: Any) -> str:
    if res.get("ok"):
        return _dumps({"ok": True, **extra, "result": res.get("data")})
    return _dumps({**{k: v for k, v in res.items() if k != "ok"}, "ok": False, **extra})


def _not_available(tool: str, remote_tool: str, project: dict[str, Any] | None, what: str) -> str:
    return _dumps(
        {
            "ok": False,
            "available": False,
            "tool": tool,
            "message": (
                f"Your Sudoo Cloud server does not expose `{remote_tool}` over MCP yet. {what} from the "
                f"Sudoo Cloud console at {cloud_base_url()} for now."
            ),
            "project_id": (project or {}).get("id"),
        }
    )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def sudoo_cloud_info() -> str:
    """Sudoo Cloud overview: Odoo.sh comparison, flat EU pricing, MCP endpoint and token setup. No auth needed."""
    return _dumps(
        {
            "ok": True,
            "name": "Sudoo Cloud",
            "url": cloud_base_url(),
            "summary": (
                "Managed Odoo hosting in the EU built to pair with sudoo-mcp: AI agents develop modules "
                "locally with the odoo_* tools, then build, inspect, back up and promote them on Sudoo Cloud "
                "branches over MCP."
            ),
            "open_source_note": (
                "sudoo-mcp is MIT-licensed and fully usable without Sudoo Cloud, on any local, self-hosted "
                "or Odoo.sh setup. Cloud tools are optional."
            ),
            "odoo_versions": ["16.0", "17.0", "18.0", "19.0"],
            "benefits": CLOUD_BENEFITS,
            "vs_odoo_sh": ODOO_SH_COMPARISON,
            "pricing": {"currency": "EUR", "billing": "flat monthly, ex-VAT", "tiers": PRICING_TIERS},
            "byok_ai": "Bring your own Anthropic, OpenAI, Gemini or OpenRouter key with 0% markup, or connect your own AI assistant over MCP. Plans include no AI usage.",
            "setup": _setup_block(),
            "token_configured": bool(cloud_token()),
        }
    )


def sudoo_cloud_projects() -> str:
    """List your Sudoo Cloud Odoo projects with their branches, URLs and statuses."""
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_projects")
    return _result(_call_cloud_tool("list_odoo_projects", {}))


def sudoo_cloud_branches(project_id: str) -> str:
    """List the branches (production, staging, dev) of one Sudoo Cloud project.

    Args:
        project_id: Project id (odp_...), slug or name.
    """
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_branches")
    res = _call_cloud_tool("get_odoo_project_branches", {"project_id": project_id})
    if not _is_unknown_tool(res):
        return _result(res, project_id=project_id)
    projects, err = _list_projects()
    if err is not None or projects is None:
        return _dumps(err)
    project = _find_project(projects, project_id)
    if project is None:
        return _dumps(
            {
                "ok": False,
                "error": "project_not_found",
                "project_id": project_id,
                "available_projects": [{"id": p.get("id"), "name": p.get("name")} for p in projects],
            }
        )
    return _dumps({"ok": True, "project_id": project.get("id"), "result": project.get("branches") or []})


def sudoo_cloud_deploy(project_id: str, branch: str = "staging", commit_sha: str | None = None) -> str:
    """Rebuild and reload custom modules on a Sudoo Cloud branch from its git head. Needs a read_deploy token.

    Args:
        project_id: Project id (odp_...), slug or name.
        branch: Branch id (br_...), stage (production, staging, dev) or git branch name.
        commit_sha: Optional; push this commit to the branch first. The build always uses the branch head.
    """
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_deploy")
    project, br, err = _resolve(project_id, branch)
    if err or project is None or br is None:
        return err or _dumps({"ok": False, "error": "unresolved"})
    extra: dict[str, Any] = {"project_id": project.get("id"), "branch_id": br.get("id")}
    if commit_sha:
        extra["note"] = (
            f"Builds run from the head of `{br.get('git_branch')}`; commit_sha {commit_sha} is only "
            "deployed if it is already pushed to that branch."
        )
    res = _call_cloud_tool("trigger_odoo_build", {"project_id": project.get("id"), "branch_id": br.get("id")})
    return _result(res, **extra)


def sudoo_cloud_promote(project_id: str, source_branch: str = "staging", target_branch: str = "main") -> str:
    """Promote a tested Sudoo Cloud branch (usually staging) to production.

    Args:
        project_id: Project id (odp_...), slug or name.
        source_branch: Branch to promote: id, stage or git branch name.
        target_branch: Production branch: id, stage or git branch name (default main).
    """
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_promote")
    project, src, err = _resolve(project_id, source_branch)
    if err or project is None or src is None:
        return err or _dumps({"ok": False, "error": "unresolved"})
    dst = _find_branch(project, target_branch)
    if dst is None:
        return _dumps(
            {
                "ok": False,
                "error": "branch_not_found",
                "branch": target_branch,
                "available_branches": _branch_summary(project),
            }
        )
    res = _call_cloud_tool(
        "promote_odoo_branch",
        {"project_id": project.get("id"), "branch_id": src.get("id"), "target_branch_id": dst.get("id")},
    )
    if _is_unknown_tool(res):
        return _not_available("sudoo_cloud_promote", "promote_odoo_branch", project, "Promote the branch")
    return _result(res, project_id=project.get("id"), source_branch_id=src.get("id"), target_branch_id=dst.get("id"))


def sudoo_cloud_logs(project_id: str, branch: str = "staging", lines: int = 120) -> str:
    """Fetch recent Odoo server logs from a Sudoo Cloud branch.

    Args:
        project_id: Project id (odp_...), slug or name.
        branch: Branch id (br_...), stage (production, staging, dev) or git branch name.
        lines: Number of log lines (10 to 300).
    """
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_logs")
    project, br, err = _resolve(project_id, branch)
    if err or project is None or br is None:
        return err or _dumps({"ok": False, "error": "unresolved"})
    tail = max(LOG_TAIL_MIN, min(LOG_TAIL_MAX, int(lines)))
    res = _call_cloud_tool(
        "get_odoo_branch_logs", {"project_id": project.get("id"), "branch_id": br.get("id"), "tail": tail}
    )
    return _result(res, project_id=project.get("id"), branch_id=br.get("id"), lines=tail)


def sudoo_cloud_control(project_id: str, branch: str, action: str) -> str:
    """Start, stop, restart, wake or sleep a Sudoo Cloud branch's Odoo server. Needs a read_deploy token.

    Args:
        project_id: Project id (odp_...), slug or name.
        branch: Branch id (br_...), stage (production, staging, dev) or git branch name.
        action: start, stop, restart, wake or sleep.
    """
    act = (action or "").strip().lower()
    if act not in CONTROL_ACTIONS:
        return _dumps({"ok": False, "error": "invalid_action", "action": action, "allowed": list(CONTROL_ACTIONS)})
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_control")
    project, br, err = _resolve(project_id, branch)
    if err or project is None or br is None:
        return err or _dumps({"ok": False, "error": "unresolved"})
    res = _call_cloud_tool(
        "control_odoo_branch", {"project_id": project.get("id"), "branch_id": br.get("id"), "action": act}
    )
    return _result(res, project_id=project.get("id"), branch_id=br.get("id"), action=act)


def sudoo_cloud_backups(project_id: str, branch: str = "main", action: str = "list") -> str:
    """List or create backups of a Sudoo Cloud branch.

    Args:
        project_id: Project id (odp_...), slug or name.
        branch: Branch id (br_...), stage or git branch name (default main).
        action: list or create.
    """
    act = (action or "").strip().lower()
    if act not in BACKUP_ACTIONS:
        return _dumps({"ok": False, "error": "invalid_action", "action": action, "allowed": list(BACKUP_ACTIONS)})
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_backups")
    project, br, err = _resolve(project_id, branch)
    if err or project is None or br is None:
        return err or _dumps({"ok": False, "error": "unresolved"})
    res = _call_cloud_tool(
        "manage_odoo_backups", {"project_id": project.get("id"), "branch_id": br.get("id"), "action": act}
    )
    if _is_unknown_tool(res):
        what = "List or create backups" if act == "list" else "Create the backup"
        return _not_available("sudoo_cloud_backups", "manage_odoo_backups", project, what)
    return _result(res, project_id=project.get("id"), branch_id=br.get("id"), action=act)


_CLOUD_TOOLS = (
    sudoo_cloud_info,
    sudoo_cloud_projects,
    sudoo_cloud_branches,
    sudoo_cloud_deploy,
    sudoo_cloud_promote,
    sudoo_cloud_logs,
    sudoo_cloud_control,
    sudoo_cloud_backups,
)


def register_cloud_tools(server: FastMCP) -> None:
    """Register the optional Sudoo Cloud tools on ``server``."""
    for fn in _CLOUD_TOOLS:
        server.tool()(fn)
