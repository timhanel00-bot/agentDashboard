"""Reject requests whose Host header is not a loopback name, or whose Origin is not the app's
own origin or the configured dev origin (PLAN.md section 2).

The API can start agents, so a web page on another origin must not reach it (DNS rebinding,
cross-site requests), and that includes other local web apps on other loopback ports: the
Origin must be ``http://<loopback name>:<the port this request came to>`` or one of the dev
origins (the Vite dev server, ``http://127.0.0.1:5173`` and ``http://localhost:5173``;
``AGENT_DASHBOARD_DEV_ORIGIN`` replaces them, comma-separated). Applies to HTTP and WebSocket.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

from agent_dashboard.config import is_loopback_host


def host_without_port(value: str) -> str:
    value = value.strip()
    if value.startswith("["):
        return value[: value.find("]") + 1] if "]" in value else value
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


DEV_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")


def dev_origins() -> set[str]:
    value = os.environ.get("AGENT_DASHBOARD_DEV_ORIGIN")
    names = value.split(",") if value else DEV_ORIGINS
    return {n.strip().rstrip("/").lower() for n in names if n.strip()}


def _port(value: str | None, default: int = 80) -> int | None:
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        return None


def origin_allowed(origin: str, host: str) -> bool:
    """True for the app's own origin (loopback name, the port of ``host``) or a dev origin."""
    if origin == "null":
        return False
    if origin.strip().rstrip("/").lower() in dev_origins():
        return True
    try:
        parts = urlsplit(origin)
        origin_port = parts.port or 80
    except ValueError:
        return False
    host_port = _port(host[len(host_without_port(host)) + 1 :] if ":" in host else None)
    return (
        parts.scheme == "http"
        and is_loopback_host(parts.hostname or "")
        and host_port is not None
        and origin_port == host_port
    )


class LoopbackGuard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        origin = headers.get("origin")
        reason = None
        if not host or not is_loopback_host(host_without_port(host)):
            reason = "host not allowed"
        elif origin is not None and not origin_allowed(origin, host):
            reason = "origin not allowed"
        if reason is None:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008, "reason": reason})
            return
        body = f'{{"detail":"{reason}"}}'.encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})
