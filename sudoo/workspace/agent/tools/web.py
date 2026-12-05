"""Web fetch tool with SSRF protection."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

WEB_FETCH_SCHEMA = {
    "name": "web_fetch",
    "description": "Fetch the text content of a public http(s) URL (GET). HTML is stripped to plain text.",
    "input_schema": {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The public http(s) URL to fetch."},
            "timeout": {"type": "number", "description": "Timeout in seconds (default 30)."},
        },
        "required": ["url"],
    },
}

_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_NL_RE = re.compile(r"\n{3,}")

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "kubernetes.default.svc",
        "kubernetes.default",
    }
)


def _is_blocked_ip(raw_ip: str) -> bool:
    try:
        ip = ipaddress.ip_address(raw_ip)
    except ValueError:
        return True
    return bool(
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    )


def validate_public_url(url: str) -> None:
    """Validate that ``url`` is an http(s) URL pointing exclusively to public IPs.

    Raises ValueError on disallowed schemes, local hostnames, cloud metadata
    endpoints, or private/loopback/link-local IP addresses.
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Blocked URL scheme '{parsed.scheme}': only http and https are allowed.")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL is missing a hostname.")
    if host in _BLOCKED_HOSTNAMES or host.endswith((".local", ".internal", ".svc", ".cluster.local")):
        raise ValueError(f"Blocked private or internal host '{host}'.")

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if _is_blocked_ip(host):
            raise ValueError(f"Blocked non-public IP address '{host}'.")
        return

    # Resolve DNS and check every returned address
    try:
        infos = socket.getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
    except OSError as exc:
        raise ValueError(f"Could not resolve host '{host}': {exc}") from exc

    if not infos:
        raise ValueError(f"Host '{host}' resolved to no addresses.")

    for info in infos:
        sockaddr = info[4]
        if sockaddr and _is_blocked_ip(str(sockaddr[0])):
            raise ValueError(f"Blocked host '{host}' resolving to non-public address '{sockaddr[0]}'.")


async def web_fetch(url: str, timeout: float = 30, **_: object) -> str:
    try:
        import httpx

        validate_public_url(url)

        async def _check_redirect(response: httpx.Response) -> None:
            if response.is_redirect and "location" in response.headers:
                next_url = str(response.url.join(response.headers["location"]))
                validate_public_url(next_url)

        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            max_redirects=5,
            event_hooks={"response": [_check_redirect]},
        ) as client:
            resp = await client.get(url, headers={"User-Agent": "sudoo-agent/2.0"})
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "")
            text = resp.text

            if "html" in content_type:
                text = _TAG_RE.sub(" ", text)
                text = _MULTI_NL_RE.sub("\n\n", text)
                text = text.strip()

            if len(text) > 50_000:
                text = text[:50_000] + "\n... (content truncated)"
            return text

    except Exception as exc:
        logger.warning("web_fetch blocked or failed for %s: %s", url, exc)
        return f"Error fetching {url}: {exc}"
