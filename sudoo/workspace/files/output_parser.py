"""Parse raw tmux capture of Claude CLI output into a clean conversation transcript + status detection."""

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

INPUT = Path("/workspace/.sudoo/output.log")
OUTPUT = Path("/workspace/.sudoo/conversation.log")
STATUS = Path("/workspace/.sudoo/status.json")
PROMPTS_DIR = Path("/workspace/.prompts")
POLL_INTERVAL = 2

# ANSI escape sequence pattern
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

# Claude CLI header lines to skip
HEADER_CHARS = {"╭", "╰", "│", "─"}
HEADER_KEYWORDS = {"Claude Code", "/help", "Model:", "Context:"}

# Tool use prefixes (MCP tools)
MCP_PREFIXES = ("sudoo - ", "playwright - ", "odoo-lsp - ")

# Built-in tool patterns
BUILTIN_TOOLS = ("Read(", "Write(", "Edit(", "Bash(", "Update(", "Glob(", "Grep(", "Task(", "NotebookEdit(")

# Tool result/indicator markers
TOOL_RESULT_PREFIX = "⎿"
TOOL_USE_INDICATOR = "⏺"

# Prompt file reference pattern
PROMPT_REF_RE = re.compile(r"@(/workspace/\.prompts/\S+)")


def strip_ansi(line: str) -> str:
    return ANSI_RE.sub("", line)


def is_header_line(line: str) -> bool:
    """Check if a line is part of the Claude CLI header."""
    if not line.strip():
        return False
    first_char = line.strip()[0] if line.strip() else ""
    if first_char in HEADER_CHARS:
        return True
    return bool(any(kw in line for kw in HEADER_KEYWORDS))


def is_tool_bullet(content_after_bullet: str) -> bool:
    """Check if text after '● ' is a tool call (not Claude's text response)."""
    s = content_after_bullet.strip()
    if any(s.startswith(p) for p in MCP_PREFIXES):
        return True
    return bool(any(s.startswith(t) for t in BUILTIN_TOOLS))


def expand_prompt_ref(line: str) -> str | None:
    """If line contains a @/workspace/.prompts/ reference, expand it."""
    match = PROMPT_REF_RE.search(line)
    if not match:
        return None
    filepath = Path(match.group(1))
    if filepath.exists():
        try:
            content = filepath.read_text().strip()
            return f"--- Prompt: {filepath.name} ---\n{content}"
        except OSError:
            return None
    return None


def parse_output(raw: str) -> str:
    """Parse raw Claude CLI output into a clean conversation transcript.

    Rules:
    - Skip header block (box-drawing chars, "Claude Code", "Model:", etc.)
    - Lines starting with '● ' are Claude output — keep text ones, skip tool ones
    - Lines starting with '⎿' or '⏺' are tool results/indicators — skip
    - Continuation lines (indented, following a kept ● line) are kept
    - User prompt lines (❯ or >) are kept, with @prompt expansion
    - Everything else after header is skipped
    """
    lines = raw.split("\n")
    output_lines: list[str] = []
    in_header = True
    in_tool_block = False  # True when we're inside a tool call's ● block

    for raw_line in lines:
        line = strip_ansi(raw_line)
        stripped = line.strip()

        # --- Header phase: skip until first ● or prompt line ---
        if in_header:
            if is_header_line(line) or not stripped:
                continue
            # Check if this is the start of real content
            if stripped.startswith("● ") or stripped.startswith("❯ ") or stripped.startswith("> "):
                in_header = False
            else:
                continue

        # --- Tool result/indicator lines: always skip ---
        if stripped.startswith(TOOL_RESULT_PREFIX) or stripped.startswith(TOOL_USE_INDICATOR):
            in_tool_block = True
            continue

        # --- ● lines: Claude output (text or tool call) ---
        if stripped.startswith("● "):
            content = stripped[2:]  # text after "● "
            if is_tool_bullet(content):
                in_tool_block = True
                continue
            else:
                # Claude's text response
                in_tool_block = False
                output_lines.append(line)
                continue

        # --- User prompt lines ---
        if stripped.startswith("❯ ") or stripped.startswith("> "):
            in_tool_block = False
            expanded = expand_prompt_ref(line)
            if expanded is not None:
                output_lines.append(expanded)
            else:
                output_lines.append(line)
            continue

        # --- Continuation lines (no special prefix) ---
        if in_tool_block:
            # Inside a tool block — skip continuation/result lines
            continue

        # Not in tool block — this is a continuation of Claude's text or blank line
        output_lines.append(line)

    return "\n".join(output_lines)


def detect_status() -> str:
    """Detect Claude CLI status: working, idle, or exited."""
    try:
        result = subprocess.run(["pgrep", "-f", "claude"], capture_output=True, text=True)
        if result.returncode != 0:
            return "exited"
    except OSError:
        return "exited"

    # Process is alive — check if idle (waiting at prompt) or working
    try:
        raw = INPUT.read_text()
    except (FileNotFoundError, OSError):
        return "working"

    # Check last non-empty lines for prompt indicator
    lines = raw.strip().split("\n")
    for line in reversed(lines[-5:]):
        stripped = strip_ansi(line).strip()
        if not stripped:
            continue
        if "❯" in stripped or stripped.startswith("> "):
            return "idle"
        break

    return "working"


def write_status(state: str):
    """Write status JSON atomically."""
    data = {"state": state, "ts": int(time.time())}
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.rename(STATUS)


def main():
    """Main loop: poll input file, parse, write output + status."""
    prev_hash = None

    while True:
        try:
            # Detect and write status
            state = detect_status()
            write_status(state)

            # Parse output if changed
            try:
                raw = INPUT.read_text()
            except (FileNotFoundError, OSError):
                time.sleep(POLL_INTERVAL)
                continue

            current_hash = hashlib.md5(raw.encode()).hexdigest()
            if current_hash != prev_hash:
                prev_hash = current_hash
                parsed = parse_output(raw)
                tmp = OUTPUT.with_suffix(".tmp")
                tmp.write_text(parsed)
                tmp.rename(OUTPUT)

        except Exception:
            pass

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
