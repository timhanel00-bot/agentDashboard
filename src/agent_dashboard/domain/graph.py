"""Graph domain: nodes (agents and groups), channels and edges. See PLAN.md section 3."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, model_validator

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.thinking import Thinking

NodeKind = Literal["agent", "group"]
AgentState = Literal[
    "created", "starting", "idle", "working", "waiting", "blocked", "stopped", "error"
]
ChannelKind = Literal["static", "dynamic"]

# States in which the agent has a live runtime and session.
LIVE_STATES: frozenset[str] = frozenset({"starting", "idle", "working", "waiting", "blocked"})


class Position(DomainModel):
    x: float = 0
    y: float = 0


class AutocompactOptions(DomainModel):
    enabled: bool = False
    # Fraction of the context window (0..1) above which the session is compacted.
    threshold: float = 0.8


# Elevated roles (PLAN.md 11.6), lowest first. A manager can do everything a coordinator can.
Role = Literal["plain", "coordinator", "manager"]
ROLE_RANK: dict[str, int] = {"plain": 0, "coordinator": 1, "manager": 2}

# Place in the chain of command (``domain/ranks.py``), lowest first.
RankName = Literal["worker", "mid", "top"]


class AgentOptions(DomainModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    wake_interval_s: int = 0  # 0 means off
    wake_prompt: str = ""
    # Skip the wakes while no bridge is open or asked for in the agent's scope. Counts only for
    # an agent that holds ``bridges.spawn`` (PLAN.md 7.2).
    wake_for_bridges: bool = False
    autocompact: AutocompactOptions = Field(default_factory=AutocompactOptions)
    # May message every node in its scope regardless of the edges drawn (PLAN.md 11.6).
    coordinator: bool = False
    # A coordinator that may also create, edit, delete, start and stop nodes in its scope.
    manager: bool = False
    # Level 0 only: may see the other projects and open dynamic channels into them
    # (PLAN.md 11.3, cross-project reach). Set by the user.
    cross_project: bool = False
    # Place in the chain of command; null: guessed from role, capabilities and name.
    rank: RankName | None = None
    # Presets it may create with ``tasks.spawn``; null: any (within its capabilities).
    spawns: list[str] | None = None
    # Every start of its session begins in the CLI's own plan mode (Claude Code, Codex,
    # OpenCode); set per agent or by its preset, never inherited (``planmode``).
    plan_mode: bool = False

    @model_validator(mode="before")
    @classmethod
    def _migrate_super_mode(cls, data: Any) -> Any:
        """Stored and older clients' ``super_mode`` is the coordinator option."""
        if isinstance(data, dict) and "super_mode" in data:
            data = dict(data)
            old = data.pop("super_mode")
            data.setdefault("coordinator", bool(old))
        return data

    @property
    def role(self) -> Role:
        if self.manager:
            return "manager"
        return "coordinator" if self.coordinator else "plain"


class AgentNode(DomainModel):
    id: str
    kind: Literal["agent"] = "agent"
    name: str
    # The dashboard project the node belongs to (PLAN.md 11.3); empty only before the graph
    # service assigned one.
    project: str = ""
    parent: str | None = None
    position: Position = Field(default_factory=Position)
    # The preset it started from: its look on the canvas, nothing else (PLAN.md 6.2).
    preset: str | None = None
    # False only for agents stored before presets became starting values: their preset's
    # skills, rank and spawn limit are copied once (``PresetService.settle``).
    preset_applied: bool = False
    role_instructions: str = ""
    runtime: str = "fake"
    runtime_options: dict[str, Any] = Field(default_factory=dict)
    runtime_ref: str | None = None
    agent_cli: str = "claude"
    # Model the CLI runs with (PLAN.md 11.11); null is the CLI's default.
    model: str | None = None
    # Thinking level, the same scale for every vendor (``modelcatalog.thinking``); it stays when
    # the provider or model changes. Null: the CLI's default.
    thinking: Thinking | None = None
    # The effort stage of ``agent_cli`` and ``model`` that ``thinking`` comes to, what the CLI
    # is sent; the dashboard derives it. Null: the CLI's default.
    effort: str | None = None
    # True: ``agent_cli`` and ``model`` follow the nearest enclosing group that sets them, else
    # the project's, else the dashboard's (``settings.inherit``), ``thinking_inherited`` the
    # same for ``thinking``; rewritten when one of those changes. Null: stored before, settled
    # at startup.
    model_inherited: bool | None = None
    thinking_inherited: bool | None = None
    unrestricted: bool = False
    options: AgentOptions = Field(default_factory=AgentOptions)
    capabilities: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    bridge_targets: list[str] = Field(default_factory=list)
    state: AgentState = "created"
    # Last session id reported by the runtime, used to resume after a restart.
    session_id: str | None = None
    session_cli: str | None = None
    # Why the agent is in state ``error`` (a failed start, or its process died); cleared by
    # the next successful start. Shown on the card and in the inspector.
    error: str | None = None


