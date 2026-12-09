"""Permission requests as attention items (PLAN.md 11.1; WP-F).

Every permission request that waits for the user raises an attention item of kind
``permission`` through the ``attention`` service (WP-C), looked up at call time; without the
service the chat alone shows the request. The item is resolved when the request is answered,
voided at its turn end, or its agent stops. Unrestricted agents should not ask, but if one does
the request is handled the same way, and the summary says so.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import Event
from agent_dashboard.services import Services

log = logging.getLogger(__name__)


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _item_id(item: Any) -> str | None:
    if isinstance(item, dict):
        return item.get("id")
    return getattr(item, "id", None)


class PermissionAttention:
    def __init__(self, services: Services) -> None:
        self.services = services
        # (agent id, request id) -> attention item id
        self.items: dict[tuple[str, str], str] = {}
        services.sessions.on_permission_request.append(self.on_request)
        services.sessions.on_stopped.append(self.on_stopped)
        services.bus.subscribe("session.event", self._on_event)

    def _attention(self) -> Any | None:
        try:
            return self.services.get("attention")
        except LookupError:
            return None

    async def on_request(self, agent_id: str, request: dict[str, Any]) -> None:
        attention = self._attention()
        request_id = str(request.get("id"))
        if attention is None or (agent_id, request_id) in self.items:
            return
        agent = self.services.graph.get_agent(agent_id)
        summary = f"{agent.name} asks for permission: {request.get('title') or 'a tool call'}"
        if agent.unrestricted:
            summary += " (agent is unrestricted)"
        try:
            item = await _maybe_await(attention.raise_item(agent_id, "permission", summary))
        except Exception:
            log.exception("raising attention item for %s failed", agent_id)
            return
        # The request may have been answered while the item was raised.
        if request_id not in {str(r.get("id")) for r in self._pending(agent_id)}:
            await self._resolve(_item_id(item))
            return
        if item_id := _item_id(item):
            self.items[(agent_id, request_id)] = item_id

    def _pending(self, agent_id: str) -> list[dict[str, Any]]:
        return self.services.sessions.pending_permissions(agent_id)

    def _on_event(self, event: Event) -> None:
        entry = event.data or {}
        if entry.get("kind") != "permission_response":
            return
        key = (entry.get("agent", ""), str((entry.get("data") or {}).get("id")))
        item_id = self.items.pop(key, None)
        if item_id:
            asyncio.ensure_future(self._resolve(item_id))

    async def on_stopped(self, agent: AgentNode) -> None:
        for key in [k for k in self.items if k[0] == agent.id]:
            await self._resolve(self.items.pop(key))

    async def _resolve(self, item_id: str | None) -> None:
        attention = self._attention()
        if attention is None or not item_id:
            return
        try:
            await _maybe_await(attention.resolve(item_id))
        except Exception:
            log.exception("resolving attention item %s failed", item_id)

    async def resolve_stale(self) -> None:
        """At startup: no session survives a restart with a request pending."""
        attention = self._attention()
        if attention is None:
            return
        try:
            items = await _maybe_await(attention.list(open_only=True))
        except Exception:
            log.exception("listing attention items failed")
            return
        for item in items or []:
            kind = item.get("kind") if isinstance(item, dict) else getattr(item, "kind", None)
            if kind == "permission":
                await self._resolve(_item_id(item))
