"""Filesystem tools: read, write, edit, glob, grep, ls."""

from __future__ import annotations

import asyncio
import base64
import logging
import mimetypes
import os
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_PATH = "/workspace/src"
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
TRUNCATE_AT = 50_000  # chars


def _resolve_allowed_path(raw_path: str, *, allow_read_roots: bool = False) -> Path:
    """Resolve ``raw_path`` and enforce workspace confinement when SUDOO_WORKSPACE_ROOT is set.

    In container deployments, set ``SUDOO_WORKSPACE_ROOT=/workspace`` (and optionally
    ``SUDOO_ALLOWED_READ_ROOTS=/workspace,/odoo-source``) so the agent cannot read or
    modify host/container sensitive files like ``/etc/shadow`` or ``/proc/self/environ``.
    When ``SUDOO_WORKSPACE_ROOT`` is unset (local dev/tests), paths pass through normally.
    """
    resolved = Path(raw_path).expanduser().resolve()
    ws_root_env = os.environ.get("SUDOO_WORKSPACE_ROOT", "").strip()
    if not ws_root_env:
        return resolved

    allowed_roots: list[Path] = [Path(ws_root_env).expanduser().resolve()]
    if allow_read_roots:
        extra = os.environ.get("SUDOO_ALLOWED_READ_ROOTS", "/odoo-source")
        for item in extra.split(","):
            item = item.strip()
            if item:
                allowed_roots.append(Path(item).expanduser().resolve())

    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue

    raise PermissionError(
        f"Path '{raw_path}' escapes allowed workspace root(s): {', '.join(str(r) for r in allowed_roots)}"
    )


# Per-file locks to prevent concurrent writes to the same path
_file_locks: dict[str, asyncio.Lock] = {}
_file_locks_lock = asyncio.Lock()


async def _get_file_lock(path: str) -> asyncio.Lock:
    async with _file_locks_lock:
        if path not in _file_locks:
            _file_locks[path] = asyncio.Lock()
        return _file_locks[path]


# ─── Schemas ────────────────────────────────────────────────────────────────

READ_SCHEMA = {
    "name": "read",
    "description": "Read a file. Returns text with line numbers. Images are returned as base64 data URI.",
    "input_schema": {
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": "Absolute path to the file."},
            "offset": {"type": "integer", "description": "Line offset (1-based) to start reading from."},
            "limit": {"type": "integer", "description": "Maximum number of lines to return."},
        },
        "required": ["file_path"],
    },
}

WRITE_SCHEMA = {
    "name": "write",
    "description": "Write content to a file (creates parent directories as needed).",
    "input_schema": {
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": "Absolute path to the file."},
            "content": {"type": "string", "description": "Content to write."},
        },
        "required": ["file_path", "content"],
    },
}

EDIT_SCHEMA = {
    "name": "edit",
    "description": (
        "Replace old_string with new_string in a file. "
        "Fails if old_string is not found or is not unique (unless replace_all=True)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": "Absolute path to the file."},
            "old_string": {"type": "string", "description": "Exact string to replace."},
            "new_string": {"type": "string", "description": "Replacement string."},
            "replace_all": {"type": "boolean", "description": "Replace all occurrences (default false)."},
        },
        "required": ["file_path", "old_string", "new_string"],
    },
}

GLOB_SCHEMA = {
    "name": "glob",
    "description": "Find files matching a glob pattern, sorted by modification time (most recent first).",
    "input_schema": {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Glob pattern (e.g. '**/*.py')."},
            "path": {"type": "string", "description": "Base directory (default /workspace/src)."},
        },
        "required": ["pattern"],
    },
}

GREP_SCHEMA = {
    "name": "grep",
    "description": "Search file contents using ripgrep. Returns matching files or lines.",
    "input_schema": {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Regex pattern to search for."},
            "path": {"type": "string", "description": "File or directory to search."},
            "glob": {"type": "string", "description": "File glob filter (e.g. '*.py')."},
            "output_mode": {
                "type": "string",
                "enum": ["files_with_matches", "content", "count"],
                "description": "Output mode (default: files_with_matches).",
            },
            "context": {"type": "integer", "description": "Lines of context around matches (for content mode)."},
            "case_insensitive": {"type": "boolean", "description": "Case-insensitive search."},
        },
        "required": ["pattern"],
    },
}

LS_SCHEMA = {
    "name": "ls",
    "description": "List directory contents.",
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Directory path (default /workspace/src)."},
        },
    },
}


# ─── Implementations ─────────────────────────────────────────────────────────


