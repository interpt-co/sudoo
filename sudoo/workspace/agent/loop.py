"""Core agentic loop — state machine that drives the Anthropic API interaction."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)

# Import markup constant here; it reads USER_COST_MARKUP env var at module load time.
from sudoo.workspace.agent.context_manager import USER_COST_MARKUP  # noqa: E402

MODEL = os.environ.get("SUDOO_MODEL", "claude-sonnet-4-6")
MAX_TOKENS = int(os.environ.get("SUDOO_MAX_TOKENS", "16000"))
THINKING_BUDGET = int(os.environ.get("SUDOO_THINKING_BUDGET", "8000"))
MAX_AGENTIC_TURNS = int(os.environ.get("SUDOO_MAX_AGENTIC_TURNS", "100"))

# Retry config for transient API errors
MAX_API_RETRIES = 3
RETRY_BASE_DELAY = 1.0  # seconds, doubles each retry

# Transient error status codes worth retrying
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 529}


class AgentState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    TOOL_RUNNING = "tool_running"
    WAITING_USER = "waiting_user"
    COMPLETE = "complete"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    BUDGET_EXCEEDED = "budget_exceeded"


class AgentLoop:
    """Drives the Anthropic API streaming loop with parallel tool dispatch."""

    def __init__(
        self,
        broadcaster: Any,
        tool_registry: Any,
        budget_tracker: Any,
        context_manager: Any,
        system_prompt: str,
        # Sub-agent support:
        agent_id: str = "main",
        recursion_depth: int = 0,
        max_agentic_turns: int | None = None,
        model: str | None = None,
        provider: str | None = None,
    ) -> None:
        self.broadcaster = broadcaster
        self.tool_registry = tool_registry
        self.budget_tracker = budget_tracker
        self.context_manager = context_manager
        self.system_prompt = system_prompt
        self.agent_id = agent_id
        self.recursion_depth = recursion_depth
        # Use override if provided, otherwise fall back to the module-level constant
        self._max_agentic_turns = max_agentic_turns if max_agentic_turns is not None else MAX_AGENTIC_TURNS
        # Per-instance model — avoids global mutation when sub-agents run in parallel
        self._model = model if model is not None else MODEL
        from sudoo.workspace.agent.providers import detect_provider

        self._provider = detect_provider(self._model, explicit_provider=provider)

        self.conversation_history: list[dict] = []
        self._state = AgentState.IDLE
        self._interrupt_event = asyncio.Event()
        self._prompt_queue: asyncio.Queue[str] = asyncio.Queue()
        # Tracks the last text block produced by the model (used by run_single())
        self._last_text_output: str = ""

    @property
    def state(self) -> AgentState:
        return self._state

    async def _set_state(self, state: AgentState) -> None:
        self._state = state
        from sudoo.workspace.agent.events import StatusEvent

        await self.broadcaster.broadcast(StatusEvent(value=state.value))

    def interrupt(self) -> None:
        self._interrupt_event.set()

    async def submit_prompt(self, text: str) -> None:
        await self._prompt_queue.put(text)

    async def run_single(self, prompt: str) -> str:
        """Run a single task to completion (for sub-agents).

        Unlike ``run()``, this does not loop waiting for user prompts. It
        executes one full agentic turn (which may involve many API calls and
        tool calls) and returns the final text output produced by the model.

        Designed for use by the ``delegate`` tool when spawning sub-agents.
        """
        self._interrupt_event.clear()
        self._last_text_output = ""
        await self._run_turn(prompt)
        return self._last_text_output

    async def run(self, initial_prompt: str | None = None) -> None:
        """Main loop: process prompts until shutdown."""
        await self._set_state(AgentState.IDLE)

        if initial_prompt:
            await self._prompt_queue.put(initial_prompt)

        while True:
            try:
                prompt = await self._prompt_queue.get()
            except asyncio.CancelledError:
                break

            self._interrupt_event.clear()
            try:
                await self._run_turn(prompt)
            except asyncio.CancelledError:
                await self._set_state(AgentState.INTERRUPTED)
                break
            except Exception as exc:
                logger.exception("Agent turn failed")
                from sudoo.workspace.agent.events import ErrorEvent

                await self.broadcaster.broadcast(ErrorEvent(message=str(exc)))
                await self._set_state(AgentState.FAILED)

            # Exit the outer loop if the agent reached a terminal state
            # (signal_completion or signal_failure was called)
            if self._state in (AgentState.COMPLETE, AgentState.FAILED):
                break

    def _build_system_with_cache(self) -> list[dict]:
        """Build system prompt with cache_control for prompt caching."""
        return [
            {
                "type": "text",
                "text": self.system_prompt,
                "cache_control": {"type": "ephemeral"},
            }
        ]

    def _build_tools_with_cache(self, tool_params: list[dict]) -> list[dict]:
        """Add cache_control to the last tool definition for prompt caching."""
        if not tool_params:
            return tool_params
        # Deep copy to avoid mutating the registry's schemas
        params = [dict(t) for t in tool_params]
        params[-1] = {**params[-1], "cache_control": {"type": "ephemeral"}}
        return params

    async def _run_turn(self, user_text: str) -> None:
        """Execute one full user turn (may involve multiple API calls with tool results)."""
        import anthropic

        from sudoo.workspace.agent.events import (
            ErrorEvent,
            TextBlockEvent,
            TextDeltaEvent,
            ThinkingEvent,
            ToolCallEvent,
            ToolResultEvent,
            UsageEvent,
        )

        # Budget check
        if self.budget_tracker.budget_exceeded():
            await self._set_state(AgentState.BUDGET_EXCEEDED)
            await self.broadcaster.broadcast(ErrorEvent(message="Session budget exceeded"))
            return

        await self._set_state(AgentState.RUNNING)

        # Add user message to history
        self.conversation_history.append({"role": "user", "content": user_text})

        # Context compression check
        if self.context_manager.should_compress(self.conversation_history, self._model):
            self.conversation_history = self.context_manager.compress(self.conversation_history, self._model)

        client = anthropic.AsyncAnthropic() if self._provider == "anthropic" else None
        tool_params = self.tool_registry.get_all_tool_params()

        # Build cached system prompt and tools
        system_with_cache = self._build_system_with_cache()
        tools_with_cache = self._build_tools_with_cache(tool_params)

        # Agentic loop: keep running until end_turn or max turns reached
        agentic_turn = 0
        while True:
            agentic_turn += 1

            if self._interrupt_event.is_set():
                await self._set_state(AgentState.INTERRUPTED)
                return

            if self.budget_tracker.budget_exceeded():
                await self._set_state(AgentState.BUDGET_EXCEEDED)
                return

            if agentic_turn > self._max_agentic_turns:
                await self.broadcaster.broadcast(
                    ErrorEvent(message=f"Reached max agentic turns ({self._max_agentic_turns})")
                )
                await self._set_state(AgentState.IDLE)
                return

            # Pre-call compression: check if we need to compress before hitting the API
            if self.context_manager.should_compress(self.conversation_history, self._model):
                emergency = self.context_manager.needs_emergency_compress(self._model)
                self.conversation_history = self.context_manager.compress(
                    self.conversation_history, self._model, emergency=emergency
                )

            # Stream one assistant turn (with retries for transient errors)
            tool_use_blocks: list[dict] = []
            thinking_blocks: list[dict] = []
            current_text = ""
            current_thinking = ""
            current_signature = ""
            input_tokens = 0
            output_tokens = 0
            cache_creation = 0
            cache_read = 0
            stop_reason = "end_turn"

            stream_kwargs: dict[str, Any] = {
                "model": self._model,
                "max_tokens": MAX_TOKENS,
                "system": system_with_cache,
                "messages": self.conversation_history,
                "tools": tools_with_cache,
            }
            if THINKING_BUDGET > 0:
                stream_kwargs["thinking"] = {"type": "enabled", "budget_tokens": THINKING_BUDGET}

            last_error = None
            for attempt in range(1, MAX_API_RETRIES + 1):
                try:
                    # Reset per-attempt state
                    tool_use_blocks = []
                    thinking_blocks = []
                    current_text = ""
                    current_thinking = ""
                    current_signature = ""
                    input_tokens = 0
                    output_tokens = 0
                    cache_creation = 0
                    cache_read = 0
                    stop_reason = "end_turn"

                    if self._provider != "anthropic":
                        from sudoo.workspace.agent.providers import call_openai_compatible

                        turn_res = await call_openai_compatible(
                            provider=self._provider,
                            model=self._model,
                            system_prompt=self.system_prompt,
                            conversation_history=self.conversation_history,
                            tool_params=tool_params,
                            max_tokens=MAX_TOKENS,
                        )
                        current_text = turn_res.text
                        if current_text:
                            await self.broadcaster.broadcast(TextDeltaEvent(content=current_text))
                        tool_use_blocks = list(turn_res.tool_use_blocks)
                        input_tokens = turn_res.input_tokens
                        output_tokens = turn_res.output_tokens
                        cache_creation = turn_res.cache_creation_tokens
                        cache_read = turn_res.cache_read_tokens
                        stop_reason = turn_res.stop_reason
                        last_error = None
                        break

                    assert client is not None
                    async with client.messages.stream(**stream_kwargs) as stream:
                        async for event in stream:
                            if self._interrupt_event.is_set():
                                break

                            # SDK >=0.83 uses Raw*/Parsed* prefixed names;
                            # strip prefix so we match both old and new SDKs.
                            etype = type(event).__name__
                            for prefix in ("Raw", "Parsed"):
                                if etype.startswith(prefix):
                                    etype = etype[len(prefix) :]
                                    break

                            if etype == "MessageStartEvent":
                                usage = event.message.usage
                                if usage:
                                    input_tokens = getattr(usage, "input_tokens", 0) or 0
                                    cache_creation = getattr(usage, "cache_creation_input_tokens", 0) or 0
                                    cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0

                            elif etype == "ContentBlockStartEvent":
                                block = event.content_block
                                btype = getattr(block, "type", "")
                                if btype == "tool_use":
                                    # Guard: ServerToolUseBlock may lack id/name
                                    block_id = getattr(block, "id", None)
                                    block_name = getattr(block, "name", None)
                                    if block_id and block_name:
                                        tool_use_blocks.append(
                                            {
                                                "id": block_id,
                                                "name": block_name,
                                                "input": {},
                                                "_input_json": "",
                                            }
                                        )
                                elif btype == "thinking":
                                    current_thinking = ""
                                    current_signature = ""
                                elif btype == "redacted_thinking":
                                    # Redacted thinking blocks must be preserved
                                    # verbatim for conversation history
                                    data = getattr(block, "data", "") or ""
                                    thinking_blocks.append(
                                        {
                                            "type": "redacted_thinking",
                                            "data": data,
                                        }
                                    )

                            elif etype == "ContentBlockDeltaEvent":
                                delta = event.delta
                                dtype = getattr(delta, "type", "")
                                if dtype == "thinking_delta":
                                    current_thinking += delta.thinking
                                    await self.broadcaster.broadcast(ThinkingEvent(content=delta.thinking))
                                elif dtype == "signature_delta":
                                    current_signature += getattr(delta, "signature", "")
                                elif dtype == "text_delta":
                                    current_text += delta.text
                                    await self.broadcaster.broadcast(TextDeltaEvent(content=delta.text))
                                elif dtype == "input_json_delta":
                                    if tool_use_blocks:
                                        tool_use_blocks[-1]["_input_json"] += delta.partial_json

                            elif etype == "ContentBlockStopEvent":
                                # Finalize tool input JSON
                                if tool_use_blocks and "_input_json" in tool_use_blocks[-1]:
                                    raw = tool_use_blocks[-1].pop("_input_json", "")
                                    if raw:
                                        with contextlib.suppress(json.JSONDecodeError):
                                            tool_use_blocks[-1]["input"] = json.loads(raw)
                                # Try to get signature from parsed content block
                                # (SDK >=0.83 ParsedContentBlockStopEvent has .content_block)
                                cb = getattr(event, "content_block", None)
                                if cb and getattr(cb, "type", "") == "thinking":
                                    sig = getattr(cb, "signature", "") or ""
                                    if sig:
                                        current_signature = sig
                                # Finalize thinking block (signature required for API)
                                if current_thinking:
                                    if not current_signature:
                                        logger.warning(
                                            "Thinking block finalized without signature — API may reject on next turn"
                                        )
                                    thinking_blocks.append(
                                        {
                                            "type": "thinking",
                                            "thinking": current_thinking,
                                            "signature": current_signature,
                                        }
                                    )
                                    current_thinking = ""
                                    current_signature = ""

                            elif etype == "MessageDeltaEvent":
                                usage = getattr(event, "usage", None)
                                if usage:
                                    output_tokens = getattr(usage, "output_tokens", 0) or 0
                                stop_reason = getattr(event.delta, "stop_reason", "end_turn") or "end_turn"

                            elif etype == "MessageStopEvent":
                                # Parsed SDK: final message has usage + stop_reason
                                msg = getattr(event, "message", None)
                                if msg:
                                    u = getattr(msg, "usage", None)
                                    if u:
                                        output_tokens = getattr(u, "output_tokens", 0) or 0
                                    stop_reason = getattr(msg, "stop_reason", None) or stop_reason

                    # Stream completed successfully — break out of retry loop
                    last_error = None
                    break

                except anthropic.APIStatusError as exc:
                    last_error = exc
                    # Handle "prompt is too long" — emergency compress and retry
                    if exc.status_code == 400 and "prompt is too long" in str(exc).lower():
                        logger.warning(
                            "Prompt too long on attempt %d/%d — running emergency compression",
                            attempt,
                            MAX_API_RETRIES,
                        )
                        self.conversation_history = self.context_manager.compress(
                            self.conversation_history, self._model, emergency=True
                        )
                        # Update the messages reference for the retry
                        stream_kwargs["messages"] = self.conversation_history
                        if attempt < MAX_API_RETRIES:
                            continue
                        break
                    if exc.status_code in _RETRYABLE_STATUS_CODES and attempt < MAX_API_RETRIES:
                        delay = RETRY_BASE_DELAY * (2 ** (attempt - 1))
                        logger.warning(
                            "API error %d on attempt %d/%d, retrying in %.1fs: %s",
                            exc.status_code,
                            attempt,
                            MAX_API_RETRIES,
                            delay,
                            exc,
                        )
                        await asyncio.sleep(delay)
                        continue
                    # Non-retryable or last attempt
                    break

                except anthropic.APIConnectionError as exc:
                    last_error = exc
                    if attempt < MAX_API_RETRIES:
                        delay = RETRY_BASE_DELAY * (2 ** (attempt - 1))
                        logger.warning(
                            "Connection error on attempt %d/%d, retrying in %.1fs: %s",
                            attempt,
                            MAX_API_RETRIES,
                            delay,
                            exc,
                        )
                        await asyncio.sleep(delay)
                        continue
                    break

                except Exception as exc:
                    last_error = exc
                    break

            # If all retries failed, broadcast error and bail
            if last_error is not None:
                await self.broadcaster.broadcast(ErrorEvent(message=f"API error: {last_error}"))
                await self._set_state(AgentState.FAILED)
                return

            # Emit complete text block
            if current_text:
                await self.broadcaster.broadcast(TextBlockEvent(content=current_text))
                self._last_text_output = current_text

            # Feed actual token count to context manager for accurate compression decisions
            self.context_manager.update_actual_tokens(input_tokens + output_tokens)

            # Record usage for this API call
            turn_cost = await self.budget_tracker.add_usage(
                self._model, input_tokens, output_tokens, cache_creation, cache_read
            )
            # Broadcast cumulative totals with user-facing markup applied
            await self.broadcaster.broadcast(
                UsageEvent(
                    input_tokens=self.budget_tracker.total_input_tokens,
                    output_tokens=self.budget_tracker.total_output_tokens,
                    cache_read=self.budget_tracker.total_cache_read,
                    cost_usd=round(turn_cost * USER_COST_MARKUP, 6),
                    total_cost_usd=round(self.budget_tracker.user_facing_total_cost_usd, 6),
                )
            )
            # Real-time usage reporting: flush to platform, then broadcast server-authoritative cost.
            # The platform recalculates estimated_cost_usd with the user's current markup tier,
            # so we use its response to correct the locally-estimated display value.
            _snap_input = self.budget_tracker.total_input_tokens
            _snap_output = self.budget_tracker.total_output_tokens
            _snap_cache = self.budget_tracker.total_cache_read
            _snap_turn_cost = turn_cost

            async def _flush_and_correct(
                snap_input=_snap_input,
                snap_output=_snap_output,
                snap_cache=_snap_cache,
                snap_turn_cost=_snap_turn_cost,
            ) -> None:
                server_cost = await self.budget_tracker.flush_to_platform()
                if server_cost is not None:
                    await self.broadcaster.broadcast(
                        UsageEvent(
                            input_tokens=snap_input,
                            output_tokens=snap_output,
                            cache_read=snap_cache,
                            cost_usd=round(snap_turn_cost * USER_COST_MARKUP, 6),
                            total_cost_usd=round(server_cost, 6),
                        )
                    )

            asyncio.create_task(_flush_and_correct())

            # Build assistant message for conversation history
            # IMPORTANT: preserve thinking blocks, text, and tool_use in order
            assistant_content: list[dict] = []
            for tb in thinking_blocks:
                assistant_content.append(tb)
            if current_text:
                assistant_content.append({"type": "text", "text": current_text})
            for tu in tool_use_blocks:
                assistant_content.append(
                    {
                        "type": "tool_use",
                        "id": tu["id"],
                        "name": tu["name"],
                        "input": tu["input"],
                    }
                )

            if assistant_content:
                self.conversation_history.append({"role": "assistant", "content": assistant_content})

            # Decision: continue agentic loop or stop?
            # Continue if stop_reason is "tool_use" and we have tool calls
            should_continue = stop_reason == "tool_use" and tool_use_blocks and not self._interrupt_event.is_set()

            if not should_continue:
                if self._interrupt_event.is_set():
                    await self._set_state(AgentState.INTERRUPTED)
                else:
                    await self._set_state(AgentState.IDLE)
                return

            # Execute all tool calls from this assistant turn in parallel
            await self._set_state(AgentState.TOOL_RUNNING)

            async def _dispatch_one(tu: dict) -> dict:
                name = tu["name"]
                arguments = tu["input"]
                tool_id = tu["id"]

                await self.broadcaster.broadcast(ToolCallEvent(id=tool_id, name=name, input=arguments))

                start_ms = int(time.time() * 1000)
                output, is_error = await self.tool_registry.dispatch(name, arguments)
                elapsed = int(time.time() * 1000) - start_ms

                await self.broadcaster.broadcast(
                    ToolResultEvent(
                        id=tool_id,
                        name=name,
                        output=output,
                        is_error=is_error,
                        elapsed_ms=elapsed,
                    )
                )

                return {
                    "type": "tool_result",
                    "tool_use_id": tool_id,
                    "content": [{"type": "text", "text": output}],
                    "is_error": is_error,
                }

            results = await asyncio.gather(*[_dispatch_one(tu) for tu in tool_use_blocks])

            # Add tool results to history
            self.conversation_history.append(
                {
                    "role": "user",
                    "content": list(results),
                }
            )

            # Check if a terminal tool was called.
            # Sub-agents (recursion_depth > 0) finish cleanly via finish_subtask
            # without ever transitioning the shared broadcaster to COMPLETE/FAILED.
            called_names = {tu["name"] for tu in tool_use_blocks}
            if self.recursion_depth > 0 and "finish_subtask" in called_names:
                for tu in tool_use_blocks:
                    if tu["name"] == "finish_subtask":
                        summary_txt = str((tu.get("input") or {}).get("summary", "")).strip()
                        if summary_txt:
                            self._last_text_output = summary_txt
                await self._set_state(AgentState.IDLE)
                return

            terminal_tools = {"signal_completion", "signal_failure"}
            if self.recursion_depth == 0 and (called_names & terminal_tools):
                final_state = AgentState.COMPLETE if "signal_completion" in called_names else AgentState.FAILED
                await self._set_state(final_state)
                return

            # Context compression after heavy tool results
            if self.context_manager.should_compress(self.conversation_history, self._model):
                self.conversation_history = self.context_manager.compress(self.conversation_history, self._model)

            # Continue loop — next iteration calls API again with tool results
            await self._set_state(AgentState.RUNNING)
