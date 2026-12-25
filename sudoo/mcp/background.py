"""Lets tools work in a thread, so that a download or a long check never makes the server look dead.

FastMCP runs a plain function in the same loop that reads the messages of the client. Until it returns, the client
gets no answer to anything, not even to a ping.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from mcp.server.fastmcp import Context, FastMCP

from sudoo.intelligence.snapshot_downloader import running_downloads

TELL_EVERY_S = 2.0


def answer_in_background(server: FastMCP, names: Iterable[str]) -> None:
    """Run these tools of ``server`` in a thread and tell the client meanwhile that the answer is coming."""
    for name in names:
        tool = server._tool_manager.get_tool(name)
        if tool is None:
            raise ValueError(f"There is no tool {name}")
        tool.fn, tool.is_async = _in_thread(server, tool.fn), True


def _in_thread(server: FastMCP, work: Callable[..., Any]) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(work)
    async def answer(**arguments: Any) -> Any:
        running = asyncio.ensure_future(asyncio.to_thread(work, **arguments))
        context, told = server.get_context(), 0
        while not (await asyncio.wait({running}, timeout=TELL_EVERY_S))[0]:
            told += 1
            await _tell(context, told)
        return running.result()

    return answer


async def _tell(context: Context, count: int) -> None:
    downloads = [f"Odoo {version} ({part:.0%})" for version, part in sorted(running_downloads().items())]
    message = f"Downloading the data of {', '.join(downloads)}, needed only once." if downloads else "Still working."
    # A client that cannot be told is no reason to stop working on its answer.
    with contextlib.suppress(Exception):
        await context.report_progress(count, message=message)
