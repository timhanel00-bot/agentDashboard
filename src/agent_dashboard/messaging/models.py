"""Wire formats of the mailbox (PLAN.md 4.1) and the message API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ENTRY_ID = r"^[A-Za-z0-9_-]{1,64}$"
MAX_BODY = 128 * 1024
MAX_NAME = 200

EntryKind = Literal["message", "broadcast", "open", "close", "status", "blocker", "control", "read"]


class OutboxEntry(BaseModel):
    """One request an agent writes to its outbox.

    Unknown fields (``sender`` among them) are ignored: the sender is the mailbox owner.
    """

    model_config = ConfigDict(extra="ignore", strict=True)

    version: Literal[1]
    id: str = Field(pattern=ENTRY_ID)
    kind: EntryKind
    channel: str | None = Field(default=None, max_length=MAX_NAME)
    to: str | None = Field(default=None, max_length=MAX_NAME)
    body: str = Field(default="", max_length=MAX_BODY)
    reply_to: str | None = Field(default=None, pattern=ENTRY_ID)
    args: dict[str, Any] = Field(default_factory=dict)
    created_at: str | None = Field(default=None, max_length=64)


class SendRequest(BaseModel):
    """``POST /api/messages``: the user sends on a channel or to a node."""

    target: str = Field(min_length=1, max_length=MAX_NAME)
    body: str = Field(min_length=1, max_length=MAX_BODY)
    reply_to: str | None = Field(default=None, max_length=64)
    # The project the user writes from (names are looked up there); null: the first project.
    project: str | None = Field(default=None, max_length=64)


class Refused(Exception):
    """A request the router declines; the message is written for the requesting agent."""
