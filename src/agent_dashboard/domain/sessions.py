"""Session events, transcript entries and prompt queue entries (PLAN.md section 5)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from agent_dashboard.domain.base import DomainModel

SessionEventKind = Literal[
    "user_message",
    "agent_text",
    "agent_thought",
    "tool_call",
    "tool_update",
    "permission_request",
    "permission_response",
    "usage",
    "turn_end",
    "error",
    "compaction",
    "subagent_started",
    "subagent_event",
    "subagent_finished",
]
PromptSource = Literal["user", "message", "wake", "system"]


class SessionEvent(DomainModel):
    """Normalized event produced by an ``AgentSession``.

    ``data`` by kind (runtimes must follow this):

    * ``user_message``: ``{text, source, entry}``. Emitted by the SessionService, not by runtimes.
    * ``agent_text`` / ``agent_thought``: ``{text}`` (a chunk; concatenate consecutive chunks)
    * ``tool_call``: ``{id, title, kind, status, input}``; ``tool_update``: ``{id, status, output}``
    * ``permission_request``: ``{id, title, options: [{id, label, kind}]}``
    * ``usage``: ``{used, size}`` in tokens (context window used and total)
    * ``turn_end``: ``{stop_reason}``. Emitted by the SessionService when ``prompt`` returns.
    * ``error``: ``{message}``
    * ``permission_response``: ``{id, choice}`` (``choice`` null: void, its turn ended).
      Recorded by the SessionService.
    * ``compaction``: ``{id, trigger, status, before, after, error}`` (WP-F marker; ``status``
      ``started``, then ``done`` or ``failed`` with the same ``id``). Recorded, not emitted.

    Subagents (PLAN.md 11.4). ``subagent`` is the runtime's reference to the subagent, unique
    within the session; the SessionService hands these events to the subagent service, which
    keeps the subagent's own transcript (``subagent_event``) and records the other two in the
    parent's transcript under the dashboard's subagent id (``node``).

    * ``subagent_started``: ``{subagent, parent, title, description, prompt, tool_call,
      background, address, can_cancel}``. ``parent`` is the ref of the subagent that spawned it,
      null for the agent itself; ``address`` is the id the parent uses to message it
      (``SendMessage``). Repeated for a known ref, it updates the fields that are set and
      means the subagent works again (a finished subagent that took a new message).
    * ``subagent_event``: ``{subagent, event: {kind, data}}``, a normalized event of the
      subagent (``user_message`` with ``source: "parent"`` for what its parent sent it).
    * ``subagent_finished``: ``{subagent, status: finished | failed, stop_reason, result,
      error}``.
    """

    kind: SessionEventKind
    data: dict[str, Any] = Field(default_factory=dict)


class TranscriptEntry(DomainModel):
    seq: int
    agent: str
    session_id: str | None
    ts: str
    kind: SessionEventKind
    data: dict[str, Any]


class QueueEntry(DomainModel):
    id: str
    agent: str
    text: str
    source: PromptSource
    created_at: str
