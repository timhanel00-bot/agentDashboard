"""Recorded ACP traffic: written by ``tools/probe_subagents.py``, replayed by the tests.

A recording is JSON Lines. Each line is either ``{"note": "..."}`` (ignored: what the recording
is and what it is based on) or ``{"dir": "recv" | "send", "msg": <raw JSON-RPC message>}``,
``recv`` being agent -> dashboard. ``replay`` feeds the ``recv`` side through the same mapping a
live ``TerokSession`` uses (``SubagentTracker``), so a real capture can be dropped into the
fixtures as it is.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from acp import schema

from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.runtime.terok.acp_events import permission_event
from agent_dashboard.runtime.terok.subagents import SubagentTracker

log = logging.getLogger(__name__)


def load(path: Path) -> list[dict[str, Any]]:
    """The ``{dir, msg}`` lines of a recording, in order."""
    lines = []
    for raw in path.read_text().splitlines():
        raw = raw.strip()
        if not raw:
            continue
        line = json.loads(raw)
        if isinstance(line, dict) and isinstance(line.get("msg"), dict):
            lines.append(line)
    return lines


@dataclass
class Replay:
    events: list[SessionEvent] = field(default_factory=list)
    # Notifications the ACP models could not parse (the live client drops them the same way).
    skipped: list[dict[str, Any]] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)


def replay(lines: list[dict[str, Any]]) -> Replay:
    """Normalized events for the agent's side of a recording."""
    result = Replay()
    tracker = SubagentTracker()
    prompts: dict[Any, str] = {}  # request id of a sent session/prompt -> its session
    for line in lines:
        msg = line["msg"]
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if line.get("dir") == "send":
            if method == "session/prompt":
                session_id = str(params.get("sessionId", ""))
                prompts[msg.get("id")] = session_id
                if session_id and session_id != tracker.root:
                    tracker = SubagentTracker() if tracker.root else tracker
                    tracker.root = session_id
                    result.roots.append(session_id)
            continue
        if method == "session/update":
            try:
                note = schema.SessionNotification.model_validate(params)
            except Exception:  # noqa: BLE001 - the live client drops it the same way
                result.skipped.append(msg)
                continue
            if tracker.root and not tracker.owns_session(note.session_id):
                continue
            result.events += tracker.route(note.session_id, note.update)
        elif method == "session/request_permission":
            try:
                request = schema.RequestPermissionRequest.model_validate(params)
            except Exception:  # noqa: BLE001
                result.skipped.append(msg)
                continue
            owner, first = tracker.permission_owner(request.session_id, request.tool_call)
            result.events += first
            event = permission_event(str(msg.get("id")), request.tool_call, request.options)
            if owner is not None:
                event = SessionEvent(
                    kind="subagent_event",
                    data={"subagent": owner, "event": {"kind": event.kind, "data": event.data}},
                )
            result.events.append(event)
        elif method is None and msg.get("id") in prompts:
            stop = (msg.get("result") or {}).get("stopReason") or "error"
            result.events += tracker.turn_ended(str(stop))
    return result
