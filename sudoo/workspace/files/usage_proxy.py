#!/usr/bin/env python3
"""Anthropic API usage proxy — intercepts API calls to track token consumption.

Runs as a lightweight reverse proxy inside the workspace container.
Forwards all requests to https://api.anthropic.com, extracts token usage
from responses (both streaming SSE and non-streaming JSON), and periodically
flushes aggregated usage data to the platform backend.

Environment variables:
    PLATFORM_CALLBACK_URL  — Platform base URL (e.g. http://host.docker.internal:8000)
    SESSION_ID             — Session ID for the callback endpoint
    SESSION_TOKEN          — Auth token for callback endpoints
    ANTHROPIC_API_KEY      — Forwarded as-is in proxied requests
    SESSION_BUDGET_USD     — Optional per-session budget in USD (proxy-side safety net)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
from collections import defaultdict

from aiohttp import ClientSession, ClientTimeout, web

logging.basicConfig(
    level=logging.INFO,
    format="[usage-proxy] %(levelname)s %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger("usage_proxy")

ANTHROPIC_API_BASE = "https://api.anthropic.com"
LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 9999
FLUSH_INTERVAL = 30  # seconds

# Environment
PLATFORM_CALLBACK_URL = os.environ.get("PLATFORM_CALLBACK_URL", "")
SESSION_ID = os.environ.get("SESSION_ID", "")
SESSION_TOKEN = os.environ.get("SESSION_TOKEN", "")

# Budget limit: optional per-session cap (safety net on top of backend enforcement)
# Rates are per-million tokens (matches DEFAULT_PRICING in pricing_service.py)
_budget_raw = os.environ.get("SESSION_BUDGET_USD", "")
SESSION_BUDGET_USD: float | None = float(_budget_raw) if _budget_raw else None

_PROXY_PRICING: dict[str, dict[str, float]] = {
    "claude-opus-4-6": {"input": 15.0, "output": 75.0, "cache_creation": 18.75, "cache_read": 1.5},
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0, "cache_creation": 3.75, "cache_read": 0.3},
    "claude-haiku-4-5-20251001": {"input": 0.80, "output": 4.0, "cache_creation": 1.0, "cache_read": 0.08},
    "_default": {"input": 15.0, "output": 75.0, "cache_creation": 18.75, "cache_read": 1.5},
}

# Accumulated estimated cost in USD (rough in-proxy estimate, resets on flush)
_accumulated_cost_usd: float = 0.0

# ---------------------------------------------------------------------------
# Usage accumulator
# ---------------------------------------------------------------------------

usage_data: dict[str, dict[str, int]] = defaultdict(
    lambda: {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "request_count": 0,
    }
)
_usage_lock = asyncio.Lock()


def _estimate_cost(model: str, usage: dict) -> float:
    """Estimate the cost in USD for a single API response using proxy-side rates."""
    rates = _PROXY_PRICING.get(model, _PROXY_PRICING["_default"])
    cost = (
        usage.get("input_tokens", 0) * rates["input"] / 1_000_000
        + usage.get("output_tokens", 0) * rates["output"] / 1_000_000
        + usage.get("cache_creation_input_tokens", 0) * rates["cache_creation"] / 1_000_000
        + usage.get("cache_read_input_tokens", 0) * rates["cache_read"] / 1_000_000
    )
    return cost


def _add_usage(model: str, usage: dict) -> None:
    """Add token counts to the accumulator and update the running cost estimate."""
    global _accumulated_cost_usd
    entry = usage_data[model]
    entry["input_tokens"] += usage.get("input_tokens", 0)
    entry["output_tokens"] += usage.get("output_tokens", 0)
    entry["cache_creation_input_tokens"] += usage.get("cache_creation_input_tokens", 0)
    entry["cache_read_input_tokens"] += usage.get("cache_read_input_tokens", 0)
    entry["request_count"] += 1
    _accumulated_cost_usd += _estimate_cost(model, usage)


# ---------------------------------------------------------------------------
# Flush to platform
# ---------------------------------------------------------------------------

_http_session: ClientSession | None = None


async def _get_http_session() -> ClientSession:
    global _http_session
    if _http_session is None or _http_session.closed:
        _http_session = ClientSession(timeout=ClientTimeout(total=10))
    return _http_session


async def flush_usage() -> None:
    """POST accumulated usage to the platform callback endpoint."""
    if not PLATFORM_CALLBACK_URL or not SESSION_ID or not SESSION_TOKEN:
        return

    async with _usage_lock:
        if not usage_data:
            return
        # Snapshot and reset
        payload = {model: dict(counts) for model, counts in usage_data.items()}
        usage_data.clear()

    url = f"{PLATFORM_CALLBACK_URL}/api/callbacks/session/{SESSION_ID}/usage"
    try:
        session = await _get_http_session()
        async with session.post(
            url,
            json=payload,
            headers={"X-Session-Token": SESSION_TOKEN},
        ) as resp:
            if resp.status == 200:
                log.info("Flushed usage: %s", json.dumps(payload, separators=(",", ":")))
            else:
                body = await resp.text()
                log.warning("Flush failed (%d): %s — re-queuing data", resp.status, body[:200])
                # Re-queue the data
                async with _usage_lock:
                    for model, counts in payload.items():
                        for key, val in counts.items():
                            usage_data[model][key] += val
    except Exception as exc:
        log.warning("Flush error: %s — re-queuing data", exc)
        async with _usage_lock:
            for model, counts in payload.items():
                for key, val in counts.items():
                    usage_data[model][key] += val


async def periodic_flush() -> None:
    """Background task: flush usage every FLUSH_INTERVAL seconds."""
    while True:
        await asyncio.sleep(FLUSH_INTERVAL)
        try:
            await flush_usage()
        except Exception:
            log.exception("Unexpected error in periodic flush")


# ---------------------------------------------------------------------------
# SSE parsing helpers
# ---------------------------------------------------------------------------


def _parse_sse_line(line: str) -> tuple[str | None, str | None]:
    """Parse a single SSE line into (field, value) or (None, None)."""
    if not line or line.startswith(":"):
        return None, None
    if ":" in line:
        field, _, value = line.partition(":")
        return field.strip(), value.lstrip(" ")
    return line, ""


# ---------------------------------------------------------------------------
# Proxy handler
# ---------------------------------------------------------------------------

# Headers that should not be forwarded between client ↔ upstream
_HOP_BY_HOP = frozenset(
    {
        "transfer-encoding",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "upgrade",
        "host",
        "content-length",
    }
)


async def handle_request(request: web.Request) -> web.StreamResponse:
    """Forward a request to the Anthropic API and intercept usage from the response."""
    # Health endpoint
    if request.path == "/health":
        return web.json_response({"status": "ok"})

    # Budget check: block requests if the accumulated cost exceeds the proxy-side budget
    if SESSION_BUDGET_USD is not None and _accumulated_cost_usd > SESSION_BUDGET_USD:
        log.warning(
            "Budget exceeded: $%.4f / $%.4f — blocking request",
            _accumulated_cost_usd,
            SESSION_BUDGET_USD,
        )
        return web.json_response(
            {
                "error": {
                    "type": "budget_exceeded",
                    "message": (
                        f"Session budget of ${SESSION_BUDGET_USD:.2f} exceeded. "
                        f"Current usage: ${_accumulated_cost_usd:.2f}. "
                        "Please contact your admin or upgrade your plan."
                    ),
                }
            },
            status=429,
        )

    # Build upstream URL
    upstream_url = ANTHROPIC_API_BASE + request.path
    if request.query_string:
        upstream_url += "?" + request.query_string

    # Read request body
    body = await request.read()

    # Extract model and stream flag from the request body
    model = "unknown"
    is_stream = False
    try:
        req_json = json.loads(body) if body else {}
        model = req_json.get("model", "unknown")
        is_stream = req_json.get("stream", False)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass

    # Forward headers (skip hop-by-hop)
    fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP}
    # Ensure auth header is present
    if "x-api-key" not in {k.lower() for k in fwd_headers}:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if api_key:
            fwd_headers["x-api-key"] = api_key

    session = await _get_http_session()

    try:
        upstream_resp = await session.request(
            method=request.method,
            url=upstream_url,
            headers=fwd_headers,
            data=body,
            timeout=ClientTimeout(total=600),  # Long timeout for streaming
        )
    except Exception as exc:
        log.error("Upstream connection error: %s", exc)
        return web.json_response(
            {"error": {"type": "proxy_error", "message": str(exc)}},
            status=502,
        )

    if is_stream and upstream_resp.status == 200:
        return await _handle_streaming(request, upstream_resp, model)
    else:
        return await _handle_non_streaming(request, upstream_resp, model)


async def _handle_non_streaming(
    request: web.Request,
    upstream_resp,
    model: str,
) -> web.Response:
    """Forward a non-streaming response and extract usage."""
    resp_body = await upstream_resp.read()

    # Extract usage from response JSON
    try:
        resp_json = json.loads(resp_body)
        usage = resp_json.get("usage", {})
        if usage:
            resp_model = resp_json.get("model", model)
            _add_usage(resp_model, usage)
            log.debug("Non-stream usage [%s]: %s", resp_model, usage)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass

    # Build response headers
    resp_headers = {k: v for k, v in upstream_resp.headers.items() if k.lower() not in _HOP_BY_HOP}

    return web.Response(
        body=resp_body,
        status=upstream_resp.status,
        headers=resp_headers,
    )


async def _handle_streaming(
    request: web.Request,
    upstream_resp,
    model: str,
) -> web.StreamResponse:
    """Forward an SSE streaming response, parsing usage from events as they pass through."""
    resp_headers = {k: v for k, v in upstream_resp.headers.items() if k.lower() not in _HOP_BY_HOP}

    response = web.StreamResponse(
        status=upstream_resp.status,
        headers=resp_headers,
    )
    await response.prepare(request)

    # Track usage across the stream
    accumulated_usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
    }
    resp_model = model
    current_event = None

    try:
        async for chunk in upstream_resp.content.iter_any():
            # Forward the chunk immediately — never delay the stream
            await response.write(chunk)

            # Parse SSE events from the chunk for usage extraction
            try:
                text = chunk.decode("utf-8", errors="replace")
                for line in text.split("\n"):
                    line = line.rstrip("\r")
                    field, value = _parse_sse_line(line)
                    if field == "event":
                        current_event = value
                    elif field == "data" and value:
                        try:
                            data = json.loads(value)
                        except json.JSONDecodeError:
                            continue

                        if current_event == "message_start":
                            # message_start contains the full message object with usage
                            msg = data.get("message", {})
                            resp_model = msg.get("model", model)
                            usage = msg.get("usage", {})
                            accumulated_usage["input_tokens"] += usage.get("input_tokens", 0)
                            accumulated_usage["cache_creation_input_tokens"] += usage.get(
                                "cache_creation_input_tokens", 0
                            )
                            accumulated_usage["cache_read_input_tokens"] += usage.get("cache_read_input_tokens", 0)

                        elif current_event == "message_delta":
                            # message_delta contains output token usage
                            usage = data.get("usage", {})
                            accumulated_usage["output_tokens"] += usage.get("output_tokens", 0)

            except Exception:
                # Never let parsing errors affect the stream
                pass

    except Exception as exc:
        log.warning("Stream forwarding error: %s", exc)
    finally:
        # Record accumulated usage for this request
        if any(v > 0 for v in accumulated_usage.values()):
            _add_usage(resp_model, accumulated_usage)
            log.debug("Stream usage [%s]: %s", resp_model, accumulated_usage)

        with contextlib.suppress(Exception):
            await response.write_eof()

    return response


# ---------------------------------------------------------------------------
# App setup and lifecycle
# ---------------------------------------------------------------------------


async def on_startup(app: web.Application) -> None:
    app["flush_task"] = asyncio.create_task(periodic_flush())
    budget_str = f"${SESSION_BUDGET_USD:.2f}" if SESSION_BUDGET_USD is not None else "unlimited"
    log.info(
        "Usage proxy started on %s:%d (session=%s, callback=%s, budget=%s)",
        LISTEN_HOST,
        LISTEN_PORT,
        SESSION_ID,
        PLATFORM_CALLBACK_URL or "disabled",
        budget_str,
    )


async def on_cleanup(app: web.Application) -> None:
    # Cancel periodic flush
    task = app.get("flush_task")
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    # Final flush
    log.info("Final usage flush...")
    await flush_usage()

    # Close HTTP session
    global _http_session
    if _http_session and not _http_session.closed:
        await _http_session.close()

    log.info("Usage proxy shut down.")


def create_app() -> web.Application:
    app = web.Application()
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    # Catch-all route — forwards everything to Anthropic API
    app.router.add_route("*", "/{path:.*}", handle_request)
    return app


if __name__ == "__main__":
    app = create_app()
    web.run_app(app, host=LISTEN_HOST, port=LISTEN_PORT, print=None)
