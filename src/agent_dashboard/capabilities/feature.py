"""Control service registration, capability list and audit endpoints (PLAN.md 6.1, 11.1)."""

from __future__ import annotations

from fastapi import APIRouter

from agent_dashboard.capabilities.operations import OPERATIONS
from agent_dashboard.capabilities.registry import CAPABILITIES, effective_capabilities
from agent_dashboard.capabilities.service import AuditEntry, ControlService
from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.services import Services, ServicesDep

router = APIRouter(tags=["capabilities"])


class OperationInfo(DomainModel):
    name: str
    summary: str
    # argument name -> {type, required, description}
    args: dict[str, dict]


class CapabilityInfo(DomainModel):
    id: str
    description: str
    operations: list[OperationInfo]


def register(services: Services) -> None:
    services.provide("control", ControlService(services))
    services.sessions.instruction_providers.append(control_instructions)


def control_instructions(agent: AgentNode) -> str:
    """The role section: which control operations this agent may call."""
    usable = effective_capabilities(agent)
    held = [c for c in CAPABILITIES if c in usable]
    if not held:
        return (
            "## Control operations\n\n"
            "You hold no control capabilities: you work through messages only. If a task needs "
            "the network changed (a new agent, a channel, a setting), ask the agent you report "
            "to, or raise a blocker for the user."
        )
    lines = [
        "## Control operations",
        "",
        f"You hold these capabilities: {', '.join(held)}"
        + (" (as a manager)." if agent.options.manager else "."),
        "Operations that target a node work only inside your scope (your siblings and",
        "everything inside sibling groups), never on yourself or on a node that holds more than",
        "you.",
        "Call an operation with `anet ctl <operation> '<json arguments>'`; the reply is JSON.",
        "A refused or invalid request returns an error that says what to fix. Every request is",
        "audited. `anet ctl control.list` shows the operations with their arguments.",
        "",
    ]
    for op in OPERATIONS.values():
        if op.capability in held or (op.available is not None and op.usable_by(agent, held)):
            args = ", ".join(
                f"{name}{'' if spec['required'] else '?'}"
                for name, spec in op.usage()["args"].items()
            )
            lines.append(f"- `{op.name}` {{{args}}}: {op.summary}")
    return "\n".join(lines)


@router.get("/api/capabilities", response_model=list[CapabilityInfo])
async def list_capabilities() -> list[CapabilityInfo]:
    """All capabilities with descriptions and the control operations each one allows."""
    result = []
    for cap, description in CAPABILITIES.items():
        ops = [
            OperationInfo(name=op.name, summary=op.summary, args=op.usage()["args"])
            for op in OPERATIONS.values()
            if op.capability == cap
        ]
        result.append(CapabilityInfo(id=cap, description=description, operations=ops))
    return result


@router.get("/api/control/audit", response_model=list[AuditEntry])
async def control_audit(
    services: ServicesDep, agent: str | None = None, outcome: str | None = None, limit: int = 200
) -> list[AuditEntry]:
    """Read-only audit log of control requests, newest first."""
    control: ControlService = services.get("control")
    return control.audit(agent=agent, outcome=outcome, limit=limit)
