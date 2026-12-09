"""Subagents (PLAN.md 11.4): helpers an agent spawns inside its own task.

A subagent is shown on the canvas as a node of kind ``subagent`` attached to its parent agent,
but it is not part of the graph: it is stored by the subagent service (``sessions/subagents``),
so scopes, channel membership, broadcasts and manager operations never see it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agent_dashboard.domain.base import DomainModel

# ``waiting``: a permission request of the subagent waits for the user.
SubagentState = Literal["working", "waiting", "finished", "failed"]
# A message from the user to a subagent goes through its parent (PLAN.md 11.4.1):
# ``queued`` in the parent's prompt queue, ``handed_over`` to the parent (steered into its running
# turn, or its turn started with it), ``forwarded`` when the subagent received it from the
# parent, ``failed`` when it could not be handed over.
RelayState = Literal["queued", "handed_over", "forwarded", "failed"]

LIVE_SUBAGENT_STATES: frozenset[str] = frozenset({"working", "waiting"})


class SubagentRelay(DomainModel):
    id: str
    text: str
    state: RelayState
    # ``steering`` (into the parent's running turn) or ``prompt`` (the parent's queue).
    via: Literal["steering", "prompt", "direct"]
    created_at: str
    detail: str = ""


class SubagentNode(DomainModel):
    id: str
    kind: Literal["subagent"] = "subagent"
    # The agent whose task the subagent runs in (the top of a nested chain).
    parent_agent: str
    # The subagent that spawned this one, or null when the agent itself did.
    parent_subagent: str | None = None
    project: str = ""
    # The tool call of the parent that spawned it (Agent/Task), when known.
    spawned_by_call: str | None = None
    # Display title (the task's short description or the agent's name) and its role.
    title: str = "Subagent"
    description: str = ""
    # The instruction it got from its parent, and its final answer.
    prompt: str = ""
    result: str = ""
    error: str | None = None
    state: SubagentState = "working"
    background: bool = False
    # Whether the runtime can stop this subagent by itself (ACP subagent mode only).
    can_cancel: bool = False
    # Runtime reference (child session id or tool call id) and the id its parent addresses it by.
    ref: str = ""
    address: str | None = None
    started_at: str
    finished_at: str | None = None
    relays: list[SubagentRelay] = Field(default_factory=list)
    pending_permissions: list[dict] = Field(default_factory=list)
