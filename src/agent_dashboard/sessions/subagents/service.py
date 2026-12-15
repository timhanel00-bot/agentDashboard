"""SubagentService: the subagents of running agents (PLAN.md 11.4).

The runtime emits ``subagent_started`` / ``subagent_event`` / ``subagent_finished`` with its own
reference for each subagent (``domain/sessions.py``). This service gives each one a dashboard id,
keeps it in the ``subagents`` table (not in the graph: subagents are never channel endpoints and
never counted as agents), records its own transcript in the transcript table under that id, and
marks its start and end in the parent's transcript.

The user can answer a subagent's permission requests and stop it (where the runtime can), and
send it a message, which always goes through the parent (PLAN.md 11.4.1): steered into the
parent's running turn when the runtime can, else queued as a prompt to the parent that asks it
to pass the message on with ``SendMessage``. The relay's state says how far it got.

Events: ``subagent.created`` / ``subagent.updated`` (a ``SubagentNode``), ``subagent.deleted``
``{id, agent}``. Finished subagents are kept, the newest ``KEEP_FINISHED`` per agent.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from typing import Any

from agent_dashboard.domain.sessions import SessionEvent, TranscriptEntry
from agent_dashboard.domain.subagents import (
    LIVE_SUBAGENT_STATES,
    SubagentNode,
    SubagentRelay,
)
from agent_dashboard.events import Event, now_iso
from agent_dashboard.graph.core import NotFound
from agent_dashboard.sessions.service import SessionError
from agent_dashboard.store import new_id

log = logging.getLogger(__name__)

KEEP_FINISHED = 30
RELAY_TEMPLATE = (
    "[dashboard] The user sends a message to your subagent “{title}”{address}. Pass it on to "
    "that subagent unchanged with the tool you message subagents with{to}, then carry on "
    "with what you were doing. Do not answer it yourself.\n\nMessage:\n{text}"
)


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class SubagentService:
    def __init__(self, services: Any) -> None:
        self.services = services
        self.store = services.store
        self.bus = services.bus
        self.sessions = services.sessions
        # (agent id, runtime ref) -> subagent id, for the subagents of running sessions
        self._ids: dict[tuple[str, str], str] = {}
        # relay entry id in the parent's queue -> (subagent id, relay id)
        self._queued: dict[str, tuple[str, str]] = {}
        # (subagent id, request id) -> attention item id
        self._attention: dict[tuple[str, str], str] = {}
        self.bus.subscribe("session.event", self._on_session_event)
        self.bus.subscribe("node.deleted", self._on_node_deleted)

    # ------------------------------------------------------------------ storage

    def _row_to_node(self, row: Any) -> SubagentNode:
        return SubagentNode.model_validate_json(row["data"])

    def get(self, sub_id: str) -> SubagentNode:
        row = self.store.query_one("SELECT data FROM subagents WHERE id=?", [sub_id])
        if row is None:
            raise NotFound(f"unknown subagent {sub_id}")
        return self._row_to_node(row)

    def list(self, project: str | None = None, agent: str | None = None) -> list[SubagentNode]:
        sql, args = "SELECT data FROM subagents", []
        if agent:
            sql, args = sql + " WHERE agent=?", [agent]
        nodes = [self._row_to_node(r) for r in self.store.query(sql + " ORDER BY started_at", args)]
        return [n for n in nodes if not project or n.project == project]

    def _save(self, node: SubagentNode, created: bool = False) -> SubagentNode:
        self.store.execute(
            "INSERT INTO subagents(id, agent, ref, state, started_at, data) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET state=excluded.state, data=excluded.data",
            [
                node.id,
                node.parent_agent,
                node.ref,
                node.state,
                node.started_at,
                node.model_dump_json(),
            ],
        )
        self.bus.publish("subagent.created" if created else "subagent.updated", node)
        return node

    def _delete(self, node_id: str, agent_id: str) -> None:
        with self.store.tx():
            self.store.execute("DELETE FROM subagents WHERE id=?", [node_id])
            self.store.execute("DELETE FROM transcript WHERE agent=?", [node_id])
        for key in [k for k, v in self._ids.items() if v == node_id]:
            del self._ids[key]
        self.bus.publish("subagent.deleted", {"id": node_id, "agent": agent_id})

    def is_subagent(self, node_id: str | None) -> bool:
        if not node_id:
            return False
        return self.store.query_one("SELECT 1 FROM subagents WHERE id=?", [node_id]) is not None

    def _lookup(self, agent_id: str, ref: str) -> SubagentNode | None:
        sub_id = self._ids.get((agent_id, ref))
        if sub_id is None:
            row = self.store.query_one(
                "SELECT data FROM subagents WHERE agent=? AND ref=?", [agent_id, ref]
            )
            if row is None:
                return None
            node = self._row_to_node(row)
            self._ids[(agent_id, ref)] = node.id
            return node
        try:
            return self.get(sub_id)
        except NotFound:
            self._ids.pop((agent_id, ref), None)
            return None

    def transcript(self, sub_id: str, after: int = 0, limit: int = 500) -> list[TranscriptEntry]:
        self.get(sub_id)
        return self.sessions.transcript(sub_id, after=after, limit=limit)

    # ------------------------------------------------------------------ runtime events

    def handle(self, agent_id: str, session_id: str | None, event: SessionEvent) -> None:
        data = event.data or {}
        ref = data.get("subagent")
        if not isinstance(ref, str) or not ref:
            log.debug("subagent event without a ref: %s", event)
            return
        if event.kind == "subagent_started":
            self._started(agent_id, session_id, ref, data)
        elif event.kind == "subagent_event":
            self._event(agent_id, session_id, ref, data.get("event") or {})
        elif event.kind == "subagent_finished":
            self._finished(agent_id, session_id, ref, data)

    def _started(self, agent_id: str, session_id: str | None, ref: str, data: dict) -> None:
        node = self._lookup(agent_id, ref)
        created = node is None
        resumed = False
        if node is None:
            agent = self.services.graph.get_agent(agent_id)
            parent_ref = data.get("parent")
            parent = self._lookup(agent_id, parent_ref) if isinstance(parent_ref, str) else None
            node = SubagentNode(
                id=new_id(),
                parent_agent=agent_id,
                parent_subagent=parent.id if parent else None,
                project=agent.project,
                ref=ref,
                started_at=now_iso(),
            )
            self._ids[(agent_id, ref)] = node.id
        elif node.state not in LIVE_SUBAGENT_STATES:
            resumed = True  # a finished subagent took a new message and works again
            node.state = "working"
            node.finished_at = None
            node.error = None
        for key in ("title", "description", "prompt", "address"):
            value = data.get(key)
            if isinstance(value, str) and value:
                setattr(node, key, value)
        if isinstance(data.get("tool_call"), str):
            node.spawned_by_call = data["tool_call"]
        for key in ("background", "can_cancel"):
            if isinstance(data.get(key), bool):
                setattr(node, key, data[key])
        self._save(node, created=created)
        if created or resumed:
            self.sessions.record(
                agent_id,
                session_id,
                SessionEvent(
                    kind="subagent_started",
                    data={
                        "node": node.id,
                        "title": node.title,
                        "description": node.description,
                        "prompt": node.prompt,
                        "parent_subagent": node.parent_subagent,
                        "resumed": resumed,
                    },
                ),
            )
        if created:
            self._prune(agent_id)
            if node.parent_subagent is None:
                fanout = self.services.extras.get("fanout")
                if fanout is not None:
                    # Soft policy: the user is told (attention item); the agent learns the rule
                    # from its instructions, not from an extra prompt that would cost a turn.
                    fanout.check(agent_id, f'subagent "{node.title}"')

    def _ensure(self, agent_id: str, session_id: str | None, ref: str) -> SubagentNode:
        node = self._lookup(agent_id, ref)
        if node is None:  # an event before its start (should not happen): show it anyway
            self._started(agent_id, session_id, ref, {})
            node = self._lookup(agent_id, ref)
            assert node is not None
        return node

    def _event(self, agent_id: str, session_id: str | None, ref: str, inner: dict) -> None:
        node = self._ensure(agent_id, session_id, ref)
        kind = inner.get("kind")
        payload = inner.get("data") if isinstance(inner.get("data"), dict) else {}
        try:
            event = SessionEvent(kind=kind, data=payload)  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001 - an unknown kind is dropped, never the stream
            log.debug("dropping subagent event of kind %r", kind)
            return
        self.sessions.record(node.id, session_id, event)
        if event.kind == "permission_request":
            request_id = str(payload.get("id"))
            node.pending_permissions = [
                p for p in node.pending_permissions if str(p.get("id")) != request_id
            ] + [payload]
            node.state = "waiting"
            self._save(node)
            asyncio.ensure_future(self._raise_permission(node, payload))
        elif event.kind == "user_message" and payload.get("source") == "parent":
            self._mark_forwarded(node, str(payload.get("text") or ""))

    def _finished(self, agent_id: str, session_id: str | None, ref: str, data: dict) -> None:
        node = self._ensure(agent_id, session_id, ref)
        was_live = node.state in LIVE_SUBAGENT_STATES
        status = "failed" if data.get("status") == "failed" else "finished"
        result = data.get("result") if isinstance(data.get("result"), str) else ""
        node.result = result or node.result or self._last_text(node.id)
        if was_live:
            node.state = status
            node.error = data.get("error") if isinstance(data.get("error"), str) else None
            if status == "failed" and not node.error:
                node.error = str(data.get("stop_reason") or "failed")
            node.finished_at = now_iso()
            self._void_permissions(node)
        self._save(node)
        if was_live:
            self.sessions.record(
                agent_id,
                session_id,
                SessionEvent(
                    kind="subagent_finished",
                    data={
                        "node": node.id,
                        "title": node.title,
                        "status": node.state,
                        "result": node.result,
                        "error": node.error,
                    },
                ),
            )

    def _last_text(self, sub_id: str) -> str:
        """The subagent's last answer: its last run of ``agent_text`` chunks."""
        rows = self.store.query(
            "SELECT kind, data FROM transcript WHERE agent=? ORDER BY seq DESC LIMIT 400", [sub_id]
        )
        chunks: list[str] = []
        for row in rows:
            if row["kind"] == "agent_text":
                chunks.append(str(json.loads(row["data"]).get("text") or ""))
            elif chunks and row["kind"] != "agent_thought":
                break
        return "".join(reversed(chunks)).strip()

    def parent_detached(self, agent_id: str) -> None:
        """The parent's session ended: its subagents ended with it."""
        for node in self.list(agent=agent_id):
            if node.state in LIVE_SUBAGENT_STATES:
                node.state = "failed"
                node.error = "the parent agent's session ended"
                node.finished_at = now_iso()
                self._void_permissions(node)
                self._save(node)
        for key in [k for k in self._ids if k[0] == agent_id]:
            del self._ids[key]
        for entry, (sub_id, relay_id) in list(self._queued.items()):
            node = self._get_or_none(sub_id)
            if node is None or node.parent_agent == agent_id:
                self._queued.pop(entry, None)
                if node is not None:
                    self._set_relay(node, relay_id, "failed", "the parent stopped before taking it")

    def end_all_stale(self) -> None:
        """At startup no session runs yet: nothing can still be working."""
        for node in self.list():
            if node.state in LIVE_SUBAGENT_STATES:
                node.state = "failed"
                node.error = "the dashboard restarted while it ran; its end is unknown"
                node.finished_at = now_iso()
                node.pending_permissions = []
                self._save(node)

    def _prune(self, agent_id: str) -> None:
        done = [n for n in self.list(agent=agent_id) if n.state not in LIVE_SUBAGENT_STATES]
        live_parents = {n.parent_subagent for n in self.list(agent=agent_id)}
        excess = len(done) - KEEP_FINISHED
        for node in done:  # oldest first
            if excess <= 0:
                break
            if node.id in live_parents:
                continue  # keep the chain of a live nested subagent
            self._delete(node.id, agent_id)
            excess -= 1

    def _get_or_none(self, sub_id: str) -> SubagentNode | None:
        try:
            return self.get(sub_id)
        except NotFound:
            return None

    def _on_node_deleted(self, event: Event) -> None:
        agent_id = (event.data or {}).get("id")
        if not agent_id:
            return
        for node in self.list(agent=agent_id):
            self._delete(node.id, agent_id)

    # ------------------------------------------------------------------ permissions

    def _attention_service(self) -> Any | None:
        try:
            return self.services.get("attention")
        except LookupError:
            return None

    async def _raise_permission(self, node: SubagentNode, request: dict) -> None:
        attention = self._attention_service()
        if attention is None:
            return
        try:
            parent = self.services.graph.get_agent(node.parent_agent)
            summary = (
                f"{parent.name} › subagent “{node.title}” asks for permission: "
                f"{request.get('title') or 'a tool call'}"
            )
            item = await _maybe_await(
                attention.raise_item(node.parent_agent, "permission", summary)
            )
        except Exception:
            log.exception("raising attention for subagent %s failed", node.id)
            return
        item_id = item.get("id") if isinstance(item, dict) else getattr(item, "id", None)
        request_id = str(request.get("id"))
        current = self._get_or_none(node.id)
        still = current and any(str(p.get("id")) == request_id for p in current.pending_permissions)
        if not still:
            await self._resolve_attention(item_id)
        elif item_id:
            self._attention[(node.id, request_id)] = item_id

    async def _resolve_attention(self, item_id: str | None) -> None:
        attention = self._attention_service()
        if attention is None or not item_id:
            return
        try:
            await _maybe_await(attention.resolve(item_id))
        except Exception:
            log.exception("resolving attention item %s failed", item_id)

    def _void_permissions(self, node: SubagentNode) -> None:
        for request in node.pending_permissions:
            request_id = str(request.get("id"))
            self.sessions.record(
                node.id,
                None,
                SessionEvent(kind="permission_response", data={"id": request_id, "choice": None}),
            )
            item = self._attention.pop((node.id, request_id), None)
            if item:
                asyncio.ensure_future(self._resolve_attention(item))
        node.pending_permissions = []

    async def respond_permission(self, sub_id: str, request_id: str, choice: str) -> SubagentNode:
        node = self.get(sub_id)
        if not any(str(p.get("id")) == request_id for p in node.pending_permissions):
            raise SessionError(f"no pending permission request {request_id}")
        session = self.sessions.session(node.parent_agent)
        if session is None:
            raise SessionError("the parent agent is not running")
        await session.respond_permission(request_id, choice)
        node = self.get(sub_id)
        node.pending_permissions = [
            p for p in node.pending_permissions if str(p.get("id")) != request_id
        ]
        if node.state == "waiting" and not node.pending_permissions:
            node.state = "working"
        self.sessions.record(
            node.id,
            session.session_id,
            SessionEvent(kind="permission_response", data={"id": request_id, "choice": choice}),
        )
        item = self._attention.pop((node.id, request_id), None)
        if item:
            await self._resolve_attention(item)
        return self._save(node)

    # ------------------------------------------------------------------ stop and messages

    async def cancel(self, sub_id: str) -> SubagentNode:
        node = self.get(sub_id)
        if node.state not in LIVE_SUBAGENT_STATES:
            raise SessionError("the subagent is not running")
        session = self.sessions.session(node.parent_agent)
        if session is None:
            raise SessionError("the parent agent is not running")
        if not await session.cancel_subagent(node.ref):
            raise SessionError(
                "this subagent cannot be stopped on its own here (the agent's ACP adapter does "
                "not offer it); send it a message through the parent, or stop the parent's turn"
            )
        return self.get(sub_id)

    async def send_message(self, sub_id: str, text: str) -> SubagentRelay:
        text = text.strip()
        if not text:
            raise SessionError("the message is empty")
        node = self.get(sub_id)
        session = self.sessions.session(node.parent_agent)
        if session is None:
            raise SessionError("the parent agent is not running, so nothing can reach the subagent")
        relay = SubagentRelay(
            id=new_id(), text=text, state="queued", via="prompt", created_at=now_iso()
        )
        if node.state in LIVE_SUBAGENT_STATES and await session.message_subagent(node.ref, text):
            relay.state, relay.via = "handed_over", "direct"
            relay.detail = "sent to the subagent directly"
            return self._add_relay(node, relay)
        addressed = node.address or ""
        wrapped = RELAY_TEMPLATE.format(
            title=node.title,
            address=f" (id {addressed})" if addressed else "",
            to=f' (to: "{addressed}")' if addressed else "",
            text=text,
        )
        if await session.steer(wrapped):
            relay.state, relay.via = "handed_over", "steering"
            relay.detail = "injected into the parent's running turn"
            return self._add_relay(node, relay)
        entry = self.sessions.enqueue(node.parent_agent, wrapped, "user")
        relay.detail = "waiting in the parent's queue"
        self._queued[entry.id] = (node.id, relay.id)
        return self._add_relay(node, relay)

    def _add_relay(self, node: SubagentNode, relay: SubagentRelay) -> SubagentRelay:
        node = self.get(node.id)
        node.relays = [*node.relays, relay][-20:]
        self._save(node)
        return relay

    def _set_relay(self, node: SubagentNode, relay_id: str, state: str, detail: str) -> None:
        node = self.get(node.id)
        for relay in node.relays:
            if relay.id == relay_id:
                relay.state = state  # type: ignore[assignment]
                relay.detail = detail
        self._save(node)

    def _mark_forwarded(self, node: SubagentNode, text: str) -> None:
        node = self.get(node.id)
        for relay in node.relays:
            if relay.state in ("queued", "handed_over") and relay.text.strip() in text:
                relay.state = "forwarded"
                relay.detail = "the subagent received it from its parent"
                self._save(node)
                return

    def _on_session_event(self, event: Event) -> None:
        entry = event.data or {}
        data = entry.get("data") or {}
        if entry.get("kind") == "user_message":
            queued = self._queued.pop(str(data.get("entry")), None)
            if queued:
                node = self._get_or_none(queued[0])
                if node is not None:
                    self._set_relay(
                        node, queued[1], "handed_over", "the parent's turn started with it"
                    )
        elif entry.get("kind") == "tool_call" and isinstance(data.get("input"), dict):
            # Legacy mode shows the parent's SendMessage call: ``input.to`` is the address.
            to = data["input"].get("to")
            if isinstance(to, str) and to:
                for node in self.list(agent=str(entry.get("agent"))):
                    message = str(data["input"].get("message") or "")
                    if node.address == to and message:
                        self._mark_forwarded(node, message)
