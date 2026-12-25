"""System prompt and initial prompt construction."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def _detect_git_state() -> dict:
    """Detect whether HEAD is a WIP commit from a previous interrupted session."""
    src_dir = Path("/workspace/src")
    state: dict = {"branch": None, "is_wip": False, "wip_message": None}
    if not src_dir.exists() or not (src_dir / ".git").exists():
        return state
    try:
        r = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=src_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        state["branch"] = r.stdout.strip() or None

        r = subprocess.run(
            ["git", "log", "-1", "--pretty=%s"],
            cwd=src_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        msg = r.stdout.strip()
        if msg.startswith("⚠️ WIP"):
            state["is_wip"] = True
            state["wip_message"] = msg
    except Exception:
        pass
    return state


def build_skill_catalog(skills_dir: str = "/opt/skills") -> str:
    """Build a skill catalog section for the system prompt.

    Loads skills from YAML files in ``skills_dir`` and returns a
    markdown-formatted catalog suitable for appending to a system prompt.
    Returns an empty string if no skills are found or the directory does not
    exist.
    """
    from sudoo.workspace.agent.skills import SkillRegistry

    registry = SkillRegistry()
    registry.load_directory(skills_dir)
    return registry.catalog_text()


def build_subagent_prompt(
    task: str,
    context_key: str,
    depth: int,
    max_depth: int,
) -> str:
    """Build a system prompt for a sub-agent spawned via the delegate tool.

    The prompt is intentionally concise — sub-agents are focused workers with
    a single bounded task, not general-purpose assistants.

    Args:
        task: The focused sub-task description.
        context_key: REPL variable name where findings should be stored.
        depth: Current recursion depth of this sub-agent.
        max_depth: Maximum allowed recursion depth.

    Returns:
        A system prompt string for the sub-agent.
    """
    can_delegate = depth < max_depth

    lines = [
        "You are a focused sub-agent in the Sudoo workspace.",
        "Your task is specific and bounded — complete it thoroughly, then signal completion.",
        "",
        "## Your Task",
        f"{task}",
        "",
        "## Shared REPL (Odoo Shell)",
        "You have access to a shared persistent Odoo shell REPL (via the `repl` tool).",
        "It has full ORM access: `env`, `cr`, `snapshots`, `kb`, and helper functions.",
        "All agents — including the parent agent and any sibling sub-agents — share the same",
        "REPL namespace. Variables you store persist and are immediately visible to everyone.",
        "",
        "When your task is complete, store your key findings as:",
        f"    {context_key} = <your findings dict or summary string>",
        "",
        "## Available Tools",
        "- `repl` — execute Python code in the shared Odoo REPL",
        "- `bash` — run shell commands",
        "- `read`, `write`, `edit` — file operations",
        "- `glob`, `grep`, `ls` — file discovery and search",
        "- `web_fetch` — fetch web pages",
        "- MCP tools — sudoo analysis tools (odoo_check_module, diff_model, etc.)",
        "- `signal_completion` — signal that your task is complete (required)",
        "- `signal_failure` — signal that your task failed unrecoverably",
    ]

    if can_delegate:
        lines += [
            "- `delegate` — spawn a further sub-agent (use sparingly for complex sub-tasks)",
            "",
            "## Recursion",
            f"You are at depth {depth}/{max_depth}. You can delegate sub-tasks further.",
        ]
    else:
        lines += [
            "",
            "## Recursion",
            f"You are at maximum depth ({depth}/{max_depth}). You cannot delegate further.",
            "Complete all work directly without spawning sub-agents.",
        ]

    lines += [
        "",
        "## Completion",
        "When your task is fully complete:",
        f"1. Store your findings in the REPL: `{context_key} = {{...}}`",
        "2. Call `signal_completion` with a brief summary of what you accomplished.",
        "",
        "Be concise and precise. Focus entirely on the assigned task.",
    ]

    return "\n".join(lines)


def build_system_prompt() -> str:
    """Read CLAUDE.md from /workspace (rendered by templates.py at provision time).

    Appends a skill catalog section if skills are available at /opt/skills.
    """
    claude_md = Path("/workspace/CLAUDE.md")
    if claude_md.exists():
        prompt = claude_md.read_text()
    else:
        # Fallback minimal prompt
        prompt = (
            "You are Sudoo, an expert Odoo development assistant running inside a workspace container. "
            "You have access to tools for file operations, shell commands, and Odoo analysis. "
            "The workspace source code is in /workspace/src. "
            "Be concise and precise. Always verify your changes work before marking tasks complete."
        )

    # Append skill catalog if skills are available
    skill_catalog = build_skill_catalog()
    if skill_catalog:
        prompt += "\n\n" + skill_catalog

    return prompt


def build_initial_prompt() -> str | None:
    """Construct the initial task prompt from environment variables."""
    task_type = os.environ.get("TASK_TYPE", "")
    task_description = os.environ.get("TASK_DESCRIPTION", "")
    from_version = os.environ.get("FROM_VERSION", "")
    to_version = os.environ.get("TO_VERSION", "")
    work_dir = "/workspace/src"

    if not task_description and not task_type:
        return None

    match task_type:
        case "scaffold":
            prompt = task_description
        case "migrate":
            prompt = f"Migrate the module at {work_dir} from Odoo {from_version} to {to_version}. {task_description}"
        case "analyze":
            prompt = f"Analyze the module at {work_dir}. {task_description}"
        case "fix":
            prompt = f"Fix the issue in the module at {work_dir}. {task_description}"
        case "feature":
            prompt = f"Implement a feature in the module at {work_dir}. {task_description}"
        case "test":
            prompt = f"Write tests for the module at {work_dir}. {task_description}"
        case _:
            prompt = task_description

    prompt = prompt.strip()
    if not prompt:
        return None

    # Prepend WIP context if resuming from an interrupted session
    git_state = _detect_git_state()
    if git_state["is_wip"] and git_state["wip_message"]:
        branch = git_state["branch"] or "(unknown)"
        wip_preamble = (
            f"⚠️ RESUMING FROM INTERRUPTED SESSION\n"
            f"The previous session was interrupted before completing. "
            f"The HEAD commit is a WIP commit:\n"
            f'  "{git_state["wip_message"]}"\n'
            f"Branch: {branch}\n\n"
            f"You should:\n"
            f"1. Review the uncommitted state (git log, git diff HEAD~1) to understand what was done\n"
            f"2. Continue the work from where it left off\n"
            f"3. When the task is fully complete, amend the WIP commit with a proper message:\n"
            f'   git commit --amend --no-gpg-sign -m "your proper message"\n'
            f"4. Then proceed with pushing / creating a PR as you normally would.\n\n"
            f"---\n\n"
        )
        prompt = wip_preamble + prompt

    return prompt
