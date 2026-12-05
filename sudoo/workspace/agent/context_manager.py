"""Context window management and budget tracking.

Compression strategy: instead of summarizing middle messages (which loses
structured data and confuses the model), we truncate large tool results
in older messages while preserving the conversation structure intact.
This mirrors how Claude CLI handles context limits.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import defaultdict

import httpx

logger = logging.getLogger(__name__)

# Context limits per model (tokens)
CONTEXT_LIMITS: dict[str, int] = {
    "claude-opus-4-6": 200_000,
    "claude-sonnet-4-6": 200_000,
    "claude-haiku-4-5-20251001": 200_000,
    "gpt-4.1": 1_000_000,
    "gpt-4.1-mini": 1_000_000,
    "o3": 200_000,
    "o4-mini": 200_000,
    "gemini-2.5-pro": 1_000_000,
    "gemini-2.5-flash": 1_000_000,
    "_default": 200_000,
}

COMPRESS_THRESHOLD = 0.70  # Compress when estimated tokens > 70% of limit

# When truncating tool results, keep this many chars of output
TOOL_RESULT_KEEP_CHARS = 500
# Browser/image tool results are truncated much more aggressively
BINARY_TOOL_KEEP_CHARS = 80
# Messages in the tail are never truncated (on first pass)
TAIL_PRESERVE_COUNT = 20
# Emergency compression truncates even tail messages, preserving only the last N
EMERGENCY_TAIL_PRESERVE = 6

_PRICING: dict[str, dict[str, float]] = {
    "claude-opus-4-6": {"input": 5.0, "output": 25.0, "cache_creation": 6.25, "cache_read": 0.50},
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0, "cache_creation": 3.75, "cache_read": 0.30},
    "claude-haiku-4-5-20251001": {"input": 1.0, "output": 5.0, "cache_creation": 1.25, "cache_read": 0.10},
    "gpt-4.1": {"input": 2.0, "output": 8.0, "cache_creation": 2.0, "cache_read": 0.50},
    "gpt-4.1-mini": {"input": 0.40, "output": 1.60, "cache_creation": 0.40, "cache_read": 0.10},
    "o3": {"input": 2.0, "output": 8.0, "cache_creation": 2.0, "cache_read": 0.50},
    "o4-mini": {"input": 1.10, "output": 4.40, "cache_creation": 1.10, "cache_read": 0.275},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.0, "cache_creation": 1.25, "cache_read": 0.31},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60, "cache_creation": 0.15, "cache_read": 0.0375},
    "_default": {"input": 3.0, "output": 15.0, "cache_creation": 3.75, "cache_read": 0.30},
}

PLATFORM_CALLBACK_URL = os.environ.get("PLATFORM_CALLBACK_URL", "")
SESSION_ID = os.environ.get("SESSION_ID", "")
SESSION_TOKEN = os.environ.get("SESSION_TOKEN", "")
SESSION_BUDGET_USD: float | None = float(v) if (v := os.environ.get("SESSION_BUDGET_USD", "")) else None
# Markup multiplier injected by the platform so the workspace displays user-facing costs.
# BYOK sessions (SUDOO_BYOK=1) always carry 0% markup (1.0).
USER_COST_MARKUP: float = (
    1.0
    if os.environ.get("SUDOO_BYOK", "").strip().lower() in ("1", "true", "yes")
    else float(os.environ.get("USER_COST_MARKUP", "1.0"))
)


def _estimate_cost(model: str, usage: dict) -> float:
    rates = _PRICING.get(model, _PRICING["_default"])
    return (
        usage.get("input_tokens", 0) * rates["input"] / 1_000_000
        + usage.get("output_tokens", 0) * rates["output"] / 1_000_000
        + usage.get("cache_creation_input_tokens", 0) * rates["cache_creation"] / 1_000_000
        + usage.get("cache_read_input_tokens", 0) * rates["cache_read"] / 1_000_000
    )


def _count_tokens_estimate(messages: list[dict]) -> int:
    """Rough token estimate based on character count.

    Uses chars/4 for normal text, but chars/2 for base64-heavy content
    (screenshots, images) since base64 is much denser in tokens.
    """
    total_chars = 0
    for msg in messages:
        content = msg.get("content", "")
        if isinstance(content, str):
            total_chars += len(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    # tool_use input can contain large data (browser screenshots)
                    if block.get("type") == "tool_use":
                        inp = block.get("input", {})
                        inp_str = str(inp) if not isinstance(inp, str) else inp
                        # Base64 content is ~1.3 tokens/char; use chars/2 as safe estimate
                        if len(inp_str) > 10000:
                            total_chars += len(inp_str) * 2  # penalize large inputs
                        else:
                            total_chars += len(inp_str)
                        continue
                    # Count text in various block types
                    for key in ("text", "content", "thinking"):
                        val = block.get(key, "")
                        if isinstance(val, str):
                            total_chars += len(val)
                        elif isinstance(val, list):
                            # tool_result content: [{"type": "text", "text": "..."}]
                            for sub in val:
                                if isinstance(sub, dict):
                                    t = str(sub.get("text", ""))
                                    # Penalize large base64/binary-looking content
                                    if len(t) > 10000:
                                        total_chars += len(t) * 2
                                    else:
                                        total_chars += len(t)
    return total_chars // 4


def _truncate_tool_result(block: dict, keep_chars: int = TOOL_RESULT_KEEP_CHARS) -> dict:
    """Truncate a tool_result content block, keeping the first N chars."""
    if block.get("type") != "tool_result":
        return block

    content = block.get("content")
    if isinstance(content, str):
        if len(content) <= keep_chars:
            return block
        return {
            **block,
            "content": content[:keep_chars] + f"\n\n[... truncated {len(content) - keep_chars} chars ...]",
        }
    elif isinstance(content, list):
        new_items = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text", "")
                if len(text) > keep_chars:
                    new_items.append(
                        {
                            **item,
                            "text": text[:keep_chars] + f"\n\n[... truncated {len(text) - keep_chars} chars ...]",
                        }
                    )
                else:
                    new_items.append(item)
            else:
                new_items.append(item)
        return {**block, "content": new_items}
    return block


def _truncate_tool_use_input(block: dict, keep_chars: int = TOOL_RESULT_KEEP_CHARS) -> dict:
    """Truncate a tool_use input block if it contains large values (e.g. base64 screenshots)."""
    if block.get("type") != "tool_use":
        return block

    inp = block.get("input", {})
    if not isinstance(inp, dict):
        return block

    inp_str = str(inp)
    if len(inp_str) <= keep_chars * 2:
        return block

    # Truncate individual large string values in the input dict
    new_input = {}
    changed = False
    for k, v in inp.items():
        if isinstance(v, str) and len(v) > keep_chars:
            new_input[k] = v[:keep_chars] + f"... [truncated {len(v) - keep_chars} chars]"
            changed = True
        else:
            new_input[k] = v

    return {**block, "input": new_input} if changed else block


class ContextManager:
    def __init__(self) -> None:
        # Track the actual input_tokens from the last API response
        self._last_input_tokens: int = 0

    def update_actual_tokens(self, input_tokens: int) -> None:
        """Update with the real token count from the API response."""
        self._last_input_tokens = input_tokens

    def should_compress(self, messages: list[dict], model: str = "claude-sonnet-4-6") -> bool:
        limit = CONTEXT_LIMITS.get(model, CONTEXT_LIMITS["_default"])
        # Use actual tokens if available, otherwise estimate
        if self._last_input_tokens > 0:
            return self._last_input_tokens > int(limit * COMPRESS_THRESHOLD)
        estimated = _count_tokens_estimate(messages)
        return estimated > int(limit * COMPRESS_THRESHOLD)

    def needs_emergency_compress(self, model: str = "claude-sonnet-4-6") -> bool:
        """Check if we're dangerously close to the limit based on actual API token count."""
        limit = CONTEXT_LIMITS.get(model, CONTEXT_LIMITS["_default"])
        return self._last_input_tokens > int(limit * 0.92)

    def compress(self, messages: list[dict], model: str = "claude-sonnet-4-6", emergency: bool = False) -> list[dict]:
        """Truncate old tool results to reduce context size.

        Strategy (mirrors Claude CLI approach):
        - Keep the last TAIL_PRESERVE_COUNT messages completely intact
        - For older messages, truncate large tool_result AND tool_use blocks
        - Preserve all conversation structure (roles, tool_use IDs, thinking blocks)
        - Never delete messages — only shrink their content

        In emergency mode (called when actual tokens > 92% of limit):
        - Use a smaller tail preserve count
        - Truncate tool_use inputs in ALL messages (even tail)
        - More aggressive truncation thresholds

        This is synchronous and doesn't require an API call.
        """
        tail_count = EMERGENCY_TAIL_PRESERVE if emergency else TAIL_PRESERVE_COUNT
        keep_chars = BINARY_TOOL_KEEP_CHARS if emergency else TOOL_RESULT_KEEP_CHARS

        if len(messages) <= tail_count and not emergency:
            return messages

        cutoff = max(0, len(messages) - tail_count)
        compressed = []

        for i, msg in enumerate(messages):
            if i >= cutoff and not emergency:
                # Tail — preserve exactly as-is (unless emergency)
                compressed.append(msg)
                continue

            content = msg.get("content")
            if not isinstance(content, list):
                compressed.append(msg)
                continue

            # In the tail during emergency, only truncate tool_use inputs
            # (tool_results in tail are preserved to avoid breaking tool_use_id linkage)
            is_tail = i >= cutoff

            # Process content blocks
            new_content = []
            changed = False
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    if is_tail and not emergency:
                        new_content.append(block)
                    else:
                        truncated = _truncate_tool_result(block, keep_chars)
                        if truncated is not block:
                            changed = True
                        new_content.append(truncated)
                elif isinstance(block, dict) and block.get("type") == "tool_use":
                    truncated = _truncate_tool_use_input(block, keep_chars)
                    if truncated is not block:
                        changed = True
                    new_content.append(truncated)
                elif isinstance(block, dict) and block.get("type") == "thinking":
                    # Truncate old thinking blocks too — they can be very large
                    thinking = block.get("thinking", "")
                    if len(thinking) > keep_chars:
                        new_content.append(
                            {
                                **block,
                                "thinking": thinking[:keep_chars]
                                + f"\n\n[... truncated {len(thinking) - keep_chars} chars ...]",
                            }
                        )
                        changed = True
                    else:
                        new_content.append(block)
                elif isinstance(block, dict) and block.get("type") == "text":
                    # Truncate very long text blocks in old messages
                    text = block.get("text", "")
                    text_limit = keep_chars * 4  # text gets a higher limit
                    if not is_tail and len(text) > text_limit:
                        new_content.append(
                            {
                                **block,
                                "text": text[:text_limit] + f"\n\n[... truncated {len(text) - text_limit} chars ...]",
                            }
                        )
                        changed = True
                    else:
                        new_content.append(block)
                else:
                    new_content.append(block)

            if changed:
                compressed.append({**msg, "content": new_content})
            else:
                compressed.append(msg)

        after_estimate = _count_tokens_estimate(compressed)
        limit = CONTEXT_LIMITS.get(model, CONTEXT_LIMITS["_default"])
        if after_estimate > int(limit * 0.85) and not emergency:
            logger.warning(
                "Standard compression insufficient (est %d tokens > 85%% of %d), running emergency pass",
                after_estimate,
                limit,
            )
            return self.compress(compressed, model, emergency=True)

        return compressed


