"""Delegate tool: spawn a sub-agent to handle a focused sub-task.

The delegate tool is the key piece of the RLM recursive architecture. It creates
a child AgentLoop with its own conversation history and ContextManager but
sharing the same SharedREPL, BudgetTracker, and EventBroadcaster as the parent.

Sub-agents are depth-limited: the ``delegate`` tool is removed from the child
ToolRegistry once ``max_recursion_depth`` is reached, preventing infinite
recursion.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from sudoo.workspace.agent.context_manager import BudgetTracker
    from sudoo.workspace.agent.events import EventBroadcaster

logger = logging.getLogger(__name__)

DELEGATE_SCHEMA = {
    "name": "delegate",
    "description": (
        "Spawn a sub-agent to handle a focused sub-task. The sub-agent shares "
        "the same persistent REPL — any variables it stores are immediately "
        "available to you and other sub-agents. Use this to break complex tasks "
        "into smaller, focused pieces. Sub-agents use a cheaper, faster model by default. "
        "They can recursively delegate further if needed (up to max depth). "
        "You can call delegate multiple times in one turn to run sub-agents in parallel — "
        "use different context_key values to avoid collisions."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "Clear, focused description of the sub-task.",
            },
            "context_key": {
                "type": "string",
                "description": (
                    "REPL variable name where the sub-agent should store its findings. "
                    "After completion, read this variable via the repl tool."
                ),
            },
            "model": {
                "type": "string",
                "description": "Model for sub-agent. Default: claude-haiku-4-5-20251001",
                "default": "claude-haiku-4-5-20251001",
            },
        },
        "required": ["task", "context_key"],
    },
}


async def delegate_to_subagent(
    task: str,
    context_key: str,
    model: str = "claude-haiku-4-5-20251001",
    *,
    # Injected by ToolRegistry, not from agent input:
    tool_registry_factory: Callable,
    budget_tracker: BudgetTracker,
    broadcaster: EventBroadcaster,
    current_depth: int,
    max_depth: int,
    parent_agent_id: str,
) -> str:
    """Spawn and run a focused sub-agent.

    The sub-agent:
    - Receives a fresh conversation history and ContextManager
    - Shares the same SharedREPL, BudgetTracker, and EventBroadcaster as the parent
    - Gets its own ToolRegistry (without ``delegate`` if at max depth)
    - Runs via ``run_single()`` — one task prompt, runs to completion
    - Stores findings in the REPL under ``context_key``

    Returns a summary string describing what the sub-agent did and where findings
    are stored. Returns an error message if the sub-agent fails.
    """
    from sudoo.workspace.agent.context_manager import ContextManager
    from sudoo.workspace.agent.events import SubAgentCompleteEvent, SubAgentStartEvent
    from sudoo.workspace.agent.loop import AgentLoop
    from sudoo.workspace.agent.prompt import build_subagent_prompt

    agent_id = f"sub-{current_depth + 1}-{uuid4().hex[:8]}"

    await broadcaster.broadcast(
        SubAgentStartEvent(
            agent_id=agent_id,
            parent_id=parent_agent_id,
            task=task,
            context_key=context_key,
            depth=current_depth + 1,
        )
    )

    logger.info(
        "Spawning sub-agent %s (depth %d/%d) for task: %s",
        agent_id,
        current_depth + 1,
        max_depth,
        task[:100],
    )

    try:
        # Build sub-agent system prompt
        system_prompt = build_subagent_prompt(
            task=task,
            context_key=context_key,
            depth=current_depth + 1,
            max_depth=max_depth,
        )

        # Create child ToolRegistry with incremented depth
        child_registry = tool_registry_factory(current_depth + 1)

        # Fresh ContextManager for the child (isolated context window)
        child_context = ContextManager()

        # Build the task prompt the sub-agent will receive
        task_prompt = (
            f"Your task: {task}\n\n"
            f"When you have completed your task, store your key findings in the REPL as:\n"
            f"    {context_key} = <your findings dict or summary string>\n\n"
            f"Then call finish_subtask with a brief summary of what you accomplished."
        )

        # Create child AgentLoop with its own model (no global mutation)
        child_loop = AgentLoop(
            broadcaster=broadcaster,
            tool_registry=child_registry,
            budget_tracker=budget_tracker,
            context_manager=child_context,
            system_prompt=system_prompt,
            agent_id=agent_id,
            recursion_depth=current_depth + 1,
            max_agentic_turns=30,
            model=model,
        )

        final_text = await child_loop.run_single(task_prompt)

        summary = (
            f"Sub-agent {agent_id} completed. "
            f"Findings stored in REPL variable '{context_key}'. "
            f"Use the repl tool to read them."
        )
        if final_text:
            # Include the last text output as part of the summary (truncated)
            truncated = final_text[:500] + "..." if len(final_text) > 500 else final_text
            summary += f"\n\nSub-agent final output:\n{truncated}"

        await broadcaster.broadcast(
            SubAgentCompleteEvent(
                agent_id=agent_id,
                parent_id=parent_agent_id,
                context_key=context_key,
                success=True,
                summary=summary,
            )
        )

        logger.info("Sub-agent %s completed successfully", agent_id)
        return summary

    except Exception as exc:
        error_msg = f"Sub-agent {agent_id} failed: {exc}"
        logger.exception("Sub-agent %s failed", agent_id)

        await broadcaster.broadcast(
            SubAgentCompleteEvent(
                agent_id=agent_id,
                parent_id=parent_agent_id,
                context_key=context_key,
                success=False,
                summary=error_msg,
            )
        )

        return error_msg
