"""Subagents over ACP (PLAN.md 11.4.1): the one layer that turns what claude-agent-acp says about
subagents into the normalized ``subagent_*`` events (``domain/sessions.py``).

Written from the source of claude-agent-acp 0.110.0, not from a live run, so it is deliberately
forgiving: every lookup is optional, anything it does not understand is passed through as the
parent's own event (as before this layer existed) or dropped with a debug log, and an exception
here never costs the parent's stream (``route`` falls back to the plain translation).

Both forms are handled by the same tracker, whichever the adapter speaks:

* **Subagent mode** (the draft ACP subagents extension, switched on by the client capability
  ``subagents``). The parent session gets ``subagent_update`` (``sessionId`` of the child,
  ``title``, ``description``, ``capabilities.cancel``, ``state.state`` running /
  requires_action / idle / unknown with ``stopReason`` and ``error``). Everything the child does
  arrives under the child's own session id, its prompt as a ``session_message`` whose
  ``messageId`` is the launching Agent/Task tool call id, and a foreground child's answer as a
  ``session_message`` on the parent with ``messageId`` ``<launch id>:reply``. Nesting: a
  ``subagent_update`` under a child's session id announces a grandchild.
* **Legacy** (no capability): the Agent/Task call is an ordinary ``tool_call``
  (``_meta.claudeCode.toolName``, ``rawInput.description`` / ``prompt`` / ``subagent_type`` /
  ``run_in_background`` / ``name``). Everything the subagent does, its permission requests
  included, carries ``_meta.claudeCode.parentToolUseId`` = that call's id. The call's
  ``tool_call_update`` ends a foreground subagent; ``_meta.claudeCode.toolResponse.status``
  ``async_launched`` (or ``isAsync``) marks a background one, which has no end event: the
  adapter holds the parent's prompt open until it ends, so it ends with the parent's turn.

A subagent's ``ref`` is its child session id (subagent mode) or its launching tool call id
(legacy); ``address`` is what the parent passes to ``SendMessage`` (the child session id, or
``toolResponse.agentId``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.runtime.terok.acp_events import translate_update

log = logging.getLogger(__name__)

AGENT_TOOLS = frozenset({"Agent", "Task"})
FAILED_STOPS = frozenset({"cancelled", "error", "refusal"})
LOST = "the agent can no longer observe this subagent"


def wire_of(value: Any) -> dict[str, Any]:
    """The wire (camelCase JSON) form of an ACP model, or the dict itself."""
    if isinstance(value, BaseModel):
        try:
            return value.model_dump(by_alias=True, exclude_unset=True, mode="json")
        except Exception:  # noqa: BLE001 - a model we cannot dump is treated as empty
            return {}
    return value if isinstance(value, dict) else {}


def claude_meta(wire: dict[str, Any]) -> dict[str, Any]:
    meta = wire.get("_meta")
    claude = meta.get("claudeCode") if isinstance(meta, dict) else None
    return claude if isinstance(claude, dict) else {}


def _text(content: Any) -> str:
    """Text of a content block list (session messages) or of tool call content."""
    parts: list[str] = []
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text" and isinstance(item.get("text"), str):
            parts.append(item["text"])
        elif item.get("type") == "content" and isinstance(item.get("content"), dict):
            inner = item["content"]
            if isinstance(inner.get("text"), str):
                parts.append(inner["text"])
    return "\n".join(p for p in parts if p)


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _event(kind: str, **data: Any) -> SessionEvent:
    return SessionEvent(kind=kind, data=data)  # type: ignore[arg-type]


@dataclass
class _Launch:
    """An Agent/Task call not (yet) tied to a subagent."""

    tool_call: str
    owner: str | None
    title: str
    description: str
    prompt: str
    background: bool


@dataclass
class _Sub:
    ref: str
    parent: str | None
    native: bool
    title: str = "Subagent"
    description: str = ""
    prompt: str = ""
    tool_call: str | None = None
    background: bool = False
    address: str | None = None
    can_cancel: bool = False
    working: bool = True
    result: str = ""
    end: tuple[str, str | None, str | None] = ("finished", None, None)

    def started(self) -> SessionEvent:
        return _event(
            "subagent_started",
            subagent=self.ref,
            parent=self.parent,
            title=self.title,
            description=self.description,
            prompt=self.prompt,
            tool_call=self.tool_call,
            background=self.background,
            address=self.address,
            can_cancel=self.can_cancel,
            mode="native" if self.native else "legacy",
        )


class SubagentTracker:
    """Per ACP session: which session ids and tool calls belong to which subagent."""

    def __init__(self) -> None:
        self.root = ""
        self.subs: dict[str, _Sub] = {}
        self.by_tool: dict[str, str] = {}
        self.launches: dict[str, _Launch] = {}
        # Set once the adapter spoke subagent mode: launches are then never guessed as legacy.
        self.native_seen = False

    # ------------------------------------------------------------------ queries

    def is_native(self, ref: str) -> bool:
        sub = self.subs.get(ref)
        return bool(sub and sub.native)

    def owns_session(self, session_id: str) -> bool:
        return session_id == self.root or self.is_native(session_id)

    def working(self) -> list[str]:
        return [ref for ref, sub in self.subs.items() if sub.working]

    # ------------------------------------------------------------------ entry points

    def route(self, session_id: str, update: Any) -> list[SessionEvent]:
        """Normalized events for one ``session/update`` notification."""
        try:
            return self._route(session_id, update)
        except Exception:  # noqa: BLE001 - never lose the parent's stream
            log.exception("subagent mapping failed; showing the update as the parent's")
            if session_id != self.root and self.root:
                return []
            try:
                return translate_update(update)
            except Exception:  # noqa: BLE001
                return []

    def permission_owner(self, session_id: str, tool_call: Any) -> tuple[str | None, list[Any]]:
        """``(subagent ref or None, events to emit first)`` for a permission request."""
        try:
            if session_id and session_id != self.root and self.is_native(session_id):
                return session_id, []
            parent_tool = _str(claude_meta(wire_of(tool_call)).get("parentToolUseId"))
            if parent_tool:
                return self._legacy(parent_tool)
        except Exception:  # noqa: BLE001
            log.exception("subagent mapping of a permission request failed")
        return None, []

    def turn_ended(self, stop_reason: str) -> list[SessionEvent]:
        """The parent's prompt returned. Legacy subagents end with it: the adapter holds the
        prompt open until its background subagents are done."""
        events: list[SessionEvent] = []
        for sub in self.subs.values():
            if not sub.native and sub.working:
                if stop_reason == "end_turn":
                    events += self._finish(sub, "finished", None, None)
                else:
                    events += self._finish(
                        sub, "failed", stop_reason, f"the parent's turn ended ({stop_reason})"
                    )
        self.launches.clear()
        return events

    def cancelled(self, ref: str) -> list[SessionEvent]:
        """The host cancelled ``ref``; the adapter reports the end too, this is a fallback."""
        sub = self.subs.get(ref)
        return self._finish(sub, "failed", "cancelled", "stopped by the user") if sub else []

    # ------------------------------------------------------------------ routing

    def _route(self, session_id: str, update: Any) -> list[SessionEvent]:
        wire = wire_of(update)
        kind = wire.get("sessionUpdate")
        owner: str | None
        if not self.root or session_id == self.root:
            owner = None
        elif self.is_native(session_id):
            owner = session_id
        else:
            log.debug("dropping an update of unknown session %s (%s)", session_id, kind)
            return []
        if kind == "subagent_update":
            return self._subagent_update(owner, wire)
        if kind == "session_message":
            return self._session_message(owner, wire)
        prefix: list[SessionEvent] = []
        parent_tool = _str(claude_meta(wire).get("parentToolUseId"))
        if owner is None and parent_tool:
            ref, prefix = self._legacy(parent_tool)
            owner = ref
        events = self._wrap(owner, translate_update(update))
        return prefix + events + self._launch_bookkeeping(owner, wire)

    def _wrap(self, owner: str | None, events: list[SessionEvent]) -> list[SessionEvent]:
        if owner is None:
            return events
        return [
            _event("subagent_event", subagent=owner, event={"kind": e.kind, "data": e.data})
            for e in events
        ]

    # ---- subagent mode

    def _subagent_update(self, owner: str | None, wire: dict[str, Any]) -> list[SessionEvent]:
        child = _str(wire.get("sessionId"))
        if child is None:
            return []
        self.native_seen = True
        events: list[SessionEvent] = []
        sub = self.subs.get(child)
        changed = False
        if sub is None:
            sub = _Sub(ref=child, parent=owner, native=True, address=child)
            self.subs[child] = sub
            changed = True
        if _str(wire.get("title")) and wire["title"] != sub.title:
            sub.title, changed = wire["title"], True
        if _str(wire.get("description")) and wire["description"] != sub.description:
            sub.description, changed = wire["description"], True
        caps = wire.get("capabilities")
        if "capabilities" in wire:
            can_cancel = isinstance(caps, dict) and isinstance(caps.get("cancel"), dict)
            changed = changed or can_cancel != sub.can_cancel
            sub.can_cancel = can_cancel
        state = wire.get("state") if isinstance(wire.get("state"), dict) else {}
        name = state.get("state")
        if name in ("running", "requires_action") and not sub.working:
            sub.working, changed = True, True
        if changed:
            events.append(sub.started())
        if name == "idle":
            stop = _str(state.get("stopReason"))
            error = state.get("error") if isinstance(state.get("error"), dict) else {}
            message = _str(error.get("message"))
            if stop in FAILED_STOPS:
                events += self._finish(sub, "failed", stop, message or stop)
            else:
                events += self._finish(sub, "finished", stop, None)
        elif name == "unknown":
            events += self._finish(sub, "failed", None, LOST)
        return events

    def _session_message(self, owner: str | None, wire: dict[str, Any]) -> list[SessionEvent]:
        message_id = _str(wire.get("messageId")) or ""
        sender = _str(wire.get("senderSessionId"))
        recipient = _str(wire.get("recipientSessionId"))
        text = _text(wire.get("content"))
        if sender and sender != owner and sender in self.subs and self.subs[sender].parent == owner:
            # A subagent's answer (``<launch>:reply``) or report, in its parent's transcript.
            # Its own transcript has it as its text already; it becomes its result.
            child = self.subs[sender]
            if text:
                child.result = text
                if not child.working:  # the answer came after the idle state: update it
                    return [self._finished_event(child, *child.end)]
            return []
        if recipient and recipient != owner and recipient in self.subs:
            # The outgoing view of a prompt or SendMessage to a subagent: its own view has it.
            if self.launches.pop(message_id, None) is not None:
                self.by_tool[message_id] = recipient
            return []
        if owner is None:
            log.debug("ignoring a session message %s on the root session", message_id)
            return []
        sub = self.subs[owner]
        if sender == owner:
            # The child's report to its parent (hand-back): its answer.
            if text:
                sub.result = text
            return self._wrap(owner, [_event("agent_text", text=text)]) if text else []
        # A message to this subagent: its prompt, or a later message from its parent.
        events: list[SessionEvent] = []
        launch = self.launches.pop(message_id, None)
        if launch is not None:
            self.by_tool[message_id] = owner
            sub.tool_call = message_id
            sub.background = sub.background or launch.background
        if not sub.prompt and text:
            sub.prompt = text
            # The prompt's id is the launching Agent/Task call's tool use id.
            sub.tool_call = sub.tool_call or message_id or None
            events.append(sub.started())
        if text:
            events += self._wrap(owner, [_event("user_message", text=text, source="parent")])
        return events

    # ---- legacy

    def _legacy(self, tool_call: str) -> tuple[str, list[SessionEvent]]:
        """The subagent launched by ``tool_call``, created from its launch when new."""
        ref = self.by_tool.get(tool_call)
        if ref is not None:
            return ref, []
        launch = self.launches.pop(tool_call, None)
        sub = _Sub(ref=tool_call, parent=launch.owner if launch else None, native=False)
        sub.tool_call = tool_call
        if launch is not None:
            sub.title = launch.title
            sub.description = launch.description
            sub.prompt = launch.prompt
            sub.background = launch.background
        self.subs[tool_call] = sub
        self.by_tool[tool_call] = tool_call
        return tool_call, [sub.started()]

    def _launch_bookkeeping(self, owner: str | None, wire: dict[str, Any]) -> list[SessionEvent]:
        kind = wire.get("sessionUpdate")
        tool_id = _str(wire.get("toolCallId"))
        if tool_id is None:
            return []
        meta = claude_meta(wire)
        if kind == "tool_call" and meta.get("toolName") in AGENT_TOOLS:
            raw = wire.get("rawInput") if isinstance(wire.get("rawInput"), dict) else {}
            title = (
                _str(raw.get("name"))
                or _str(raw.get("description"))
                or _str(wire.get("title"))
                or "Subagent"
            )
            self.launches[tool_id] = _Launch(
                tool_call=tool_id,
                owner=owner,
                title=title,
                description=_str(raw.get("subagent_type")) or "",
                prompt=_str(raw.get("prompt")) or "",
                background=raw.get("run_in_background") is True,
            )
            return []
        if kind != "tool_call_update":
            return []
        for item in wire.get("content") or []:
            # Subagent mode links a launch to its child session with a session reference.
            if isinstance(item, dict) and item.get("type") == "session":
                child = _str(item.get("sessionId"))
                if child and self.is_native(child):
                    self.launches.pop(tool_id, None)
                    self.by_tool.setdefault(tool_id, child)
        ref = self.by_tool.get(tool_id)
        status = wire.get("status")
        response = meta.get("toolResponse") if isinstance(meta.get("toolResponse"), dict) else {}
        final = status in ("completed", "failed")
        if ref is None and tool_id in self.launches and final and not self.native_seen:
            ref, events = self._legacy(tool_id)  # a subagent that showed nothing while it ran
        else:
            events = []
        sub = self.subs.get(ref) if ref else None
        if sub is None or sub.native or sub.tool_call != tool_id:
            return events
        address = _str(response.get("agentId"))
        if response.get("status") == "async_launched" or response.get("isAsync") is True:
            if not sub.background or (address and address != sub.address):
                sub.background = True
                sub.address = address or sub.address
                events.append(sub.started())
            return events
        if address:
            sub.address = address
        text = _text(wire.get("content"))
        if status == "completed":
            sub.result = text or sub.result
            events += self._finish(sub, "finished", "end_turn", None)
        elif status == "failed":
            events += self._finish(sub, "failed", "error", text or "the subagent failed")
        return events

    # ---- end

    def _finished_event(
        self, sub: _Sub, status: str, stop: str | None, error: str | None
    ) -> SessionEvent:
        return _event(
            "subagent_finished",
            subagent=sub.ref,
            status=status,
            stop_reason=stop,
            result=sub.result,
            error=error,
        )

    def _finish(
        self, sub: _Sub, status: str, stop: str | None, error: str | None
    ) -> list[SessionEvent]:
        if not sub.working:
            return []
        sub.working = False
        sub.end = (status, stop, error)
        return [self._finished_event(sub, status, stop, error)]
