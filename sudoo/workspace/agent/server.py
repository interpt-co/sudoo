"""FastAPI server — replaces prompt_server.py. Serves on port 6090."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import threading
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from queue import Empty, Queue
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

logger = logging.getLogger(__name__)

PORT = 6090
UI_DIR = Path("/opt/ui")
WORKSPACE_DIR = Path("/workspace/src")
WORKSPACE_TOKEN = os.environ.get("WORKSPACE_TOKEN", "")

SKIP_DIRS = {
    "__pycache__",
    ".git",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".cache",
    ".venv",
    "venv",
}
MAX_FILE_SIZE = 1024 * 1024  # 1MB

# Global singletons (set during lifespan startup)
_broadcaster: Any = None
_agent_loop: Any = None
_budget_tracker: Any = None
_mcp_bridge: Any = None

# Session lifecycle flags
_terminal_signaled: bool = False  # Set when signal_completion/signal_failure called
_recording_proc: subprocess.Popen | None = None  # ffmpeg x11grab process

# User prompt state (MCP workspace_tools bridge)
_user_prompts: dict[str, dict] = {}
_user_prompt_lock = asyncio.Lock()

# File change SSE queues
_file_change_queues: list[Queue] = []
_file_change_lock = threading.Lock()


def _check_auth(authorization: str | None, query_token: str | None) -> bool:
    if not WORKSPACE_TOKEN:
        return True
    if authorization and authorization.startswith("Bearer ") and authorization[7:] == WORKSPACE_TOKEN:
        return True
    return query_token == WORKSPACE_TOKEN


def build_file_tree(root: Path, max_depth: int = 8) -> list[dict]:
    def _walk(directory: Path, depth: int) -> list[dict]:
        if depth > max_depth:
            return []
        entries = []
        try:
            items = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError:
            return []
        for item in items:
            if item.name in SKIP_DIRS or item.name.startswith("."):
                continue
            if item.is_dir():
                entries.append(
                    {
                        "name": item.name,
                        "type": "dir",
                        "path": str(item.relative_to(root)),
                        "children": _walk(item, depth + 1),
                    }
                )
            elif item.is_file():
                entries.append(
                    {
                        "name": item.name,
                        "type": "file",
                        "path": str(item.relative_to(root)),
                    }
                )
        return entries

    return _walk(root, 0)


def _start_file_watcher() -> None:
    def _broadcast_change(event: dict) -> None:
        with _file_change_lock:
            dead = []
            for q in _file_change_queues:
                try:
                    q.put_nowait(event)
                except Exception:
                    dead.append(q)
            for q in dead:
                _file_change_queues.remove(q)

    def _watcher() -> None:
        while True:
            try:
                proc = subprocess.Popen(
                    [
                        "inotifywait",
                        "-r",
                        "-m",
                        "--exclude",
                        r"(__pycache__|\.git|node_modules|\.cache)",
                        "-e",
                        "create,delete,modify,move",
                        "--format",
                        "%e %w%f",
                        str(WORKSPACE_DIR),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                last_tree_notify = 0.0
                last_file_events: dict[str, float] = {}

                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    now = time.time()
                    parts = line.split(" ", 1)
                    events = parts[0] if parts else ""
                    filepath = parts[1] if len(parts) > 1 else ""

                    if "CREATE" in events or "DELETE" in events or "MOVED" in events or "ISDIR" in events:
                        if now - last_tree_notify > 1.0:
                            last_tree_notify = now
                            _broadcast_change({"type": "tree"})
                    elif "MODIFY" in events and filepath:
                        rel = filepath.replace(str(WORKSPACE_DIR) + "/", "", 1)
                        if now - last_file_events.get(rel, 0) > 0.5:
                            last_file_events[rel] = now
                            _broadcast_change({"type": "file", "path": rel})

            except FileNotFoundError:
                break  # inotifywait not installed
            except Exception:
                time.sleep(3)

    threading.Thread(target=_watcher, daemon=True).start()


async def _periodic_flush() -> None:
    while True:
        await asyncio.sleep(30)
        if _budget_tracker:
            try:
                await _budget_tracker.flush_to_platform()
            except Exception:
                logger.exception("Usage flush failed")


def _save_transcript() -> None:
    if not _broadcaster:
        return
    try:
        events = _broadcaster.full_history()
        Path("/workspace/transcript.json").write_text(json.dumps({"events": events}))
        logger.info("Transcript saved (%d events)", len(events))
    except Exception:
        logger.exception("Failed to save transcript")


def _get_shutdown_reason() -> str:
    """Determine a human-readable reason for the session ending."""
    if not _agent_loop:
        return "server stopped"
    state = _agent_loop.state
    mapping = {
        "complete": "task completed",
        "failed": "agent reported failure",
        "interrupted": "interrupted by user",
        "budget_exceeded": "budget exceeded",
        "idle": "session ended",
        "running": "session interrupted while running",
        "tool_running": "session interrupted during tool execution",
        "waiting_user": "session interrupted while waiting for user input",
    }
    return mapping.get(state.value, "session ended")


def _commit_wip_if_needed(reason: str) -> None:
    """Commit any uncommitted changes as a WIP commit before session ends."""
    src_dir = Path("/workspace/src")
    if not src_dir.exists() or not (src_dir / ".git").exists():
        return
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=src_dir,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if not result.stdout.strip():
            return  # clean tree — nothing to commit
        subprocess.run(["git", "add", "-A"], cwd=src_dir, timeout=10, check=True)
        session_id = os.environ.get("SESSION_ID", "")[:8]
        msg = f"⚠️ WIP [{session_id}]: {reason}"
        subprocess.run(
            ["git", "commit", "--no-gpg-sign", "-m", msg],
            cwd=src_dir,
            timeout=10,
            check=True,
        )
        logger.info("WIP commit created: %s", msg)
    except Exception:
        logger.exception("Failed to create WIP commit")


def _start_display_recording() -> subprocess.Popen | None:
    """Start ffmpeg recording the virtual X display to /workspace/recording.webm."""
    display = os.environ.get("DISPLAY", ":99")
    try:
        proc = subprocess.Popen(
            [
                "ffmpeg",
                "-y",
                "-f",
                "x11grab",
                "-r",
                "15",
                "-i",
                display,
                "-c:v",
                "libvpx-vp9",
                "-crf",
                "35",
                "-b:v",
                "0",
                "-deadline",
                "realtime",
                "-cpu-used",
                "8",
                "/workspace/recording.webm",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        logger.info("Display recording started (pid %d)", proc.pid)
        return proc
    except FileNotFoundError:
        logger.info("ffmpeg not available — skipping display recording")
        return None
    except Exception:
        logger.exception("Failed to start display recording")
        return None


async def _fetch_rag_context() -> str:
    """Fetch relevant RAG knowledge for the current session's task.

    Calls the platform callback to retrieve knowledge documents relevant to the
    task type, description, Odoo version, and module names. Returns a formatted
    markdown section to append to the system prompt, or empty string on failure.
    """
    platform_url = os.environ.get("PLATFORM_CALLBACK_URL", "")
    session_id = os.environ.get("SESSION_ID", "")
    session_token = os.environ.get("SESSION_TOKEN", "")

    if not platform_url or not session_id or not session_token:
        return ""

    task_type = os.environ.get("TASK_TYPE", "")
    task_description = os.environ.get("TASK_DESCRIPTION", "")
    odoo_version = os.environ.get("ODOO_VERSION", "")
    module_name = os.environ.get("MODULE_NAME", "")

    if not task_description:
        return ""

    body: dict[str, Any] = {
        "task_type": task_type,
        "task_description": task_description,
    }
    if odoo_version:
        body["odoo_version"] = odoo_version
    if module_name:
        body["module_names"] = [m.strip() for m in module_name.split(",") if m.strip()]

    try:
        import httpx

        url = f"{platform_url}/api/callbacks/session/{session_id}/knowledge/context"
        headers = {"X-Session-Token": session_token}
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json=body, headers=headers)
        if resp.status_code == 200:
            context = resp.json().get("context", "")
            if context and context.strip():
                return context
    except Exception:
        logger.debug("Failed to fetch RAG context", exc_info=True)

    return ""


async def _auto_generate_summary(reason: str) -> None:
    """Post a minimal summary to the platform if signal_completion/signal_failure was never called."""
    if _terminal_signaled:
        return  # Already handled by agent explicitly

    platform_url = os.environ.get("PLATFORM_CALLBACK_URL", "")
    session_id = os.environ.get("SESSION_ID", "")
    session_token = os.environ.get("SESSION_TOKEN", "")
    if not platform_url or not session_id or not session_token:
        return

    # Extract last text_block from broadcaster history
    last_text = ""
    if _broadcaster:
        try:
            for ev in reversed(_broadcaster.full_history()):
                if ev.get("type") == "text_block":
                    last_text = ev.get("content", "")[:500]
                    break
        except Exception:
            pass

    summary = f"Session ended: {reason}."
    if last_text:
        summary += f"\n\nLast agent message:\n{last_text}"

    # Determine whether to call /complete or /failed
    state = _agent_loop.state if _agent_loop else None
    is_complete = state is not None and state.value == "complete"
    endpoint = "complete" if is_complete else "failed"

    try:
        import httpx

        url = f"{platform_url}/api/callbacks/session/{session_id}/{endpoint}"
        headers = {"X-Session-Token": session_token}
        body = {"summary": summary} if endpoint == "complete" else {"reason": summary}
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json=body, headers=headers)
        logger.info("Auto-summary posted to /%s: HTTP %d", endpoint, resp.status_code)
    except Exception:
        logger.exception("Failed to post auto-summary to platform")


async def _post_transcript_to_platform() -> None:
    """POST the transcript to the platform callback endpoint."""
    platform_url = os.environ.get("PLATFORM_CALLBACK_URL", "")
    session_id = os.environ.get("SESSION_ID", "")
    session_token = os.environ.get("SESSION_TOKEN", "")

    if not platform_url or not session_id or not session_token:
        return

    transcript_path = Path("/workspace/transcript.json")
    if not transcript_path.exists():
        return

    try:
        import httpx

        data = json.loads(transcript_path.read_text())
        url = f"{platform_url}/api/callbacks/session/{session_id}/transcript"
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                url,
                json=data,
                headers={"X-Session-Token": session_token},
            )
            if resp.status_code == 200:
                logger.info("Transcript posted to platform (%d events)", len(data.get("events", [])))
            else:
                logger.warning("Transcript POST failed (%d): %s", resp.status_code, resp.text[:200])
    except Exception:
        logger.exception("Failed to post transcript to platform")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _broadcaster, _agent_loop, _budget_tracker, _mcp_bridge

    logging.basicConfig(
        level=logging.INFO,
        format="[sudoo-agent] %(levelname)s %(message)s",
    )

    from sudoo.workspace.agent.context_manager import BudgetTracker, ContextManager
    from sudoo.workspace.agent.events import EventBroadcaster
    from sudoo.workspace.agent.loop import AgentLoop
    from sudoo.workspace.agent.mcp_bridge import MCPBridge, connect_default_mcp_servers
    from sudoo.workspace.agent.prompt import build_initial_prompt, build_system_prompt
    from sudoo.workspace.agent.tools import ToolRegistry

    _broadcaster = EventBroadcaster()
    _budget_tracker = BudgetTracker()

    # Connect MCP servers (non-fatal failures)
    _mcp_bridge = MCPBridge()
    await connect_default_mcp_servers(_mcp_bridge)

    # Connect to the persistent IPython/Odoo shell (shared REPL)
    shared_repl = None
    try:
        from sudoo.workspace.agent.repl import SharedREPL

        shared_repl = SharedREPL()
        await shared_repl.connect()
        logger.info("SharedREPL connected to IPython kernel")
    except Exception:
        logger.warning("SharedREPL not available — repl/delegate tools disabled", exc_info=True)

    # Build tool registry with SharedREPL + delegation support
    tool_registry = ToolRegistry(
        mcp_bridge=_mcp_bridge,
        shared_repl=shared_repl,
        budget_tracker=_budget_tracker,
        broadcaster=_broadcaster,
    )

    # Build system prompt from /workspace/CLAUDE.md
    system_prompt = build_system_prompt()

    # Fetch relevant knowledge from RAG (non-fatal)
    rag_context = await _fetch_rag_context()
    if rag_context:
        system_prompt += f"\n\n{rag_context}"

    # Create agent loop
    _agent_loop = AgentLoop(
        broadcaster=_broadcaster,
        tool_registry=tool_registry,
        budget_tracker=_budget_tracker,
        context_manager=ContextManager(),
        system_prompt=system_prompt,
    )

    # Start usage flush background task
    flush_task = asyncio.create_task(_periodic_flush())

    # Start file watcher
    _start_file_watcher()

    # Auto-start agent from TASK_TYPE + TASK_DESCRIPTION env vars
    initial_prompt = build_initial_prompt()
    loop_task = asyncio.create_task(_agent_loop.run(initial_prompt=initial_prompt))

    # When the agent loop completes (signal_completion/signal_failure called),
    # trigger graceful server shutdown after a short delay so lifespan teardown
    # runs (WIP commit, transcript save, usage flush, etc.).
    import signal as _signal

    def _on_loop_done(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        logger.info("Agent loop completed — initiating server shutdown")
        asyncio.get_event_loop().call_later(2.0, os.kill, os.getpid(), _signal.SIGTERM)

    loop_task.add_done_callback(_on_loop_done)

    # NOTE: Display recording is started by entrypoint.sh (runs under odoo with
    # proper DISPLAY env). We do NOT start it here to avoid double-starting ffmpeg.

    logger.info("sudoo-agent ready on port %d", PORT)

    yield  # ── server running ──

    # ── Graceful shutdown sequence ─────────────────────────────────────────
    loop_task.cancel()
    with suppress(asyncio.CancelledError):
        await loop_task

    flush_task.cancel()

    # 1. Commit any in-progress work before transcript is saved
    shutdown_reason = _get_shutdown_reason()
    await asyncio.to_thread(_commit_wip_if_needed, shutdown_reason)

    # 2. Save transcript to disk and post to platform
    _save_transcript()
    await _post_transcript_to_platform()

    # 3. Auto-post summary if agent never called signal_completion/signal_failure
    await _auto_generate_summary(shutdown_reason)

    # 4. Final usage flush
    if _budget_tracker:
        with suppress(Exception):
            await _budget_tracker.flush_to_platform()

    # 5. Close SharedREPL
    if shared_repl:
        await shared_repl.close()

    # 6. Close MCP connections
    if _mcp_bridge:
        await _mcp_bridge.close()


app = FastAPI(lifespan=lifespan)


# ─── WebSocket ───────────────────────────────────────────────────────────────

SCREENCAST_RELAY_URL = "ws://127.0.0.1:6080"


@app.websocket("/ws")
async def ws_screencast(websocket: WebSocket):
    """Proxy to the screencast relay (port 6080) so the platform proxy can reach it."""
    import websockets

    await websocket.accept()
    try:
        async with websockets.connect(SCREENCAST_RELAY_URL) as relay:

            async def _relay_to_client() -> None:
                async for msg in relay:
                    try:
                        if isinstance(msg, bytes):
                            await websocket.send_bytes(msg)
                        else:
                            await websocket.send_text(msg)
                    except Exception:
                        break

            relay_task = asyncio.create_task(_relay_to_client())
            try:
                while True:
                    try:
                        data = await websocket.receive_text()
                        await relay.send(data)
                    except WebSocketDisconnect:
                        break
                    except Exception:
                        break
            finally:
                relay_task.cancel()
    except Exception as exc:
        logger.debug("Screencast proxy error: %s", exc)


@app.websocket("/ws/agent")
async def ws_agent(websocket: WebSocket):
    token_param = websocket.query_params.get("token")
    auth_header = websocket.headers.get("authorization")
    if not _check_auth(auth_header, token_param):
        await websocket.close(code=4001)
        return

    await websocket.accept()

    if not _broadcaster:
        await websocket.close(code=4002)
        return

    # Replay history to new client
    for msg in _broadcaster.history:
        try:
            await websocket.send_text(msg)
        except Exception:
            return

    # Signal end of history replay so client can distinguish live events
    try:
        await websocket.send_text(json.dumps({"type": "replay_done"}))
    except Exception:
        return

    # Subscribe to future events
    q = await _broadcaster.subscribe()

    async def _receive():
        try:
            while True:
                data = await websocket.receive_text()
                try:
                    msg = json.loads(data)
                    mtype = msg.get("type")
                    if mtype == "prompt" and _agent_loop:
                        await _agent_loop.submit_prompt(msg.get("content", ""))
                    elif mtype == "interrupt" and _agent_loop:
                        _agent_loop.interrupt()
                except json.JSONDecodeError:
                    pass
        except (WebSocketDisconnect, Exception):
            pass

    recv_task = asyncio.create_task(_receive())

    try:
        while True:
            try:
                msg = await asyncio.wait_for(q.get(), timeout=30)
                await websocket.send_text(msg)
            except asyncio.TimeoutError:
                try:
                    await websocket.send_text(json.dumps({"type": "ping"}))
                except Exception:
                    break
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        recv_task.cancel()
        await _broadcaster.unsubscribe(q)


# ─── REST endpoints ──────────────────────────────────────────────────────────


@app.get("/api/health")
async def health():
    return {"status": "ok"}


class PromptBody(BaseModel):
    message: str


@app.post("/api/prompt")
async def post_prompt(
    body: PromptBody,
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    if not _check_auth(authorization, token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="Empty message")
    if _agent_loop:
        await _agent_loop.submit_prompt(body.message)
    return {"status": "sent"}


@app.post("/api/interrupt")
async def post_interrupt(
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    if not _check_auth(authorization, token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    if _agent_loop:
        _agent_loop.interrupt()
    return {"status": "interrupted"}


# Backwards compat alias
@app.post("/api/claude-interrupt")
async def post_claude_interrupt(
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    return await post_interrupt(authorization=authorization, token=token)


class UserPromptBody(BaseModel):
    request_id: str
    question: str
    prompt_type: str = "confirm"
    options: list[str] = []
    default: str = ""


@app.post("/api/user-prompt")
async def post_user_prompt(body: UserPromptBody):
    """Called by MCP workspace_tools.prompt_user() — contract unchanged."""
    from sudoo.workspace.agent.events import UserPromptEvent

    prompt_data = {
        "request_id": body.request_id,
        "question": body.question,
        "prompt_type": body.prompt_type,
        "options": body.options,
        "default": body.default,
        "status": "pending",
        "created_at": time.time(),
    }
    async with _user_prompt_lock:
        _user_prompts[body.request_id] = prompt_data

    if _broadcaster:
        await _broadcaster.broadcast(
            UserPromptEvent(
                id=body.request_id,
                question=body.question,
                prompt_type=body.prompt_type,
                options=body.options,
            )
        )

    return {"status": "ok", "request_id": body.request_id}


@app.get("/api/user-prompt-response")
async def get_user_prompt_response(request_id: str):
    """Polled by MCP workspace_tools.prompt_user() — contract unchanged."""
    async with _user_prompt_lock:
        prompt = _user_prompts.get(request_id)
    if not prompt:
        raise HTTPException(status_code=404, detail="Unknown request_id")
    return {"status": prompt["status"], "response": prompt.get("response", "")}


class UserPromptReplyBody(BaseModel):
    request_id: str
    status: str = "answered"
    response: str = ""


@app.post("/api/user-prompt-reply")
async def post_user_prompt_reply(
    body: UserPromptReplyBody,
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    if not _check_auth(authorization, token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    async with _user_prompt_lock:
        prompt = _user_prompts.get(body.request_id)
        if not prompt:
            raise HTTPException(status_code=404, detail="Unknown request_id")
        prompt["status"] = body.status if body.status in ("answered", "cancelled") else "answered"
        prompt["response"] = body.response
        prompt["answered_at"] = time.time()
    return {"status": "ok"}


class ShutdownBody(BaseModel):
    reason: str = ""


@app.post("/api/shutdown")
async def post_shutdown(
    body: ShutdownBody | None = None,
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    if not _check_auth(authorization, token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    reason = (body.reason if body else None) or _get_shutdown_reason()
    await asyncio.to_thread(_commit_wip_if_needed, reason)
    _save_transcript()
    await _post_transcript_to_platform()
    if _budget_tracker:
        await _budget_tracker.flush_to_platform()
    return {"status": "ok"}


@app.post("/api/internal/terminal")
async def post_internal_terminal():
    """Mark that a terminal signal (signal_completion/signal_failure) was sent.

    Called by MCP workspace_tools before posting to the platform callback,
    so the lifespan's _auto_generate_summary() knows to skip auto-posting.
    """
    global _terminal_signaled
    _terminal_signaled = True
    return {"status": "ok"}


@app.get("/api/files/tree")
async def get_file_tree(
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    if not _check_auth(authorization, token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return build_file_tree(WORKSPACE_DIR)


@app.get("/api/files/content")
async def get_file_content(
    path: str,
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    if not _check_auth(authorization, token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    full_path = (WORKSPACE_DIR / path).resolve()
    if not str(full_path).startswith(str(WORKSPACE_DIR.resolve())):
        raise HTTPException(status_code=403, detail="Path outside workspace")
    if not full_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    if full_path.stat().st_size > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="File too large")
    try:
        content = full_path.read_text(errors="replace")
        return PlainTextResponse(content, headers={"Access-Control-Allow-Origin": "*"})
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/files/watch")
async def watch_file_changes(
    authorization: str | None = Header(None, alias="Authorization"),
    token: str | None = None,
):
    if not _check_auth(authorization, token):
        raise HTTPException(status_code=401, detail="Unauthorized")

    q: Queue = Queue()
    with _file_change_lock:
        _file_change_queues.append(q)

    async def _generate():
        try:
            while True:
                try:
                    event = await asyncio.to_thread(q.get, True, 30)
                    yield f"data: {json.dumps(event)}\n\n"
                except Empty:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            with _file_change_lock:
                if q in _file_change_queues:
                    _file_change_queues.remove(q)

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "Access-Control-Allow-Origin": "*",
        },
    )


@app.get("/api/odoo-health")
async def odoo_health():
    import httpx

    try:
        async with httpx.AsyncClient(timeout=3) as client:
            resp = await client.get("http://127.0.0.1:8069/web/login")
            if resp.status_code < 500:
                return {"status": "ok"}
    except Exception:
        pass
    raise HTTPException(status_code=503, detail="Odoo unavailable")


@app.get("/api/claude-status")
async def claude_status():
    """Legacy status endpoint for backwards compat."""
    state = _agent_loop.state.value if _agent_loop else "idle"
    mapping = {
        "idle": "idle",
        "running": "working",
        "tool_running": "working",
        "waiting_user": "working",
        "complete": "exited",
        "failed": "exited",
        "interrupted": "idle",
        "budget_exceeded": "exited",
    }
    return {"state": mapping.get(state, "idle"), "ts": int(time.time())}


@app.get("/")
@app.get("/index.html")
async def serve_index():
    try:
        html = (UI_DIR / "index.html").read_text()
        meta_tags = []
        if WORKSPACE_TOKEN:
            meta_tags.append(f'<meta name="workspace-token" content="{WORKSPACE_TOKEN}">')
        if meta_tags:
            html = html.replace("</head>", "    " + "\n    ".join(meta_tags) + "\n</head>", 1)
        return HTMLResponse(html)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Not found")


@app.get("/file-explorer.html")
async def serve_file_explorer():
    try:
        content = (UI_DIR / "file-explorer.html").read_bytes()
        return Response(content, media_type="text/html")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Not found")


# Serve static assets (CSS, JS, SVG, fonts) from the UI directory.
# Mounted after explicit routes so /index.html and /file-explorer.html
# (which inject dynamic meta tags) take priority.
if UI_DIR.is_dir():
    app.mount("/", StaticFiles(directory=UI_DIR), name="ui-static")


def main() -> None:
    uvicorn.run(
        "sudoo.workspace.agent.server:app",
        host="0.0.0.0",
        port=PORT,
        log_level="info",
        access_log=False,
    )


if __name__ == "__main__":
    main()