class BudgetTracker:
    def __init__(self) -> None:
        self._total_cost_usd: float = 0.0
        self._total_input_tokens: int = 0
        self._total_output_tokens: int = 0
        self._total_cache_read: int = 0
        self._pending_usage: dict[str, dict[str, int]] = defaultdict(
            lambda: {
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
                "request_count": 0,
            }
        )
        self._lock = asyncio.Lock()

    @property
    def total_cost_usd(self) -> float:
        """Raw API cost (without markup). Use user_facing_total_cost_usd for display."""
        return self._total_cost_usd

    @property
    def user_facing_total_cost_usd(self) -> float:
        """User-facing cost with markup applied."""
        return self._total_cost_usd * USER_COST_MARKUP

    @property
    def total_input_tokens(self) -> int:
        return self._total_input_tokens

    @property
    def total_output_tokens(self) -> int:
        return self._total_output_tokens

    @property
    def total_cache_read(self) -> int:
        return self._total_cache_read

    def budget_exceeded(self) -> bool:
        if SESSION_BUDGET_USD is None:
            return False
        # Compare user-facing cost (with markup) against budget, since credits
        # are deducted at the marked-up rate.
        return self.user_facing_total_cost_usd >= SESSION_BUDGET_USD

    async def add_usage(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cache_creation_input_tokens: int = 0,
        cache_read_input_tokens: int = 0,
    ) -> float:
        """Add usage for a turn. Returns the turn cost in USD."""
        usage = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_input_tokens": cache_creation_input_tokens,
            "cache_read_input_tokens": cache_read_input_tokens,
        }
        cost = _estimate_cost(model, usage)
        async with self._lock:
            self._total_cost_usd += cost
            self._total_input_tokens += input_tokens
            self._total_output_tokens += output_tokens
            self._total_cache_read += cache_read_input_tokens
            entry = self._pending_usage[model]
            entry["input_tokens"] += input_tokens
            entry["output_tokens"] += output_tokens
            entry["cache_creation_input_tokens"] += cache_creation_input_tokens
            entry["cache_read_input_tokens"] += cache_read_input_tokens
            entry["request_count"] += 1
        return cost

    async def flush_to_platform(self) -> float | None:
        """POST pending usage to the platform callback.

        Returns the server's estimated_cost_usd (user-facing, with current markup)
        if the platform echoes it back, or None if unavailable.
        This lets the workspace display the authoritative server-calculated cost
        rather than a locally-estimated value that may use a stale markup tier.
        """
        if not PLATFORM_CALLBACK_URL or not SESSION_ID or not SESSION_TOKEN:
            return None
        async with self._lock:
            if not self._pending_usage:
                return None
            payload = {m: dict(c) for m, c in self._pending_usage.items()}
            self._pending_usage.clear()

        url = f"{PLATFORM_CALLBACK_URL}/api/callbacks/session/{SESSION_ID}/usage"
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    url,
                    json={"usage": payload},
                    headers={"X-Session-Token": SESSION_TOKEN},
                )
                if resp.status_code != 200:
                    logger.warning("Usage flush failed (%d): %s", resp.status_code, resp.text[:200])
                    # Re-queue on failure
                    async with self._lock:
                        for mdl, counts in payload.items():
                            for k, v in counts.items():
                                self._pending_usage[mdl][k] += v
                    return None
                # Platform echoes back the authoritative user-facing cost
                try:
                    data = resp.json()
                    server_cost = data.get("estimated_cost_usd")
                    if server_cost is not None:
                        return float(server_cost)
                except Exception:
                    pass
        except Exception as exc:
            logger.warning("Usage flush error: %s — re-queuing", exc)
            async with self._lock:
                for mdl, counts in payload.items():
                    for k, v in counts.items():
                        self._pending_usage[mdl][k] += v
        return None
