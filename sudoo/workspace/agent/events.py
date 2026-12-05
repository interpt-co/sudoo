"""Structured event types and broadcaster for the WebSocket agent stream."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import asdict, dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_EVENT_LOG = 5000  # Max events kept in memory for replay


@dataclass
class AgentEvent:
    """Base class for all agent events. type field discriminates."""

    type: str = field(init=False, default="")

    def to_json(self) -> str:
        return json.dumps(asdict(self))


@dataclass
class ThinkingEvent(AgentEvent):
    content: str = ""
    type: str = field(init=False, default="thinking")


@dataclass
class TextDeltaEvent(AgentEvent):
    content: str = ""
    type: str = field(init=False, default="text_delta")


@dataclass
class TextBlockEvent(AgentEvent):
    content: str = ""
    type: str = field(init=False, default="text_block")


@dataclass
class ToolCallEvent(AgentEvent):
    id: str = ""
    name: str = ""
    input: dict[str, Any] = field(default_factory=dict)
    type: str = field(init=False, default="tool_call")


@dataclass
class ToolResultEvent(AgentEvent):
    id: str = ""
    name: str = ""
    output: str = ""
    is_error: bool = False
    elapsed_ms: int = 0
    type: str = field(init=False, default="tool_result")


@dataclass
class UsageEvent(AgentEvent):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cost_usd: float = 0.0
    total_cost_usd: float = 0.0
    type: str = field(init=False, default="usage")


@dataclass
class StatusEvent(AgentEvent):
    value: str = ""  # starting|running|tool_running|waiting_user|idle|complete|failed|budget_exceeded|interrupted
    type: str = field(init=False, default="status")


@dataclass
class UserPromptEvent(AgentEvent):
    id: str = ""
    question: str = ""
    prompt_type: str = ""  # confirm|select|text|multiselect
    options: list[str] = field(default_factory=list)
    type: str = field(init=False, default="user_prompt")


@dataclass
class ErrorEvent(AgentEvent):
    message: str = ""
    type: str = field(init=False, default="error")


@dataclass
class FileChangeEvent(AgentEvent):
    change_type: str = ""  # tree|file
    path: str = ""
    type: str = field(init=False, default="file_change")


@dataclass
class SubAgentStartEvent(AgentEvent):
    agent_id: str = ""
    parent_id: str = ""
    task: str = ""
    context_key: str = ""
    depth: int = 0
    type: str = field(init=False, default="subagent_start")


@dataclass
class SubAgentCompleteEvent(AgentEvent):
    agent_id: str = ""
    parent_id: str = ""
    context_key: str = ""
    success: bool = True
    summary: str = ""
    type: str = field(init=False, default="subagent_complete")


class EventBroadcaster:
    """Broadcast events to all connected WebSocket clients + maintain replay log."""

    def __init__(self) -> None:
        self._clients: set[asyncio.Queue] = set()
        self._lock = asyncio.Lock()
        self._history: list[str] = []  # JSON strings, capped at MAX_EVENT_LOG

    async def subscribe(self) -> asyncio.Queue:
        """Return a queue that will receive all future events."""
        q: asyncio.Queue = asyncio.Queue()
        async with self._lock:
            self._clients.add(q)
        return q

    async def unsubscribe(self, q: asyncio.Queue) -> None:
        async with self._lock:
            self._clients.discard(q)

    async def broadcast(self, event: AgentEvent) -> None:
        """Broadcast an event to all subscribers and append to history."""
        msg = event.to_json()
        async with self._lock:
            self._history.append(msg)
            if len(self._history) > MAX_EVENT_LOG:
                self._history = self._history[-MAX_EVENT_LOG:]
            dead = set()
            for q in self._clients:
                try:
                    q.put_nowait(msg)
                except asyncio.QueueFull:
                    dead.add(q)
            self._clients -= dead

    @property
    def history(self) -> list[str]:
        """Return a snapshot of the event history."""
        return list(self._history)

    def full_history(self) -> list[dict]:
        """Return all events as parsed dicts (for transcript serialization)."""
        result = []
        for msg in self._history:
            with contextlib.suppress(Exception):
                result.append(json.loads(msg))
        return result
