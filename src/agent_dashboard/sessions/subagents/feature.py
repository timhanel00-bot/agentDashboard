"""Subagent API (PLAN.md 11.4): list, transcript, permissions, stop, message through the parent."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from agent_dashboard.domain.sessions import TranscriptEntry
from agent_dashboard.domain.subagents import SubagentNode, SubagentRelay
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.sessions.subagents.service import SubagentService

router = APIRouter(tags=["subagents"])


class SubagentPermission(BaseModel):
    request_id: str
    choice: str


class SubagentMessage(BaseModel):
    text: str


def register(services: Services) -> None:
    service = SubagentService(services)
    services.provide("subagents", service)
    services.sessions.subagents = service
    service.end_all_stale()  # no session runs before startup


def _service(services: Services) -> SubagentService:
    return services.get("subagents")


@router.get("/api/subagents", response_model=list[SubagentNode])
async def list_subagents(
    services: ServicesDep, project: str | None = None, agent: str | None = None
) -> list[SubagentNode]:
    return _service(services).list(project=project, agent=agent)


@router.get("/api/subagents/{sub_id}", response_model=SubagentNode)
async def get_subagent(sub_id: str, services: ServicesDep) -> SubagentNode:
    return _service(services).get(sub_id)


@router.get("/api/subagents/{sub_id}/transcript", response_model=list[TranscriptEntry])
async def subagent_transcript(
    sub_id: str, services: ServicesDep, after: int = 0, limit: int = 2000
) -> list[TranscriptEntry]:
    return _service(services).transcript(sub_id, after=after, limit=min(limit, 5000))


@router.post("/api/subagents/{sub_id}/permission", response_model=SubagentNode)
async def subagent_permission(
    sub_id: str, body: SubagentPermission, services: ServicesDep
) -> SubagentNode:
    return await _service(services).respond_permission(sub_id, body.request_id, body.choice)


@router.post("/api/subagents/{sub_id}/cancel", response_model=SubagentNode)
async def cancel_subagent(sub_id: str, services: ServicesDep) -> SubagentNode:
    return await _service(services).cancel(sub_id)


@router.post("/api/subagents/{sub_id}/message", response_model=SubagentRelay, status_code=202)
async def message_subagent(
    sub_id: str, body: SubagentMessage, services: ServicesDep
) -> SubagentRelay:
    """Relayed through the parent agent (there is no direct line, PLAN.md 11.4.1)."""
    return await _service(services).send_message(sub_id, body.text)
