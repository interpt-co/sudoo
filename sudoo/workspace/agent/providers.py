"""Multi-model BYOK provider adapter for the Sudoo workspace agent.

Supports:
- Anthropic (native streaming with prompt caching & extended thinking)
- OpenAI (gpt-4.1, o3, o4-mini, etc.)
- Google Gemini (gemini-2.5-pro, gemini-2.5-flash via OpenAI-compatible API)
- OpenRouter (any provider/model slug)

BYOK mode (`SUDOO_BYOK=1`) passes the user's API key directly to the chosen
provider with 0% platform markup.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

import httpx

PROVIDER_CONFIGS: dict[str, dict[str, str]] = {
    "anthropic": {
        "env_key": "ANTHROPIC_API_KEY",
        "default_model": "claude-sonnet-4-6",
        "base_url": "https://api.anthropic.com",
    },
    "openai": {
        "env_key": "OPENAI_API_KEY",
        "default_model": "gpt-4.1",
        "base_url": "https://api.openai.com/v1",
    },
    "gemini": {
        "env_key": "GEMINI_API_KEY",
        "default_model": "gemini-2.5-pro",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    },
    "openrouter": {
        "env_key": "OPENROUTER_API_KEY",
        "default_model": "anthropic/claude-sonnet-4",
        "base_url": "https://openrouter.ai/api/v1",
    },
}


@dataclass
class ProviderTurnResult:
    """Normalized turn output across Anthropic, OpenAI, Gemini, and OpenRouter."""

    text: str = ""
    tool_use_blocks: list[dict[str, Any]] = field(default_factory=list)
    thinking_blocks: list[dict[str, Any]] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    stop_reason: str = "end_turn"


def detect_provider(model: str, explicit_provider: str | None = None) -> str:
    """Determine which LLM provider should serve ``model``."""
    raw = (explicit_provider or os.environ.get("SUDOO_PROVIDER", "")).strip().lower()
    if raw in PROVIDER_CONFIGS:
        return raw

    m = model.strip().lower()
    if "/" in m:
        return "openrouter"
    if m.startswith(("gemini-", "models/gemini")):
        return "gemini"
    if m.startswith(("gpt-", "o1", "o3", "o4", "chatgpt-")):
        return "openai"
    return "anthropic"


def resolve_api_key(provider: str) -> str:
    """Resolve the API key for ``provider`` from environment variables."""
    cfg = PROVIDER_CONFIGS.get(provider)
    if not cfg:
        raise ValueError(f"Unsupported provider '{provider}'. Valid: {', '.join(sorted(PROVIDER_CONFIGS))}")

    key = os.environ.get(cfg["env_key"], "").strip()
    if not key and provider == "gemini":
        key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            f"Missing API key for provider '{provider}'. Set {cfg['env_key']} in environment or BYOK vault."
        )
    return key


def is_byok_mode() -> bool:
    """Return True when running with a user's own API key (0% markup)."""
    return os.environ.get("SUDOO_BYOK", "").strip().lower() in ("1", "true", "yes")


def anthropic_tools_to_openai(tool_params: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Anthropic ToolParam definitions into OpenAI function tool schemas."""
    out: list[dict[str, Any]] = []
    for t in tool_params:
        out.append(
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
                },
            }
        )
    return out


def anthropic_history_to_openai(system_prompt: str, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert internal Anthropic-format conversation_history to OpenAI chat messages."""
    messages: list[dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    for msg in history:
        role = msg.get("role", "user")
        content = msg.get("content", "")

        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue

        if not isinstance(content, list):
            messages.append({"role": role, "content": str(content)})
            continue

        if role == "assistant":
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    text_parts.append(str(block.get("text", "")))
                elif btype == "tool_use":
                    tool_calls.append(
                        {
                            "id": block["id"],
                            "type": "function",
                            "function": {
                                "name": block["name"],
                                "arguments": json.dumps(block.get("input", {})),
                            },
                        }
                    )
            assistant_msg: dict[str, Any] = {"role": "assistant", "content": "\n".join(text_parts) or None}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages.append(assistant_msg)
        else:
            # User message may contain tool_result blocks and/or text blocks
            user_texts: list[str] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "tool_result":
                    tool_text_parts: list[str] = []
                    inner = block.get("content", "")
                    if isinstance(inner, str):
                        tool_text_parts.append(inner)
                    elif isinstance(inner, list):
                        for sub in inner:
                            if isinstance(sub, dict) and sub.get("type") == "text":
                                tool_text_parts.append(str(sub.get("text", "")))
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": block["tool_use_id"],
                            "content": "\n".join(tool_text_parts),
                        }
                    )
                elif btype == "text":
                    user_texts.append(str(block.get("text", "")))
            if user_texts:
                messages.append({"role": "user", "content": "\n".join(user_texts)})

    return messages


async def call_openai_compatible(
    *,
    provider: str,
    model: str,
    system_prompt: str,
    conversation_history: list[dict[str, Any]],
    tool_params: list[dict[str, Any]],
    max_tokens: int = 16000,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: float = 180.0,
) -> ProviderTurnResult:
    """Execute one non-Anthropic turn via OpenAI / Gemini / OpenRouter Chat Completions API."""
    cfg = PROVIDER_CONFIGS[provider]
    key = api_key or resolve_api_key(provider)
    url = (base_url or os.environ.get(f"{provider.upper()}_BASE_URL", "") or cfg["base_url"]).rstrip("/")

    headers: dict[str, str] = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = os.environ.get("OPENROUTER_SITE_URL", "https://cloud.interpt.co")
        headers["X-Title"] = os.environ.get("OPENROUTER_APP_NAME", "interpt Odoo Studio")

    payload: dict[str, Any] = {
        "model": model,
        "messages": anthropic_history_to_openai(system_prompt, conversation_history),
        "max_tokens": max_tokens,
    }
    if tool_params:
        payload["tools"] = anthropic_tools_to_openai(tool_params)
        payload["tool_choice"] = "auto"

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(f"{url}/chat/completions", headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    text = message.get("content") or ""
    raw_tool_calls = message.get("tool_calls") or []

    tool_use_blocks: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_tool_calls):
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments") or "{}"
        try:
            parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except json.JSONDecodeError:
            parsed_args = {"_raw": raw_args}
        tool_use_blocks.append(
            {
                "id": tc.get("id") or f"call_{idx}",
                "name": fn.get("name", ""),
                "input": parsed_args,
            }
        )

    usage = data.get("usage") or {}
    finish_reason = choice.get("finish_reason") or "stop"
    stop_reason = "tool_use" if (tool_use_blocks or finish_reason == "tool_calls") else "end_turn"

    return ProviderTurnResult(
        text=text,
        tool_use_blocks=tool_use_blocks,
        input_tokens=int(usage.get("prompt_tokens", 0) or 0),
        output_tokens=int(usage.get("completion_tokens", 0) or 0),
        cache_read_tokens=int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0),
        stop_reason=stop_reason,
    )
