"""Bash tool: execute shell commands inside the workspace container."""

from __future__ import annotations

import asyncio
import contextlib
import logging

logger = logging.getLogger(__name__)

DEFAULT_WORKING_DIR = "/workspace/src"
MAX_TIMEOUT = 600  # hard cap in seconds
TRUNCATE_AT = 50_000  # chars
HEAD_CHARS = 1_000

BASH_SCHEMA = {
    "name": "bash",
    "description": (
        "Run a bash command in the workspace container. "
        "stdout and stderr are combined. Output is truncated at 50,000 chars. "
        "Default working dir is /workspace/src. Hard timeout cap: 600s."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "The shell command to execute."},
            "timeout": {"type": "number", "description": "Timeout in seconds (default 120, max 600)."},
            "working_dir": {"type": "string", "description": "Working directory (default /workspace/src)."},
        },
        "required": ["command"],
    },
}


async def bash(
    command: str,
    timeout: float = 120,
    working_dir: str = DEFAULT_WORKING_DIR,
    **_: object,
) -> str:
    timeout = min(float(timeout), MAX_TIMEOUT)

    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=working_dir,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            return f"[TIMEOUT after {timeout}s]\n(partial output not available)"

        output = stdout.decode("utf-8", errors="replace")
        rc = proc.returncode

        if len(output) > TRUNCATE_AT:
            head = output[:HEAD_CHARS]
            tail = output[-(TRUNCATE_AT - HEAD_CHARS) :]
            output = head + f"\n\n[... {len(output) - TRUNCATE_AT} chars truncated ...]\n\n" + tail

        if rc != 0:
            return f"Exit code {rc}\n{output}"
        return output

    except Exception as exc:
        logger.exception("bash tool error")
        return f"Error executing command: {exc}"
