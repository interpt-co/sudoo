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
(``main``) and resolve it through ``list_odoo_projects`` first. A plan can have
several staging and dev branches, and two projects can have one name. When a word
fits more than one, nothing is done and the answer lists the choices.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import requests
from mcp.server.fastmcp import FastMCP

from sudoo.utils.local_data import PACKAGE

logger = logging.getLogger(__name__)

DEFAULT_CLOUD_URL = "https://sudoo.io"
MCP_PATH = "/api/v1/t/mcp"
# A build or a backup is answered after up to 25 seconds, with word that it goes on when it takes longer.
REQUEST_TIMEOUT_S = 90.0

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
BACKUP_ACTIONS = ("list", "create", "restore")
BUILD_MODES = ("update_current", "new_build")
LOG_TAIL_MIN = 10
LOG_TAIL_MAX = 300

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
    "Browser and CLI shell, and automatic daily backups.",
    "Your own AI assistant does the work over MCP: no AI key to set up, and nothing to pay us for AI.",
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
        "token_url": f"{base}/agents",
        "local_env": {
            "SUDOO_CLOUD_TOKEN": "Agent token created at the token_url above (required for project tools).",
            "SUDOO_CLOUD_URL": f"Optional, defaults to {DEFAULT_CLOUD_URL}.",
        },
        "claude_code_example": [
            "claude mcp remove sudoo",
            f"claude mcp add sudoo --scope user -e SUDOO_CLOUD_TOKEN=<token> -- uvx --from {PACKAGE} sudoo-mcp",
        ],
        "after_setup": (
            "The first command takes away the entry without a token, because Claude Code refuses a second one with the "
            "same name. In another app, add the token to the env of the sudoo entry. Then close the app and open it again."
        ),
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
                f"{tool} needs a Sudoo Cloud token. Create one at {base}/agents and set "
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


# The server calls its tools by other names than this program, and has some that are missing here. Its advice on the
# next step has to be one that can be followed here.
_LOCAL_NAMES = {
    "list_odoo_projects": "sudoo_cloud_projects",
    "list_odoo_branches": "sudoo_cloud_branches",
    "trigger_odoo_build": "sudoo_cloud_deploy",
    "promote_odoo_branch": "sudoo_cloud_promote",
    "get_odoo_branch_logs": "sudoo_cloud_logs",
    "control_odoo_branch": "sudoo_cloud_control",
    "manage_odoo_backups": "sudoo_cloud_backups",
    "get_odoo_project": "sudoo_cloud_branches",
    "use write_odoo_files and trigger_odoo_build instead, or the person changes": "the person changes",
    "write_odoo_files": "a git push to this branch",
    "read_odoo_files": "the Git repository",
    "delete_odoo_project": "deleting the project in the console",
    # An answer about the plan has the address of the page for it in billing_url.
    "Call get_odoo_checkout_url": "Send the person to billing_url",
    "get_odoo_checkout_url": "the page at billing_url",
    "get_odoo_portal_url": "the same page",
}
# For files that changed in Sudoo and in the connected repository. The advice of the server needs its tools for files.
_CHANGED_ON_BOTH_SIDES = (
    "Both versions are kept, and nothing was sent to the repository. Ask the person to open the project's Git page in "
    "the console and to push the branches from there. The version in Sudoo is then the newest one in the repository, and "
    "the other one is in its history. Pull, and bring back the changes that are missing now, "
)
_THEN_PUSH = "in a commit on this branch. Push it, and look with sudoo_cloud_branches how it went."
# A push to the live branch would change the Odoo that people work in, without anybody having tried it.
_THEN_TRY_IT_FIRST = (
    "but on the staging branch. Push that one, let the person try it there, and put it live with sudoo_cloud_promote "
    "when they agree."
)
_REMOTE_NAME = re.compile(rf"\b({'|'.join(_LOCAL_NAMES)})\b")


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
            "detail": (
                f"Sudoo Cloud did not answer within {REQUEST_TIMEOUT_S:.0f}s. What was asked for may still be going "
                "on: look with sudoo_cloud_branches before asking for it again."
            ),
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
            "hint": f"Check SUDOO_CLOUD_TOKEN, or create a new token at {cloud_base_url()}/agents.",
        }
    if status >= 400 or not isinstance(body, dict):
        return {"ok": False, "error": "http_error", "code": status, "detail": str(res.get("text", ""))[:500]}

    if isinstance(body.get("error"), dict):
        err = body["error"]
        return {"ok": False, "error": "rpc_error", "code": err.get("code"), "detail": err.get("message")}

    raw_result = body.get("result")
    result: dict[str, Any] = raw_result if isinstance(raw_result, dict) else {}
    texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
    text = _REMOTE_NAME.sub(lambda name: _LOCAL_NAMES[name[0]], "\n".join(texts))
    data = _maybe_json(text) if texts else result.get("structuredContent")
    if result.get("isError"):
        return {"ok": False, "error": "tool_error", "detail": data}
    return {"ok": True, "data": data}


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