class GroupNode(DomainModel):
    id: str
    kind: Literal["group"] = "group"
    name: str
    project: str = ""
    parent: str | None = None
    position: Position = Field(default_factory=Position)
    skills: list[str] = Field(default_factory=list)
    # Provider and model, and thinking level, for the inheriting agents inside; null: the
    # enclosing group's, else the project's. ``model`` counts only with ``agent_cli``.
    agent_cli: str | None = None
    model: str | None = None
    thinking: Thinking | None = None


Node = Annotated[AgentNode | GroupNode, Field(discriminator="kind")]
AnyNode = AgentNode | GroupNode


ChannelDirection = Literal["both", "one_way"]


class ChannelOptions(DomainModel):
    """Options of a channel (PLAN.md 11.9). An open record: unknown keys are kept, so later
    options need no migration."""

    model_config = ConfigDict(extra="allow", json_schema_serialization_defaults_required=True)

    # ``one_way``: each edge delivers from its ``a`` end to its ``b`` end only (PLAN.md 11.9).
    direction: ChannelDirection = "both"
    # Whether messages on the channel may carry files.
    files: bool = True
    # Total size of the files of one message, in MB (10^6 bytes).
    max_file_mb: int = Field(default=20, ge=1, le=1000)
    # A paused channel keeps its edges and delivers nothing (was ``Channel.open``).
    paused: bool = False


class Channel(DomainModel):
    id: str
    name: str
    kind: ChannelKind = "static"
    # Mirrors ``not options.paused`` (kept for older clients and stored rows).
    open: bool = True
    # Agent (a coordinator or manager) that opened a dynamic channel, else null.
    opened_by: str | None = None
    # A dynamic channel closes at this time (ISO 8601, UTC): its opener chose up to
    # ``DYNAMIC_MAX_MINUTES`` and reopens it to go on. Null on drawn (static) channels.
    expires_at: str | None = None
    # The project the channel belongs to (its opener's for a dynamic channel).
    project: str = ""
    # For a cross-project channel (PLAN.md 11.3): the other project it reaches into.
    peer_project: str | None = None
    options: ChannelOptions = Field(default_factory=ChannelOptions)

    @model_validator(mode="before")
    @classmethod
    def _migrate_open(cls, data: Any) -> Any:
        """A stored or sent ``open: false`` without ``options.paused`` means paused."""
        if isinstance(data, dict) and data.get("open") is False:
            options = data.get("options")
            if not isinstance(options, dict) or "paused" not in options:
                data = dict(data)
                data["options"] = {**(options if isinstance(options, dict) else {}), "paused": True}
        return data

    @model_validator(mode="after")
    def _sync_open(self) -> Channel:
        self.open = not self.options.paused
        return self

    def set_paused(self, paused: bool) -> None:
        self.options.paused = paused
        self.open = not paused

    @property
    def one_way(self) -> bool:
        return self.options.direction == "one_way"


class NodeEndpoint(DomainModel):
    node: str


class PortEndpoint(DomainModel):
    # The channel id; the port belongs to the group that is the edge's scope.
    port: str


Endpoint = NodeEndpoint | PortEndpoint


class Edge(DomainModel):
    id: str
    channel: str
    scope: str | None = None
    a: Endpoint
    b: Endpoint


class Port(DomainModel):
    """Derived: group ``group`` has a port for ``channel`` (never stored)."""

    group: str
    channel: str
    channel_name: str
    # True when at least one edge inside the group attaches to the port.
    connected: bool


class ForeignNode(DomainModel):
    """A node of another project at the end of a cross-project channel; the canvas shows it
    as a border marker naming the node and its project."""

    id: str
    name: str
    kind: NodeKind
    project: str
    project_name: str


class Network(DomainModel):
    # The project shown (every node, channel and edge below belongs to it, except the ends in
    # ``foreign`` of cross-project channels).
    project: str = ""
    nodes: list[Node]
    channels: list[Channel]
    edges: list[Edge]
    ports: list[Port]
    # node id -> hierarchy level (0 at the top)
    levels: dict[str, int]
    foreign: list[ForeignNode] = Field(default_factory=list)
    # Edge id -> messages that went over it; edges without one, and dynamic ones, are missing.
    traffic: dict[str, int] = Field(default_factory=dict)
