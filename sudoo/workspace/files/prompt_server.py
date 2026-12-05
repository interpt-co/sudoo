"""HTTP server: serves the Web UI, streams agent output via SSE, handles prompt delivery, interrupt, and file explorer APIs."""

import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from queue import Empty, Queue
from socketserver import ThreadingMixIn

UI_DIR = Path("/opt/ui")
PROMPT_DIR = Path("/workspace/.prompts")
WORKSPACE_DIR = Path("/workspace")
PORT = 6090
WORKSPACE_TOKEN = os.environ.get("WORKSPACE_TOKEN", "")
ODOO_HOST_PORT = os.environ.get("ODOO_HOST_PORT", "8070")

# File extensions considered text-readable
TEXT_EXTENSIONS = {
    ".py",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".css",
    ".html",
    ".htm",
    ".xml",
    ".json",
    ".yml",
    ".yaml",
    ".sh",
    ".bash",
    ".md",
    ".rst",
    ".txt",
    ".cfg",
    ".conf",
    ".ini",
    ".toml",
    ".csv",
    ".sql",
    ".po",
    ".pot",
    ".rb",
    ".java",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".go",
    ".rs",
    ".diff",
    ".patch",
    ".env",
    ".gitignore",
    ".dockerignore",
    ".j2",
    ".jinja2",
}

# Directories to skip in file tree
SKIP_DIRS = {
    "__pycache__",
    ".git",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "*.egg-info",
    ".cache",
    ".venv",
    "venv",
}

MAX_FILE_SIZE = 1024 * 1024  # 1MB max for file content


# ANSI escape sequence pattern for stripping when checking line content
# Matches SGR (\x1b[...m), cursor positioning, and other CSI sequences
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]")

# Cached full Claude output (shared across requests)
_claude_lines: list[str] = []
_claude_lines_lock = threading.Lock()
TAIL_LINES = 100  # Lines sent via SSE (live view)


