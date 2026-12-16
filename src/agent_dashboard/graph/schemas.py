"""Request and response bodies of the graph API."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_dashboard.domain.graph import (
    AgentOptions,
    ChannelDirection,
    ChannelKind,
    Endpoint,
    Node,
    Position,
)
from agent_dashboard.domain.thinking import Thinking


class AgentCreate(BaseModel):
    kind: Literal["agent"] = "agent"
    name: str
    # Null: the parent group's project, else the first project.
    project: str | None = None
    parent: str | None = None
    position: Position = Field(default_factory=Position)
    preset: str | None = None
    role_instructions: str = ""
    # Null means the project's runtime (terok when available, else fake).
    runtime: str | None = None
    runtime_options: dict[str, Any] = Field(default_factory=dict)
    agent_cli: str = "claude"
    model: str | None = None
    # Thinking level (``domain.thinking``); the effort the CLI gets follows from it. ``effort``
    # from older clients is read as it.
    thinking: Thinking | None = None
    effort: str | None = None
    # Follow the groups, project and dashboard (``settings.inherit``). Null: true when neither
    # ``agent_cli`` nor ``model`` is given (``thinking_inherited``: when no thinking level is).
    model_inherited: bool | None = None
    thinking_inherited: bool | None = None
    unrestricted: bool = False
    options: AgentOptions = Field(default_factory=AgentOptions)
    capabilities: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    # Bridges offered to this task, none of them open yet. Null: what its scopes offer.
    bridges: list[str] | None = None
    # File bundles (PLAN.md 11.7) shared with the new agent at task level; not stored on it.
    bundles: list[str] = Field(default_factory=list)


class GroupCreate(BaseModel):
    kind: Literal["group"] = "group"
    name: str
    project: str | None = None
    parent: str | None = None
    position: Position = Field(default_factory=Position)
    skills: list[str] = Field(default_factory=list)
    # For the inheriting agents inside; null: what the group's parent gives.
    agent_cli: str | None = None
    model: str | None = None
    thinking: Thinking | None = None


NodeCreate = Annotated[AgentCreate | GroupCreate, Field(discriminator="kind")]


class NodePatch(BaseModel):
    """Fields to change; omitted fields stay. Agent-only fields are refused on groups."""

    name: str | None = None
    position: Position | None = None
    skills: list[str] | None = None
    preset: str | None = None
    role_instructions: str | None = None
    runtime: str | None = None
    runtime_options: dict[str, Any] | None = None
    # On a group, an explicit null clears its setting (its agents inherit from above); so does
    # a null thinking level.
    agent_cli: str | None = None
    model: str | None = None
    thinking: Thinking | None = None
    # Older clients: read as the thinking level.
    effort: str | None = None
    # True: follow groups, project and dashboard again; a given agent_cli or model (thinking)
    # without it makes the agent's own (false).
    model_inherited: bool | None = None
    thinking_inherited: bool | None = None
    unrestricted: bool | None = None
    options: AgentOptions | None = None
    capabilities: list[str] | None = None


class StackRequest(BaseModel):
    close_bridges: bool = False  # as in MoveRequest
    target: str
    group_name: str = "Group"


class StackResult(BaseModel):
    group: str


class MoveRequest(BaseModel):
    # The user agreed to close bridges that are not offered at the new place.
    close_bridges: bool = False
    # Target group, or null for the top level.
    parent: str | None = None
    position: Position | None = None


class EdgeCreate(BaseModel):
    scope: str | None = None
    a: Endpoint
    b: Endpoint
    # Existing channel to extend; null creates a new channel (unless an endpoint is a port).
    channel: str | None = None
    name: str | None = None
    kind: ChannelKind = "static"


class ChannelOptionsPatch(BaseModel):
    """Options to change (PLAN.md 11.9); omitted ones stay."""

    model_config = ConfigDict(extra="forbid")

    direction: ChannelDirection | None = None
    files: bool | None = None
    max_file_mb: int | None = Field(default=None, ge=1, le=1000)
    paused: bool | None = None


class ChannelPatch(BaseModel):
    name: str | None = None
    # Same as ``options.paused`` inverted (older clients).
    open: bool | None = None
    options: ChannelOptionsPatch | None = None
    # Reverse every edge of the channel (the direction of a one-way channel).
    flip: bool = False


class ChannelMerge(BaseModel):
    # The channel to merge into this one; it is removed.
    channel: str


class Removed(BaseModel):
    removed: list[str]


class PasteRequest(BaseModel):
    """Paste copied or cut nodes (PLAN.md 11.12)."""

    # The nodes copied or cut; nodes inside another listed group come with it anyway.
    nodes: list[str] = Field(min_length=1)
    mode: Literal["copy", "cut"] = "copy"
    # Project pasted into (null: the target group's, else the first); a cut stays in its own.
    project: str | None = None
    # Target group, or null for the top level.
    parent: str | None = None
    # Where the top-left of the pasted nodes goes (relative to ``parent``); null: copies go
    # beside the originals, cut nodes keep their position.
    position: Position | None = None
    close_bridges: bool = False  # as in MoveRequest


class PasteResult(BaseModel):
    # The pasted nodes (new copies, or the moved originals), in the order asked.
    nodes: list[Node]
