"""SharedREPL: async wrapper around the persistent IPython kernel.

All agent instances (main + sub-agents) share one SharedREPL instance.
Execution is serialized with an asyncio.Lock to prevent interleaving.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

MAX_STDOUT_CHARS = 3000
MAX_PREVIEW_CHARS = 200
CONNECT_RETRIES = 5
CONNECT_RETRY_DELAY = 2.0  # seconds

# Variables filtered from the inspection output — Odoo internals and kernel builtins
_FILTERED_VARS = frozenset(
    {
        "env",
        "cr",
        "self",
        "In",
        "Out",
        "get_ipython",
        "exit",
        "quit",
        "snapshots",
        "kb",
        "skills",
        "model_info",
        "count",
        "sample",
        "sql",
        "installed_modules",
        "field_info",
        "method_source",
        "list_methods",
        "embed_kernel",
    }
)

# Code injected after each user execution to collect variable metadata.
# Built via concatenation to avoid str.format() confusion with Python braces.
_INSPECT_CODE = (
    "import json as _json\n"
    "_vars = {}\n"
    "for _name, _val in list(globals().items()):\n"
    "    if _name.startswith('_') or _name in " + repr(set(_FILTERED_VARS)) + ":\n"
    "        continue\n"
    "    try:\n"
    "        _t = type(_val).__name__\n"
    "        _s = str(len(_val)) if hasattr(_val, '__len__') else 'N/A'\n"
    "        _p = repr(_val)[:200]\n"
    "        _vars[_name] = {'type': _t, 'size': _s, 'preview': _p}\n"
    "    except Exception:\n"
    "        pass\n"
    "print('__VARS__' + _json.dumps(_vars) + '__END_VARS__')\n"
)

_VARS_START = "__VARS__"
_VARS_END = "__END_VARS__"


@dataclass
class VariableMetadata:
    """Metadata for a single variable in the REPL namespace."""

    name: str
    type_name: str
    size: str  # len() result as string, or "N/A"
    preview: str  # repr() truncated to MAX_PREVIEW_CHARS


@dataclass
class REPLResult:
    """Result of a REPL code execution."""

    stdout: str  # Truncated to MAX_STDOUT_CHARS
    stderr: str  # Truncated to MAX_STDOUT_CHARS
    error: str | None  # Exception traceback if any, else None
    variables: list[VariableMetadata]  # Current namespace state post-execution
    truncated: bool  # Whether stdout was truncated


class SharedREPL:
    """Async wrapper around the persistent IPython kernel.

    All agent instances (main + sub-agents) share one SharedREPL instance.
    Execution is serialized with an asyncio.Lock to prevent interleaving.
    Connects to the kernel JSON connection file written by the shell service.
    """

    def __init__(self, connection_file: str = "/tmp/sudoo-shell-kernel.json") -> None:
        self._connection_file = connection_file
        self._client: object | None = None  # jupyter_client.AsyncKernelClient
        self._lock = asyncio.Lock()
        self._connected = False

    @property
    def connected(self) -> bool:
        """True if the kernel client is connected and ready."""
        return self._connected

    async def connect(self) -> None:
        """Connect to the IPython kernel. Retries up to CONNECT_RETRIES times.

        Raises RuntimeError if unable to connect after all retries.
        """
        import jupyter_client

        last_exc: Exception | None = None
        for attempt in range(1, CONNECT_RETRIES + 1):
            try:
                client = jupyter_client.AsyncKernelClient()
                client.load_connection_file(self._connection_file)
                client.start_channels()
                # Wait for kernel to be ready (sends a kernel_info_request)
                await asyncio.wait_for(client.wait_for_ready(), timeout=10.0)
                self._client = client
                self._connected = True
                logger.info("SharedREPL connected to kernel at %s", self._connection_file)
                return
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "SharedREPL connect attempt %d/%d failed: %s",
                    attempt,
                    CONNECT_RETRIES,
                    exc,
                )
                if attempt < CONNECT_RETRIES:
                    await asyncio.sleep(CONNECT_RETRY_DELAY)

        raise RuntimeError(
            f"Failed to connect to IPython kernel at {self._connection_file} "
            f"after {CONNECT_RETRIES} attempts: {last_exc}"
        )

    async def execute(self, code: str, timeout: float = 30.0) -> REPLResult:
        """Execute code in the shared REPL. Returns a structured REPLResult.

        Execution is serialized: only one execution runs at a time across all
        agents sharing this instance. Variable inspection runs after the user
        code to capture the current namespace state.
        """
        if not self._connected or self._client is None:
            return REPLResult(
                stdout="",
                stderr="",
                error="REPL not connected. Call connect() first.",
                variables=[],
                truncated=False,
            )

        async with self._lock:
            return await self._execute_locked(code, timeout)

    async def _execute_locked(self, code: str, timeout: float) -> REPLResult:
        """Internal: execute code with lock already held."""
        client = self._client

        # ── Execute user code ────────────────────────────────────────────────
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        error_text: str | None = None

        try:
            msg_id = client.execute(code)
            stdout_parts, stderr_parts, error_text = await self._collect_output(client, msg_id, timeout)
        except asyncio.TimeoutError:
            return REPLResult(
                stdout="".join(stdout_parts),
                stderr="".join(stderr_parts),
                error=f"Execution timed out after {timeout}s",
                variables=[],
                truncated=False,
            )
        except Exception as exc:
            logger.exception("REPL execute error")
            return REPLResult(
                stdout="",
                stderr="",
                error=f"REPL execute error: {exc}",
                variables=[],
                truncated=False,
            )

        # ── Inspect variables ────────────────────────────────────────────────
        variables: list[VariableMetadata] = []
        try:
            inspect_msg_id = client.execute(_INSPECT_CODE)
            inspect_stdout, _, _ = await self._collect_output(client, inspect_msg_id, timeout=10.0)
            variables = _parse_variables("".join(inspect_stdout))
        except Exception:
            logger.debug("Variable inspection failed", exc_info=True)

        # ── Truncate and return ──────────────────────────────────────────────
        raw_stdout = "".join(stdout_parts)
        raw_stderr = "".join(stderr_parts)

        truncated = len(raw_stdout) > MAX_STDOUT_CHARS
        final_stdout = raw_stdout[:MAX_STDOUT_CHARS] if truncated else raw_stdout
        final_stderr = raw_stderr[:MAX_STDOUT_CHARS]

        return REPLResult(
            stdout=final_stdout,
            stderr=final_stderr,
            error=error_text,
            variables=variables,
            truncated=truncated,
        )

    async def _collect_output(
        self,
        client: object,
        msg_id: str,
        timeout: float,
    ) -> tuple[list[str], list[str], str | None]:
        """Collect IOPub messages until kernel becomes idle.

        Returns (stdout_parts, stderr_parts, error_text_or_none).
        Raises asyncio.TimeoutError if no idle status arrives within timeout.
        """
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        error_text: str | None = None

        deadline = asyncio.get_event_loop().time() + timeout

        while True:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                raise asyncio.TimeoutError()

            try:
                msg = await asyncio.wait_for(client.get_iopub_msg(), timeout=remaining)
            except asyncio.TimeoutError:
                raise

            # Only process messages for our execution
            parent_msg_id = msg.get("parent_header", {}).get("msg_id", "")
            if parent_msg_id != msg_id:
                continue

            msg_type = msg.get("msg_type", "")
            content = msg.get("content", {})

            if msg_type == "stream":
                if content.get("name") == "stdout":
                    stdout_parts.append(content.get("text", ""))
                elif content.get("name") == "stderr":
                    stderr_parts.append(content.get("text", ""))

            elif msg_type in ("execute_result", "display_data"):
                data = content.get("data", {})
                text = data.get("text/plain", "")
                if text:
                    stdout_parts.append(text + "\n")

            elif msg_type == "error":
                tb = content.get("traceback", [])
                # Strip ANSI escape codes for cleaner output
                clean_tb = [_strip_ansi(line) for line in tb]
                error_text = "\n".join(clean_tb)

            elif msg_type == "status":
                if content.get("execution_state") == "idle":
                    break

        return stdout_parts, stderr_parts, error_text

    async def get_variables(self) -> list[VariableMetadata]:
        """Get metadata for all user-defined variables in the namespace.

        Runs the inspection snippet and parses the result. Returns an empty
        list if the kernel is not connected or inspection fails.
        """
        if not self._connected or self._client is None:
            return []

        async with self._lock:
            try:
                client = self._client
                msg_id = client.execute(_INSPECT_CODE)
                stdout_parts, _, _ = await self._collect_output(client, msg_id, timeout=10.0)
                return _parse_variables("".join(stdout_parts))
            except Exception:
                logger.debug("get_variables failed", exc_info=True)
                return []

    async def close(self) -> None:
        """Disconnect from the kernel and release resources."""
        self._connected = False
        if self._client is not None:
            try:
                self._client.stop_channels()
            except Exception:
                logger.debug("Error stopping kernel channels", exc_info=True)
            self._client = None
        logger.info("SharedREPL disconnected")


# ─── Helpers ─────────────────────────────────────────────────────────────────


def _parse_variables(text: str) -> list[VariableMetadata]:
    """Parse __VARS__....__END_VARS__ markers from inspection output."""
    start = text.find(_VARS_START)
    end = text.find(_VARS_END)
    if start == -1 or end == -1:
        return []

    json_str = text[start + len(_VARS_START) : end]
    try:
        raw = json.loads(json_str)
    except json.JSONDecodeError:
        logger.debug("Failed to parse variable JSON: %s", json_str[:200])
        return []

    result: list[VariableMetadata] = []
    for name, info in raw.items():
        result.append(
            VariableMetadata(
                name=name,
                type_name=info.get("type", "unknown"),
                size=info.get("size", "N/A"),
                preview=info.get("preview", "")[:MAX_PREVIEW_CHARS],
            )
        )
    return result


def _strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from a string."""
    import re

    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)