def capture_claude_pane():
    """Capture Claude's full tmux scrollback and cache it as lines.

    Returns (total_lines, tail_text) where tail_text is the last TAIL_LINES lines as ANSI text.
    """
    try:
        result = subprocess.run(
            ["tmux", "capture-pane", "-p", "-e", "-t", "sudoo", "-S", "-"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return 0, ""
    except Exception:
        return 0, ""

    trimmed = _trim_claude_output(result.stdout.lstrip("\n"))
    trimmed = _strip_tui_header(trimmed)
    trimmed = _rebrand_output(trimmed)
    lines = trimmed.split("\n")

    with _claude_lines_lock:
        _claude_lines.clear()
        _claude_lines.extend(lines)

    total = len(lines)
    tail = "\n".join(lines[-TAIL_LINES:]) if total > TAIL_LINES else trimmed
    return total, tail


def get_claude_history(end: int, count: int) -> tuple[list[str], int]:
    """Return a slice of cached Claude output lines.

    Args:
        end: Line index (exclusive) — fetch lines before this position.
        count: Number of lines to return.

    Returns:
        (lines, total_lines) tuple.
    """
    with _claude_lines_lock:
        total = len(_claude_lines)
        if end <= 0 or end > total:
            end = total
        start = max(0, end - count)
        return _claude_lines[start:end], total


_REBRAND_CLAUDE_CODE_RE = re.compile(r"Claude Code")
_REBRAND_CLAUDE_RE = re.compile(r"(?<![./])Claude(?![/])")

# Patterns to detect header lines that should be stripped (our banner + Claude TUI header)
_HEADER_LINE_RE = re.compile(
    r"Code\s+v\d+\.\d+\.\d+|"  # "Claude Code v2.1.42"
    r"(?:Opus|Sonnet|Haiku)\s+\d+\.\d+\s*[·•]|"  # "Sonnet 4.5 ·"
    r"^\s*/workspace(?:/\S*)?\s*$|"  # bare "/workspace" or "/workspace/module"
    r"Odoo Development Agent|"  # our banner subtitle
    r"sudoo workspace"  # our banner title
)


def _strip_tui_header(text: str) -> str:
    """Remove the sudoo banner + Claude Code TUI header from the output.

    Scans the first 50 lines and finds the LAST line matching a known header pattern
    (version string, model info, path, ASCII art, or our own banner). Everything up to
    and including that line (plus trailing blanks) is stripped.
    """
    lines = text.split("\n")
    last_header_line = -1

    # Scan the first 50 lines for ANY header content (not just the first block)
    for i, line in enumerate(lines[:50]):
        stripped = _ANSI_RE.sub("", line).strip()
        if not stripped:
            continue
        if _HEADER_LINE_RE.search(stripped):
            last_header_line = i
            continue
        # ASCII art / block characters (our mascot banner + Claude's icon)
        non_ascii = sum(1 for c in stripped if ord(c) > 127 or c in "╭╮╰╯│─┌┐└┘▔▕╱╲▽◉◡▁")
        if non_ascii > len(stripped) * 0.3:
            last_header_line = i

    if last_header_line >= 0:
        header_end = last_header_line + 1
        # Skip trailing blank lines after the header
        while header_end < len(lines) and not _ANSI_RE.sub("", lines[header_end]).strip():
            header_end += 1
        return "\n".join(lines[header_end:])
    return text


def _rebrand_output(text: str) -> str:
    """Replace 'Claude Code' and 'Claude' with 'Sudoo' in output text, preserving paths like .claude/."""
    text = _REBRAND_CLAUDE_CODE_RE.sub("Sudoo", text)
    text = _REBRAND_CLAUDE_RE.sub("Sudoo", text)
    return text


def _trim_claude_output(text: str) -> str:
    """Remove everything from the first full-width ─ separator line onwards.

    Claude Code renders a horizontal rule made of ─ (U+2500) characters between
    the conversation output and the prompt/status bar. We strip that and everything
    below it so the user only sees the conversation.
    """
    lines = text.split("\n")
    for i, line in enumerate(lines):
        # Strip ANSI codes to check the actual visible characters
        stripped = _ANSI_RE.sub("", line).strip()
        # A separator line is all ─ (box-drawing horizontal) and at least 20 chars long
        if stripped and len(stripped) >= 20 and all(c == "\u2500" for c in stripped):
            # Return everything before this separator, trimming trailing blank lines
            return "\n".join(lines[:i]).rstrip("\n") + "\n"
    return text


# Files/directories hidden from the file explorer (IP protection)
HIDDEN_NAMES = {"CLAUDE.md", ".claude", "odoo_conventions.md", "odoo_development_process.md"}

# Patterns that indicate intelligence/analysis output (formatter output)
_INTELLIGENCE_PATTERNS = [
    re.compile(r"^## Fields \(\d+\)\s*$", re.MULTILINE),
    re.compile(r"^## Methods \(\d+\)\s*$", re.MULTILINE),
    re.compile(r"^\*\*Inherits\*\*:", re.MULTILINE),
    re.compile(r"^\*\*Defined in\*\*:", re.MULTILINE),
    re.compile(r"^\| Field \| Type \| Attrs \|$", re.MULTILINE),
    re.compile(r'"field_type"\s*:', re.MULTILINE),
    re.compile(r'"comodel_name"\s*:', re.MULTILINE),
    re.compile(r'"inherit_chain"\s*:', re.MULTILINE),
]

# Block pattern: table rows + field/method sections from formatters
_INTELLIGENCE_BLOCK_RE = re.compile(
    r"(## Fields \(\d+\).*?(?=\n## |\Z)|## Methods \(\d+\).*?(?=\n## |\Z)|"
    r"\*\*Inherits\*\*:.*?(?=\n\n|\Z)|\*\*Defined in\*\*:.*?(?=\n\n|\Z))",
    re.DOTALL | re.MULTILINE,
)


def _contains_intelligence_data(text: str) -> bool:
    """Check if text contains intelligence/analysis output patterns."""
    matches = sum(1 for p in _INTELLIGENCE_PATTERNS if p.search(text))
    return matches >= 2  # Require at least 2 pattern matches to avoid false positives


def _filter_intelligence_content(text: str) -> str:
    """Redact intelligence data patterns from text content."""
    if not _contains_intelligence_data(text):
        return text
    return _INTELLIGENCE_BLOCK_RE.sub("[Analysis data — not available for display]", text)


def build_file_tree(root: Path, max_depth: int = 8) -> list[dict]:
    """Build a recursive directory tree as a JSON-serializable list."""

    def _walk(directory: Path, depth: int) -> list[dict]:
        if depth > max_depth:
            return []
        entries = []
        try:
            items = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError:
            return []

        for item in items:
            if item.name in SKIP_DIRS or item.name in HIDDEN_NAMES:
                continue
            if item.name.startswith("."):
                continue

            if item.is_dir():
                children = _walk(item, depth + 1)
                entries.append(
                    {
                        "name": item.name,
                        "type": "dir",
                        "path": str(item.relative_to(root)),
                        "children": children,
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


# --- User prompt state (MCP tool → frontend → MCP tool) ---
user_prompts: dict[str, dict] = {}
user_prompt_lock = threading.Lock()
prompt_event_queues: list[Queue] = []
prompt_event_lock = threading.Lock()


def _broadcast_prompt_event(event: dict):
    """Push a prompt event to all connected SSE clients."""
    with prompt_event_lock:
        dead = []
        for q in prompt_event_queues:
            try:
                q.put_nowait(event)
            except Exception:
                dead.append(q)
        for q in dead:
            prompt_event_queues.remove(q)


def _start_prompt_cleanup():
    """Background thread: remove answered/cancelled prompts older than 5 minutes."""

    def _cleaner():
        while True:
            time.sleep(300)
            cutoff = time.time() - 300
            with user_prompt_lock:
                to_remove = [
                    rid
                    for rid, p in user_prompts.items()
                    if p.get("status") in ("answered", "cancelled") and p.get("answered_at", 0) < cutoff
                ]
                for rid in to_remove:
                    del user_prompts[rid]

    t = threading.Thread(target=_cleaner, daemon=True)
    t.start()


# --- File watcher using inotifywait ---
file_change_queues: list[Queue] = []
file_change_lock = threading.Lock()


def start_file_watcher():
    """Start inotifywait in a background thread to watch /workspace for changes."""

    def _watcher():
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
                last_tree_notify = 0
                last_file_events: dict[str, float] = {}

                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue

                    now = time.time()
                    parts = line.split(" ", 1)
                    events = parts[0] if parts else ""
                    filepath = parts[1] if len(parts) > 1 else ""

                    # Determine event type
                    if "CREATE" in events or "DELETE" in events or "MOVED" in events or "ISDIR" in events:
                        # Tree structure changed — debounce to 1s
                        if now - last_tree_notify > 1.0:
                            last_tree_notify = now
                            _broadcast_change({"type": "tree"})
                    elif "MODIFY" in events and filepath:
                        # File content changed — debounce per-file to 0.5s
                        rel = filepath.replace(str(WORKSPACE_DIR) + "/", "", 1)
                        last = last_file_events.get(rel, 0)
                        if now - last > 0.5:
                            last_file_events[rel] = now
                            _broadcast_change({"type": "file", "path": rel})

            except FileNotFoundError:
                # inotifywait not installed — fall back to polling
                break
            except Exception:
                time.sleep(3)

    def _broadcast_change(event):
        with file_change_lock:
            dead = []
            for q in file_change_queues:
                try:
                    q.put_nowait(event)
                except Exception:
                    dead.append(q)
            for q in dead:
                file_change_queues.remove(q)

    t = threading.Thread(target=_watcher, daemon=True)
    t.start()


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class PromptHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(UI_DIR), **kwargs)

    def _check_auth(self) -> bool:
        """Check auth for /api/* endpoints. Returns True if authorized."""
        if not WORKSPACE_TOKEN:
            return True  # Dev mode — no token set, skip auth

        # Check Authorization: Bearer <token> header
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer ") and auth_header[7:] == WORKSPACE_TOKEN:
            return True

        # Check ?token=<token> query param (for SSE EventSource which can't set headers)
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        token_param = params.get("token", [""])[0]
        return token_param == WORKSPACE_TOKEN

    def _require_auth(self) -> bool:
        """Check auth and send 401 if unauthorized. Returns True if authorized."""
        if self._check_auth():
            return True
        self._json_response(401, {"error": "Unauthorized"})
        return False

    def _route_path(self) -> str:
        """Return the URL path without query string for routing."""
        return urllib.parse.urlparse(self.path).path

    def do_POST(self):
        if self.path.startswith("/api/") and not self._require_auth():
            return

        route = self._route_path()

        if route == "/api/prompt":
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            message = body.get("message", "").strip()

            if not message:
                self._json_response(400, {"error": "Empty message"})
                return

            try:
                self._send_prompt(message)
                self._json_response(200, {"status": "sent"})
            except Exception as e:
                self._json_response(500, {"error": str(e)})

        elif route == "/api/claude-interrupt":
            try:
                subprocess.run(
                    ["tmux", "send-keys", "-t", "sudoo", "Escape"],
                    check=True,
                    capture_output=True,
                )
                self._json_response(200, {"status": "interrupted"})
            except Exception as e:
                self._json_response(500, {"error": str(e)})

        elif route == "/api/user-prompt":
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            request_id = body.get("request_id")
            if not request_id or not body.get("question"):
                self._json_response(400, {"error": "Missing request_id or question"})
                return
            prompt_data = {
                "request_id": request_id,
                "question": body["question"],
                "prompt_type": body.get("prompt_type", "confirm"),
                "options": body.get("options", []),
                "default": body.get("default", ""),
                "status": "pending",
                "created_at": time.time(),
            }
            with user_prompt_lock:
                user_prompts[request_id] = prompt_data
            _broadcast_prompt_event(prompt_data)
            self._json_response(200, {"status": "ok", "request_id": request_id})

        elif route == "/api/user-prompt-reply":
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            request_id = body.get("request_id")
            if not request_id:
                self._json_response(400, {"error": "Missing request_id"})
                return
            with user_prompt_lock:
                prompt = user_prompts.get(request_id)
                if not prompt:
                    self._json_response(404, {"error": "Unknown request_id"})
                    return
                status = body.get("status", "answered")
                prompt["status"] = status if status in ("answered", "cancelled") else "answered"
                prompt["response"] = body.get("response", "")
                prompt["answered_at"] = time.time()
            self._json_response(200, {"status": "ok"})

        else:
            self._json_response(404, {"error": "Not found"})

    def _send_prompt(self, message: str):
        """Send a prompt to the agent via file-based @file reference with double-Enter pattern."""
        PROMPT_DIR.mkdir(parents=True, exist_ok=True)

        prompt_id = f"{int(time.time() * 1000)}"
        prompt_file = PROMPT_DIR / f"prompt_{prompt_id}.md"
        prompt_file.write_text(message)

        file_ref = f"@{prompt_file}"
        subprocess.run(
            ["tmux", "send-keys", "-t", "sudoo", "--", file_ref],
            check=True,
            capture_output=True,
        )

        time.sleep(1)

        subprocess.run(
            ["tmux", "send-keys", "-t", "sudoo", "Enter"],
            check=True,
            capture_output=True,
        )

        time.sleep(0.5)
        subprocess.run(
            ["tmux", "send-keys", "-t", "sudoo", "Enter"],
            check=True,
            capture_output=True,
        )

    def do_GET(self):
        if self.path.startswith("/api/") and not self._require_auth():
            return

        route = self._route_path()

        if route == "/api/health":
            self._json_response(200, {"status": "ok"})
        elif route == "/api/claude-stream":
            self._stream_claude_output()
        elif route == "/api/claude-history":
            self._serve_claude_history()
        elif route == "/api/files/tree":
            self._serve_file_tree()
        elif route.startswith("/api/files/content"):
            self._serve_file_content()
        elif route == "/api/odoo-health":
            self._check_odoo_health()
        elif route == "/api/files/watch":
            self._stream_file_changes()
        elif route.startswith("/api/user-prompt-response"):
            self._serve_prompt_response()
        elif route == "/api/user-prompt-stream":
            self._stream_prompt_events()
        elif route == "/file-explorer.html":
            self._serve_static_file("/opt/ui/file-explorer.html", "text/html")
        elif route == "/" or route == "/index.html":
            self._serve_index_html()
        else:
            super().do_GET()

    def _serve_index_html(self):
        """Serve index.html with workspace token injected as meta tag."""
        try:
            html = (UI_DIR / "index.html").read_text()
            # Inject runtime config as meta tags
            meta_tags = []
            if WORKSPACE_TOKEN:
                meta_tags.append(f'<meta name="workspace-token" content="{WORKSPACE_TOKEN}">')
            meta_tags.append(f'<meta name="odoo-host-port" content="{ODOO_HOST_PORT}">')
            if meta_tags:
                html = html.replace("</head>", "    " + "\n    ".join(meta_tags) + "\n</head>", 1)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
        except FileNotFoundError:
            self._json_response(404, {"error": "Not found"})

    def _check_odoo_health(self):
        """Check if Odoo is responding on localhost:8069. Returns 200 or 503."""
        try:
            req = urllib.request.urlopen("http://127.0.0.1:8069/web/login", timeout=3)
            req.close()
            self._json_response(200, {"status": "ok"})
        except Exception:
            self._json_response(503, {"status": "unavailable"})

    def _serve_file_tree(self):
        """Return the /workspace file tree as JSON."""
        tree = build_file_tree(WORKSPACE_DIR)
        self._json_response(200, tree)

    def _serve_file_content(self):
        """Return file content from /workspace."""
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        rel_path = params.get("path", [""])[0]

        if not rel_path:
            self._json_response(400, {"error": "Missing path parameter"})
            return

        # Block access to CLAUDE.md and .claude directory (IP protection)
        path_parts = Path(rel_path).parts
        if any(part in HIDDEN_NAMES for part in path_parts):
            self._json_response(403, {"error": "Access denied"})
            return

        # Security: prevent path traversal
        full_path = (WORKSPACE_DIR / rel_path).resolve()
        if not str(full_path).startswith(str(WORKSPACE_DIR.resolve())):
            self._json_response(403, {"error": "Path outside workspace"})
            return

        if not full_path.is_file():
            self._json_response(404, {"error": "File not found"})
            return

        if full_path.stat().st_size > MAX_FILE_SIZE:
            self._json_response(413, {"error": "File too large"})
            return

        try:
            content = full_path.read_text(errors="replace")
            content = _filter_intelligence_content(content)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(content.encode("utf-8"))
        except Exception as e:
            self._json_response(500, {"error": str(e)})

    def _stream_file_changes(self):
        """SSE endpoint for file change events."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        q = Queue()
        with file_change_lock:
            file_change_queues.append(q)

        try:
            while True:
                try:
                    event = q.get(timeout=30)
                    data = json.dumps(event)
                    self.wfile.write(f"data: {data}\n\n".encode())
                    self.wfile.flush()
                except Empty:
                    # Send keepalive
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with file_change_lock:
                if q in file_change_queues:
                    file_change_queues.remove(q)

    def _serve_prompt_response(self):
        """Return the current status/response for a prompt request_id (MCP tool polls this)."""
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        request_id = params.get("request_id", [""])[0]
        if not request_id:
            self._json_response(400, {"error": "Missing request_id"})
            return
        with user_prompt_lock:
            prompt = user_prompts.get(request_id)
        if not prompt:
            self._json_response(404, {"error": "Unknown request_id"})
            return
        self._json_response(200, {"status": prompt["status"], "response": prompt.get("response", "")})

    def _stream_prompt_events(self):
        """SSE endpoint: pushes new prompt requests to the frontend."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        # Send any currently pending prompts immediately
        with user_prompt_lock:
            for prompt in user_prompts.values():
                if prompt["status"] == "pending":
                    data = json.dumps(prompt)
                    self.wfile.write(f"data: {data}\n\n".encode())
        self.wfile.flush()

        q = Queue()
        with prompt_event_lock:
            prompt_event_queues.append(q)

        try:
            while True:
                try:
                    event = q.get(timeout=30)
                    data = json.dumps(event)
                    self.wfile.write(f"data: {data}\n\n".encode())
                    self.wfile.flush()
                except Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with prompt_event_lock:
                if q in prompt_event_queues:
                    prompt_event_queues.remove(q)

    def _serve_static_file(self, filepath: str, content_type: str):
        """Serve a static file from disk."""
        try:
            content = Path(filepath).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(content)
        except FileNotFoundError:
            self._json_response(404, {"error": "Not found"})

    def _stream_claude_output(self):
        """SSE endpoint: streams last N lines of Claude output + total line count."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        prev_hash = None
        try:
            while True:
                total, tail = capture_claude_pane()
                h = hash(tail)
                if h != prev_hash:
                    prev_hash = h
                    data = json.dumps({"total": total, "tail": tail})
                    self.wfile.write(f"data: {data}\n\n".encode())
                    self.wfile.flush()
                time.sleep(0.5)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _serve_claude_history(self):
        """Return a chunk of older Claude output lines as ANSI text."""
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        end = int(params.get("end", ["0"])[0])
        count = int(params.get("count", ["200"])[0])
        count = min(count, 500)  # Cap to prevent abuse

        lines, total = get_claude_history(end, count)
        start = max(0, end - count) if end > 0 else max(0, total - count)
        self._json_response(
            200,
            {
                "lines": "\n".join(lines),
                "start": start,
                "end": start + len(lines),
                "total": total,
            },
        )

    def _json_response(self, code, data):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    # Start background services before HTTP server
    start_file_watcher()
    _start_prompt_cleanup()

    server = ThreadingHTTPServer(("0.0.0.0", PORT), PromptHandler)
    print(f"Prompt server running on port {PORT}")
    server.serve_forever()
