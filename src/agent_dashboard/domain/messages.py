"""Messages and attention items (PLAN.md section 3). Storage and routing belong to WP-C/WP-A."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agent_dashboard.domain.base import DomainModel

DeliveryState = Literal["queued", "delivered", "read", "failed"]
# ``change``: an agent asks to write a pull or merge request (repos/changes.py).
# ``option``: an agent needs a capability that is switched off (capabilities/options.py).
# ``fanout``: an agent started subagents or agents nobody above it asked for (sessions/fanout.py).
# ``bridge``: an agent asks to open, create or delete a compute bridge (bridge/requests.py).
# ``update``: a newer agent program such as Claude Code (runtime/terok/programs.py); no agent's.
# ``cleanup``: a task item was reported done; remove its team? (board/service.py).
AttentionKind = Literal[
    "blocker",
    "question",
    "permission",
    "error",
    "publish",
    "change",
    "forge",
    "option",
    "role",
    "fanout",
    "bridge",
    "folder",
    "cleanup",
    "signin",
    "update",
]


class Attachment(DomainModel):
    """A file sent with a message (PLAN.md 11.9)."""

    name: str
    size: int
    # Removed to keep the attachment store within its total size; the name stays listed.
    expired: bool = False


class Message(DomainModel):
    id: str
    channel: str | None
    # Agent id or "user".
    sender: str
    recipients: list[str]
    body: str
    reply_to: str | None = None
    # One message to every agent in a coordinator's or manager's scope (PLAN.md 11.6).
    broadcast: bool = False
    created_at: str
    # The project the message belongs to (PLAN.md 11.3): its channel's, else its sender's.
    project: str = ""
    # Files sent with the message (PLAN.md 11.9).
    attachments: list[Attachment] = Field(default_factory=list)
    # recipient id -> delivery state
    delivery: dict[str, DeliveryState] = Field(default_factory=dict)


class AttentionItem(DomainModel):
    id: str
    agent: str
    kind: AttentionKind
    summary: str
    created_at: str
    resolved_at: str | None = None
    project: str = ""
