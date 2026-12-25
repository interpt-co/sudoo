"""Give long answers in parts, and say how much a short list leaves out, so nothing is cut without a word."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

PART_CHARS = 10_000


def first_few(items: list[str], limit: int = 8) -> str:
    shown = ", ".join(items[:limit])
    return f"{shown} and {len(items) - limit} more" if len(items) > limit else shown


def listing(title: str, rows: list[Any], limit: int, line: Callable[[Any], str], *, most: int) -> list[str]:
    """A section of an answer. The rows are asked for with one more than `limit`, to see whether there are more."""
    if not rows:
        return []
    if len(rows) <= limit:
        return [f"## {title} ({len(rows)})", *map(line, rows), ""]
    higher = f", or a higher `limit` (at most {most})" if limit < most else ""
    return [
        f"## {title} (the first {limit})",
        *map(line, rows[:limit]),
        f"- ... there are more. Narrow it with `query` or `module`{higher}.",
        "",
    ]


def in_parts(head: list[str], body: list[str], part: int = 1, *, first_part_only: str = "") -> str:
    """The head and one part of the body. `first_part_only` follows the first part, for example warnings.

    The body is split between lines. A code block that is split is closed and opened again, and a heading moves on
    with its text.
    """
    parts = _split("\n".join(body))
    if not 1 <= part <= len(parts):
        return f"Error: This answer has {len(parts)} part(s), so there is no part {part}."
    if len(parts) == 1:
        return "\n".join([*head, parts[0], *([first_part_only] if first_part_only else [])])
    lines = [head[0], f"**Part {part} of {len(parts)}**"] if part > 1 else [*head, f"**Part 1 of {len(parts)}**"]
    lines.append(parts[part - 1])
    if first_part_only and part == 1:
        lines.append(first_part_only)
    if part < len(parts):
        lines.extend(["", f"The answer goes on: make the same call again with `part={part + 1}`."])
    return "\n".join(lines)


def _split(text: str) -> list[str]:
    parts: list[str] = []
    lines: list[str] = []
    size = 0
    fence = ""  # the line that opened the code block we are in
    for line in text.split("\n"):
        if lines and size + len(line) > PART_CHARS and line != "```":
            heading = next((n for n in (1, 2, 3) if len(lines) > n and lines[-n].startswith("## ")), 0)
            if heading and (not fence or fence in lines[-heading:]):
                parts.append("\n".join(lines[:-heading]))
                lines = lines[-heading:]
            else:
                parts.append("\n".join([*lines, "```"] if fence else lines))
                lines = [fence] if fence else []
            size = sum(len(kept) + 1 for kept in lines)
        lines.append(line)
        size += len(line) + 1
        if line.startswith("```"):
            fence = "" if fence else line
    return [*parts, "\n".join(lines)]
