"""Plan mode: an agent whose ``options.plan_mode`` is set starts every session in its CLI's own
plan mode (Claude Code, Codex, OpenCode; the runtimes set it at start). It comes from the
preset or is set per agent; groups, project and dashboard have no default for it.

``POST /api/agents/{id}/plan/apply`` switches a running session to the stored value."""

from __future__ import annotations

import logging

from fastapi import APIRouter

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.services import ServicesDep

log = logging.getLogger(__name__)
router = APIRouter(tags=["plan mode"])


class PlanApplyResult(DomainModel):
    applied: bool
    detail: str


@router.post("/api/agents/{agent_id}/plan/apply", response_model=PlanApplyResult)
async def apply_plan(agent_id: str, services: ServicesDep) -> PlanApplyResult:
    agent = services.graph.get_agent(agent_id)
    on = agent.options.plan_mode
    session = services.sessions.session(agent_id)
    if session is None:
        return PlanApplyResult(applied=False, detail="not running; applies at the next start")
    try:
        applied = await session.set_plan(on)
    except Exception as exc:  # noqa: BLE001 - a failed switch leaves the session as it was
        log.warning("switching plan mode of %s failed: %s", agent_id, exc)
        applied = False
    if applied:
        state = "entered" if on else "left"
        return PlanApplyResult(applied=True, detail=f"Plan mode {state} in the running session.")
    return PlanApplyResult(
        applied=False,
        detail="the running session cannot switch plan mode; applies at the next start",
    )
