"""Models of the bridge API (PLAN.md 7.2 and 8)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agent_dashboard.domain.base import DomainModel

BridgeState = Literal["Open", "Closed", "Unavailable", "Unknown"]

# Why the panel cannot (fully) work for an agent; "ok" when it can.
BridgeStatus = Literal[
    "ok",
    "not_installed",
    "no_targets",
    "not_terok",
    "no_runtime",
    "no_task",
    "not_running",
    "not_provisioned",
    "error",
]


class ProjectBridgeRequest(DomainModel):
    """Turn the bridge (client kit mount and Shield grant) of a dashboard-provisioned project
    on or off."""

    enabled: bool
    # The agent whose panel was used: its container is recreated now when it runs.
    agent: str | None = None


class ProjectBridgeResult(DomainModel):
    enabled: bool
    # project.yml changed (false when it already was as asked, or not provisioned yet).
    changed: bool = False
    # Agents whose container was recreated now, and those recreated at their next start.
    recreated: list[str] = Field(default_factory=list)
    marked: list[str] = Field(default_factory=list)
    detail: str = ""


class FactorRequest(DomainModel):
    """A second factor (OTP, password) for one target login. Used once, never stored."""

    factor: str = Field(min_length=1, max_length=256)


class BridgeTargets(DomainModel):
    available: bool
    detail: str = ""
    # The computeMCP gateway as this host reaches it, and its configuration file.
    gateway: str = ""
    config: str = ""
    version: str = ""
    # The client kit mounted into tasks is built.
    kit: bool = False
    targets: list[str] = Field(default_factory=list)


class TargetState(DomainModel):
    name: str
    # Shown state: the last reliable observation (flapping readings are held back).
    state: BridgeState = "Unknown"
    # The latest raw reading, which may differ from ``state`` while a reading is held back.
    observed: BridgeState = "Unknown"
    # When ``state`` was last confirmed by a reading, and its age in seconds at response time.
    confirmed_at: str | None = None
    age_s: float | None = None
    # Stored in the agent's ``bridge_targets``: kept open, opened while the task runs.
    wanted: bool = False
    # The agent holds a computeMCP client for this target (enrolled when ticked).
    enrolled: bool = False
    # The gateway's route state (disconnected, connecting, connected, failed).
    route: str = ""
    # The target needs a second factor before it connects; ``prompt`` says for what.
    login: bool = False
    prompt: str = ""
    # The last error of the route or of opening it.
    error: str = ""


class AgentBridge(DomainModel):
    agent: str
    status: BridgeStatus
    detail: str = ""
    # A command or instruction for the user when the status asks for one.
    hint: str = ""
    project: str | None = None
    task_id: str | None = None
    container: str | None = None
    targets: list[TargetState] = Field(default_factory=list)
    checked_at: str | None = None
    # The agent's dashboard project, and whether the dashboard may set the bridge up for it
    # (a terok project it provisioned itself; an adopted one gets ``hint`` instead).
    project_id: str | None = None
    can_set_up: bool = False
    # The project's bridge switch is on (its terok project has the kit mount and the Shield
    # grant); with status ``not_provisioned`` this agent's container predates them.
    project_bridge: bool = False
    # Always shown: MCP servers reach a running agent session only after a restart.
    restart_note: str = (
        "An agent session gets the MCP server of a newly ticked target at its next start "
        "(restart the agent to use it now)."
    )
