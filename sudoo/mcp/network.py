"""The server over HTTP: only for who knows the password.

The tools reach the owner's Sudoo Cloud account and files of the computer they run on, so nobody else may call them.
A page in a browser does not know the password either. That is why the check of the Host header, which would also
refuse the real name of a server, is not needed here.
"""

from __future__ import annotations

import hmac
import json
import secrets
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

PASSWORD_VARIABLE = "SUDOO_MCP_PASSWORD"
_OPEN_PATH = "/healthz"  # says only that the server runs, for Docker and the like


def new_password() -> str:
    return secrets.token_urlsafe(24)


class PasswordGate:
    """Passes a request on when it carries ``Authorization: Bearer <password>``."""

    def __init__(self, app: Any, password: str) -> None:
        self._app = app
        self._expected = f"Bearer {password}".encode()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan" or self._may_enter(scope):
            await self._app(scope, receive, send)
            return
        text = f"Wrong or missing password. Send the header Authorization: Bearer <{PASSWORD_VARIABLE}>."
        body = json.dumps({"ok": False, "error": text}).encode()
        headers = [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]
        await send({"type": "http.response.start", "status": 401, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    def _may_enter(self, scope: Any) -> bool:
        if scope["type"] == "http" and scope["path"] == _OPEN_PATH:
            return True
        given = next((value for name, value in scope["headers"] if name == b"authorization"), b"")
        return hmac.compare_digest(given, self._expected)


def web_app(server: FastMCP, transport: str) -> Any:
    """The MCP server as a web application, at /mcp (streamable-http) or /sse. Put a PasswordGate in front of it."""
    server.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)

    @server.custom_route(_OPEN_PATH, methods=["GET"])
    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"ok": True})

    return server.sse_app() if transport == "sse" else server.streamable_http_app()


def serve(app: Any, host: str, port: int, password: str) -> None:
    """Run until stopped. Without a password everybody who reaches the address may call the app."""
    import uvicorn

    uvicorn.run(PasswordGate(app, password) if password else app, host=host, port=port)