async def read_file(file_path: str, offset: int | None = None, limit: int | None = None, **_: object) -> str:
    def _read() -> str:
        p = _resolve_allowed_path(file_path, allow_read_roots=True)
        if not p.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        # Handle images
        mime, _ = mimetypes.guess_type(file_path)
        if mime and mime.startswith("image/"):
            data = p.read_bytes()
            b64 = base64.b64encode(data).decode()
            return f"data:{mime};base64,{b64}"

        if p.stat().st_size > MAX_FILE_SIZE:
            raise ValueError(f"File too large (>{MAX_FILE_SIZE // 1024}KB): {file_path}")

        lines = p.read_text(errors="replace").splitlines()
        total = len(lines)

        start = max(0, (offset - 1) if offset else 0)
        end = min(total, start + limit) if limit else total
        selected = lines[start:end]

        numbered = [f"{i}\t{line}" for i, line in enumerate(selected, start=start + 1)]
        return "\n".join(numbered)

    return await asyncio.to_thread(_read)


async def write_file(file_path: str, content: str, **_: object) -> str:
    resolved_p = _resolve_allowed_path(file_path, allow_read_roots=False)
    lock = await _get_file_lock(str(resolved_p))
    async with lock:

        def _write() -> str:
            resolved_p.parent.mkdir(parents=True, exist_ok=True)
            resolved_p.write_text(content)
            lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
            return f"Written {lines} lines to {file_path}"

        return await asyncio.to_thread(_write)


async def edit_file(file_path: str, old_string: str, new_string: str, replace_all: bool = False, **_: object) -> str:
    resolved_p = _resolve_allowed_path(file_path, allow_read_roots=False)
    lock = await _get_file_lock(str(resolved_p))
    async with lock:

        def _edit() -> str:
            if not resolved_p.exists():
                raise FileNotFoundError(f"File not found: {file_path}")
            content = resolved_p.read_text(errors="replace")

            count = content.count(old_string)
            if count == 0:
                raise ValueError(f"old_string not found in {file_path}")
            if count > 1 and not replace_all:
                raise ValueError(
                    f"old_string appears {count} times in {file_path}. "
                    "Use replace_all=True to replace all occurrences, or provide more context."
                )

            new_content = content.replace(old_string, new_string)
            resolved_p.write_text(new_content)
            replaced = count if replace_all else 1
            return f"Replaced {replaced} occurrence(s) in {file_path}"

        return await asyncio.to_thread(_edit)


async def glob_files(pattern: str, path: str = DEFAULT_PATH, **_: object) -> str:
    def _glob() -> str:
        base = _resolve_allowed_path(path, allow_read_roots=True)
        matches = list(base.glob(pattern))
        matches.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        if not matches:
            return f"No files matching '{pattern}' in {path}"
        lines = [str(m) for m in matches[:500]]
        result = "\n".join(lines)
        if len(matches) > 500:
            result += f"\n... ({len(matches) - 500} more results truncated)"
        return result

    return await asyncio.to_thread(_glob)


async def grep_files(
    pattern: str,
    path: str | None = None,
    glob: str | None = None,
    output_mode: str = "files_with_matches",
    context: int = 0,
    case_insensitive: bool = False,
    **_: object,
) -> str:
    search_path = str(_resolve_allowed_path(path or DEFAULT_PATH, allow_read_roots=True))

    cmd = ["rg"]
    if case_insensitive:
        cmd.append("-i")

    if output_mode == "files_with_matches":
        cmd.append("-l")
    elif output_mode == "count":
        cmd.append("--count")
    else:  # content
        cmd.append("-n")
        if context > 0:
            cmd.extend(["-C", str(context)])

    if glob:
        cmd.extend(["--glob", glob])

    cmd.extend(["--", pattern, search_path])

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        output = stdout.decode("utf-8", errors="replace")

        if len(output) > TRUNCATE_AT:
            output = output[:TRUNCATE_AT] + "\n... (output truncated)"

        if not output.strip():
            if proc.returncode == 1:
                return "No matches found."
            return stderr.decode("utf-8", errors="replace") or "No matches found."
        return output
    except asyncio.TimeoutError:
        return "grep timed out after 30s"
    except FileNotFoundError:
        return await _grep_fallback(pattern, search_path, output_mode, case_insensitive)


async def _grep_fallback(pattern: str, path: str, output_mode: str, case_insensitive: bool) -> str:
    flags = ["-r"]
    if case_insensitive:
        flags.append("-i")
    if output_mode == "files_with_matches":
        flags.append("-l")
    elif output_mode == "count":
        flags.append("-c")
    else:
        flags.append("-n")

    cmd = ["grep"] + flags + ["--", pattern, path]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        return stdout.decode("utf-8", errors="replace")[:TRUNCATE_AT]
    except Exception as exc:
        return f"grep error: {exc}"


async def ls_dir(path: str = DEFAULT_PATH, **_: object) -> str:
    def _ls() -> str:
        p = _resolve_allowed_path(path, allow_read_roots=True)
        if not p.exists():
            raise FileNotFoundError(f"Path not found: {path}")
        if p.is_file():
            return str(p)
        items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        lines = []
        for item in items:
            suffix = "/" if item.is_dir() else ""
            lines.append(f"{item.name}{suffix}")
        return "\n".join(lines) if lines else "(empty directory)"

    return await asyncio.to_thread(_ls)
