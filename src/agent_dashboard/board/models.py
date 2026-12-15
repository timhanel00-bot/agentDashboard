"""Task items of the Tasks board and what the board view shows of them (PLAN.md 11.17)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.graph import AgentState, Role

TaskOrigin = Literal["user", "observed"]
TaskState = Literal["todo", "staffing", "running", "review", "done"]
OPEN_STATES: frozenset[str] = frozenset({"todo", "staffing", "running", "review"})
WarningCode = Literal["no_agents", "no_lead", "over_limit", "lead_stopped"]

USER = "user"


class Milestone(DomainModel):
    id: str
    text: str
    # ``user`` or the agent that noted it.
    by: str
    at: str
    percent: int | None = None


class CleanupPlan(DomainModel):
    """What removing a finished item's team deletes (PLAN.md 11.17), computed from the graph."""

    # The item's group, deleted with everything inside it; null when there is none or when a
    # member inside is also in another open item (then its other agents go one by one).
    group: str | None = None
    group_agents: list[str] = Field(default_factory=list)
    group_groups: int = 0
    # Members deleted one by one: outside the group, or inside a group that stays.
    agents: list[str] = Field(default_factory=list)
    # Members that are also in another open item: they stay.
    kept: list[str] = Field(default_factory=list)

    def empty(self) -> bool:
        return self.group is None and not self.agents

    def key(self) -> tuple:
        """What the user agreed to, independent of order."""
        return (
            self.group,
            sorted(self.group_agents),
            self.group_groups,
            sorted(self.agents),
            sorted(self.kept),
        )


class CleanupAsk(DomainModel):
    """The open question to the user whether to remove a finished item's team."""

    # The attention item of kind ``cleanup`` and the agent in whose name it was raised.
    attention: str
    agent: str
    plan: CleanupPlan


class TaskItem(DomainModel):
    id: str
    title: str
    description: str = ""
    # ``observed``: put on the board by an agent with ``tasks.observe`` for work in manual mode.
    origin: TaskOrigin = "user"
    # ``user`` or the agent id that raised it.
    created_by: str = USER
    # Null while the item is in To do.
    project: str | None = None
    # The group node of its team, null in To do (and for observed items).
    group: str | None = None
    # Members outside the group: a shared repo controller, or every member of an observed item.
    agents: list[str] = Field(default_factory=list)
    state: TaskState = "todo"
    difficulty: int | None = Field(None, ge=1, le=5)
    difficulty_by: str | None = None
    # 1 (low) to 5 (urgent): how soon it matters. Set by the user or an agent with
    # tasks.observe (the orchestrator); what the user set no agent changes.
    priority: int | None = Field(None, ge=1, le=5)
    priority_by: str | None = None
    # Who wrote the title and the description: what the user wrote no agent overwrites.
    title_by: str = USER
    description_by: str | None = None
    # Null: no limit. Agents spawning into the group are refused beyond it; the user is warned.
    max_agents: int | None = Field(None, ge=1, le=64)
    autostart: bool = True
    # The agent leading it now (null before the start) and the user's choice (null: automatic).
    lead: str | None = None
    lead_pin: str | None = None
    progress: int | None = Field(None, ge=0, le=100)
    milestones: list[Milestone] = Field(default_factory=list)
    order: float = 0
    # Whether the board created the group (an empty one goes again when the item returns to To
    # do); an adopted group always stays.
    created_group: bool = False
    created_at: str
    started_at: str | None = None
    done_at: str | None = None
    # Asked when the lead (or an observer) reported the item done; null when nothing is asked.
    cleanup: CleanupAsk | None = None


class TaskMember(DomainModel):
    id: str
    name: str
    preset: str | None
    state: AgentState
    # ``worker``, ``mid-level`` or ``top-level`` (``domain/ranks.py``).
    tier: str
    role: Role
    lead: bool
    # Other open items this agent is a member of.
    other_tasks: list[str] = Field(default_factory=list)


class TaskMetrics(DomainModel):
    agents: int
    messages: int
    # Estimates from the members' context readings (``board/tokens.py``), not a bill: the tokens
    # their models read (each call reads the whole context again), the model calls, and the
    # tokens that entered a context for the first time.
    tokens: int
    calls: int
    tokens_new: int


class TaskView(TaskItem):
    members: list[TaskMember]
    metrics: TaskMetrics
    # Open attention items of members.
    attention: int
    warnings: list[WarningCode]
    group_name: str | None = None
    # Name of the agent that raised an observed item (null for the user's own).
    created_by_name: str | None = None


class BoardGroup(DomainModel):
    id: str
    name: str
    agents: int


class BoardProject(DomainModel):
    id: str
    name: str
    # Top-level groups without an open item: what a to-do can adopt.
    groups: list[BoardGroup]


class Board(DomainModel):
    tasks: list[TaskView]
    projects: list[BoardProject]


class LogMember(DomainModel):
    name: str
    preset: str | None = None
    lead: bool = False


class LogEntry(DomainModel):
    """The log book (PLAN.md 11.17): what a finished item was, kept when it is closed. It
    outlives the item, its team and its project; closing a reopened item again rewrites it."""

    id: str  # the item's id
    title: str
    description: str = ""
    origin: TaskOrigin = "user"
    created_by_name: str | None = None
    project: str | None = None
    project_name: str | None = None
    group_name: str | None = None
    members: list[LogMember] = Field(default_factory=list)
    difficulty: int | None = None
    difficulty_by: str | None = None
    priority: int | None = None
    priority_by: str | None = None
    progress: int | None = None
    milestones: list[Milestone] = Field(default_factory=list)
    metrics: TaskMetrics | None = None
    created_at: str
    started_at: str | None = None
    done_at: str
    # How often it was closed (reopened and closed again counts once more).
    closed: int = 1


class LogPage(DomainModel):
    entries: list[LogEntry]
    total: int


# ---------------------------------------------------------------------- requests


class TaskCreate(DomainModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=20_000)
    difficulty: int | None = Field(None, ge=1, le=5)
    priority: int | None = Field(None, ge=1, le=5)
    max_agents: int | None = Field(None, ge=1, le=64)
    autostart: bool = True
    # Straight onto a project's lane (a new group is created) instead of To do.
    project: str | None = None


class TaskPatch(DomainModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = Field(None, max_length=20_000)
    difficulty: int | None = Field(None, ge=1, le=5)
    priority: int | None = Field(None, ge=1, le=5)
    max_agents: int | None = Field(None, ge=1, le=64)
    autostart: bool | None = None
    lead_pin: str | None = None
    order: float | None = None
    agents: list[str] | None = Field(None, max_length=64)


class AssignRequest(DomainModel):
    project: str | None = None
    group: str | None = None


class JoinedRequest(DomainModel):
    agent: str


class TellRequest(DomainModel):
    text: str = Field(min_length=1, max_length=20_000)


class CloseRequest(DomainModel):
    stop_agents: bool = False


class CleanupRequest(DomainModel):
    # Agreed to the 409 ``needs_confirm`` question (the team differs from what was asked).
    confirm: bool = False


class TrackRequest(DomainModel):
    group: str


class TaskCleaned(DomainModel):
    task: TaskView
    # Nodes deleted with the team.
    removed: list[str] = Field(default_factory=list)


class TaskRemoved(DomainModel):
    id: str
    # Nodes deleted with the item's group.
    removed: list[str] = Field(default_factory=list)