def _find_projects(projects: list[dict[str, Any]], project_id: str) -> list[dict[str, Any]]:
    """Every project that the word can mean. An id means one, a name can mean several."""
    key = (project_id or "").strip()
    by_id = [p for p in projects if key and p.get("id") == key]
    names = [(p, {str(p.get("slug") or "").casefold(), str(p.get("name") or "").strip().casefold()}) for p in projects]
    return by_id or [p for p, known_as in names if key and key.casefold() in known_as]


def _about(project: dict[str, Any]) -> dict[str, Any]:
    """Which project an answer is about, so that the person can see that it is the right one."""
    return {"project_id": project.get("id"), "project": project.get("name")}


def _project_choices(projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    live = [next(iter(_find_branches(p, "production")), {}) for p in projects]
    return [
        {"id": p.get("id"), "name": p.get("name"), "slug": p.get("slug"), "url": branch.get("url")}
        for p, branch in zip(projects, live)
    ]


def _find_branches(project: dict[str, Any], branch: str) -> list[dict[str, Any]]:
    """Every branch that the word can mean. An id means one, a name or a stage can mean several."""
    key = (branch or "").strip()
    branches = [b for b in project.get("branches") or [] if isinstance(b, dict)]
    by_id = [b for b in branches if key and b.get("id") == key]
    stage = _STAGE_ALIASES.get(key.lower())
    return by_id or [b for b in branches if key and (b.get("git_branch") == key or (stage and b.get("stage") == stage))]


def _branch_name(b: dict[str, Any]) -> dict[str, Any]:
    return {"id": b.get("id"), "stage": b.get("stage"), "git_branch": b.get("git_branch")}


def _choices(branches: list[Any]) -> list[dict[str, Any]]:
    return [
        {**_branch_name(b), "status": b.get("status"), "url": b.get("url")} for b in branches if isinstance(b, dict)
    ]


def _resolve_project(project_id: str) -> tuple[dict[str, Any], str | None]:
    """Return ``(project, error_json)``; error_json is set when it is not clear which project is meant."""
    projects, err = _list_projects()
    if err is not None or projects is None:
        return {}, _dumps(err)
    found = _find_projects(projects, project_id)
    if len(found) == 1:
        return found[0], None
    answer: dict[str, Any] = {"ok": False, "project_id": project_id}
    if found:
        answer |= {
            "error": "ambiguous_project",
            "message": (
                f"Nothing was done. {len(found)} projects are called '{project_id}'. Ask the person which one they "
                "mean, by the url of its live Odoo, and call again with its id."
            ),
            "choices": _project_choices(found),
        }
    else:
        answer |= {"error": "project_not_found", "available_projects": _project_choices(projects)}
    return {}, _dumps(answer)


def _resolve(project_id: str, branch: str) -> tuple[dict[str, Any], dict[str, Any], str | None]:
    """Return ``(project, branch, error_json)``; error_json is set when it is not clear which branch is meant."""
    project, err = _resolve_project(project_id)
    if err is not None:
        return {}, {}, err
    found = _find_branches(project, branch)
    if len(found) == 1:
        return project, found[0], None
    answer: dict[str, Any] = {"ok": False, **_about(project), "branch": branch}
    if found:
        answer |= {
            "error": "ambiguous_branch",
            "message": (
                f"Nothing was done. '{branch}' can mean {len(found)} branches of this project. Ask the person which "
                "one they mean, by its git_branch or url, and call again with its id."
            ),
            "choices": _choices(found),
        }
    else:
        answer |= {
            "error": "branch_not_found",
            "hint": "Pass a branch id (br_...), a stage (production, staging, dev) or a git branch name.",
            "available_branches": _choices(project.get("branches") or []),
        }
    return project, {}, _dumps(answer)


def _result(res: dict[str, Any], **extra: Any) -> str:
    if res.get("ok"):
        data = res.get("data")
        # The server also answers when what it was asked for went wrong, for example a build that failed.
        went_well = not (isinstance(data, dict) and data.get("ok") is False)
        return _dumps({"ok": went_well, **extra, "result": data})
    return _dumps({**{k: v for k, v in res.items() if k != "ok"}, "ok": False, **extra})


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
            "ai": (
                "Connect the assistant that you already use, such as Claude, ChatGPT or Cursor. Sudoo Cloud has no AI of "
                "its own and needs no AI key."
            ),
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
    project, err = _resolve_project(project_id)
    if err is not None:
        return err
    res = _call_cloud_tool("list_odoo_branches", {"project_id": project.get("id")})
    for branch in (res["data"].get("branches") or []) if isinstance(res.get("data"), dict) else []:
        if isinstance(branch, dict) and isinstance(branch.get("changed_on_both_sides"), dict):
            then = _THEN_TRY_IT_FIRST if branch.get("stage") == "production" else _THEN_PUSH
            branch["changed_on_both_sides"]["next"] = _CHANGED_ON_BOTH_SIDES + then
    return _result(res, **_about(project))


def sudoo_cloud_deploy(
    project_id: str, branch: str = "staging", mode: str = "update_current", commit_sha: str | None = None
) -> str:
    """Build a Sudoo Cloud branch from its git head: install or update its custom modules. Needs a read_deploy token.

    mode decides what happens to the data of a staging or dev branch:
    - update_current keeps everything that people entered there. Use this one.
    - new_build erases it and starts again from a fresh copy of the live data. Ask the person before you use it.
    Production always keeps its data.

    Args:
        project_id: Project id (odp_...), slug or name.
        branch: Branch id (br_...), stage (production, staging, dev) or git branch name.
        mode: update_current (default) or new_build.
        commit_sha: Optional; push this commit to the branch first. The build always uses the branch head.
    """
    how = (mode or "").strip().lower()
    if how not in BUILD_MODES:
        return _dumps({"ok": False, "error": "invalid_mode", "mode": mode, "allowed": list(BUILD_MODES)})
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_deploy")
    project, br, err = _resolve(project_id, branch)
    if err is not None:
        return err
    extra: dict[str, Any] = {**_about(project), "branch": _branch_name(br), "mode": how}
    if commit_sha:
        extra["note"] = (
            f"Builds run from the head of `{br.get('git_branch')}`; commit_sha {commit_sha} is only "
            "deployed if it is already pushed to that branch."
        )
    res = _call_cloud_tool(
        "trigger_odoo_build", {"project_id": project.get("id"), "branch_id": br.get("id"), "mode": how}
    )
    return _result(res, **extra)


def sudoo_cloud_promote(project_id: str, source_branch: str = "staging") -> str:
    """Put a tested staging branch live: its modules go to production, the Odoo that people work in.

    The live Odoo stands still for some minutes. Name the branch that the person tested, and ask them first.

    Args:
        project_id: Project id (odp_...), slug or name.
        source_branch: The staging branch to put live: id (br_...), stage or git branch name.
    """
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_promote")
    project, src, err = _resolve(project_id, source_branch)
    if err is not None:
        return err
    res = _call_cloud_tool("promote_odoo_branch", {"project_id": project.get("id"), "branch_id": src.get("id")})
    if not res.get("ok"):
        return _result(res, **_about(project), branch=_branch_name(src))
    live = next(iter(_find_branches(project, "production")), {})
    return _result(res, **_about(project), promoted=_branch_name(src), to=_branch_name(live))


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
    if err is not None:
        return err
    tail = max(LOG_TAIL_MIN, min(LOG_TAIL_MAX, int(lines)))
    res = _call_cloud_tool(
        "get_odoo_branch_logs", {"project_id": project.get("id"), "branch_id": br.get("id"), "tail": tail}
    )
    return _result(res, **_about(project), branch=_branch_name(br), lines=tail)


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
    if err is not None:
        return err
    res = _call_cloud_tool(
        "control_odoo_branch", {"project_id": project.get("id"), "branch_id": br.get("id"), "action": act}
    )
    return _result(res, **_about(project), branch=_branch_name(br), action=act)


def sudoo_cloud_backups(
    project_id: str, branch: str = "production", action: str = "list", snapshot_id: str | None = None
) -> str:
    """List the backups of a Sudoo Cloud branch, take one, or put the branch back to one.

    restore throws away everything that was entered since that backup, so ask the person first.

    Args:
        project_id: Project id (odp_...), slug or name.
        branch: Branch id (br_...), stage or git branch name (default production).
        action: list, create or restore.
        snapshot_id: Needed for restore: the id of the backup, from list.
    """
    act = (action or "").strip().lower()
    if act not in BACKUP_ACTIONS:
        return _dumps({"ok": False, "error": "invalid_action", "action": action, "allowed": list(BACKUP_ACTIONS)})
    if act == "restore" and not snapshot_id:
        message = "Nothing was restored. Call this with action list, and then again with the snapshot_id of the backup."
        return _dumps({"ok": False, "error": "missing_snapshot_id", "message": message})
    if not cloud_token():
        return _missing_token_response("sudoo_cloud_backups")
    project, br, err = _resolve(project_id, branch)
    if err is not None:
        return err
    arguments = {"project_id": project.get("id"), "branch_id": br.get("id"), "action": act}
    if act == "restore":
        arguments["snapshot_id"] = snapshot_id
    res = _call_cloud_tool("manage_odoo_backups", arguments)
    return _result(res, **_about(project), branch=_branch_name(br), action=act)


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
