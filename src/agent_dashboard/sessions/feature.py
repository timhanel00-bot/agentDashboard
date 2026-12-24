"""Agent lifecycle and session API (PLAN.md section 8, Agents and Sessions)."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.sessions import PromptSource, QueueEntry, TranscriptEntry
from agent_dashboard.runtime.base import SlashCommand
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.sessions.service import AgentStatus

router = APIRouter(tags=["agents"])


class PromptRequest(BaseModel):
    text: str
    source: PromptSource = "user"
    # ``queue`` (the default) waits for the running turn; ``command`` cancels it and runs first.
    mode: Literal["queue", "command"] = "queue"


class PermissionResponse(BaseModel):
    request_id: str
    choice: str


def register(services: Services) -> None:
    async def raise_died(agent_id: str, message: str) -> None:
        # Looked up at call time: the attention package may not be loaded.
        try:
            attention = services.get("attention")
        except LookupError:
            return
        attention.raise_item(agent_id, "error", message)

    async def started(agent: AgentNode) -> None:
        # The agent runs again: what kept it from starting is over.
        try:
            attention = services.get("attention")
        except LookupError:
            return
        for item in attention.list(agent=agent.id):
            if item.kind == "error" and item.summary.startswith("start failed: "):
                attention.resolve(item.id)

    services.sessions.on_started.append(started)
    services.sessions.on_session_died.append(raise_died)
    services.sessions.on_start_failed.append(raise_died)


async def startup(services: Services) -> None:
    # Re-attach in the background: a runtime's status call may be slow.
    services.extras["_sessions_resume"] = asyncio.create_task(services.sessions.resume_all())


async def shutdown(services: Services) -> None:
    task = services.extras.pop("_sessions_resume", None)
    if task and not task.done():
        task.cancel()


@router.post("/api/agents/{agent_id}/start", response_model=AgentNode)
async def start_agent(agent_id: str, services: ServicesDep) -> AgentNode:
    return await services.sessions.start_agent(agent_id)


@router.post("/api/agents/{agent_id}/stop", response_model=AgentNode)
async def stop_agent(agent_id: str, services: ServicesDep) -> AgentNode:
    return await services.sessions.stop_agent(agent_id)


@router.post("/api/agents/{agent_id}/restart", response_model=AgentNode)
async def restart_agent(agent_id: str, services: ServicesDep) -> AgentNode:
    return await services.sessions.restart_agent(agent_id)


@router.get("/api/agents/{agent_id}/status", response_model=AgentStatus)
async def agent_status(agent_id: str, services: ServicesDep) -> AgentStatus:
    return await services.sessions.status(agent_id)


@router.get("/api/agents/{agent_id}/transcript", response_model=list[TranscriptEntry])
async def transcript(
    agent_id: str, services: ServicesDep, after: int = 0, limit: int = 500
) -> list[TranscriptEntry]:
    services.graph.get_agent(agent_id)
    return services.sessions.transcript(agent_id, after=after, limit=min(limit, 5000))


@router.post("/api/agents/{agent_id}/prompt", response_model=QueueEntry, status_code=202)
async def prompt(agent_id: str, body: PromptRequest, services: ServicesDep) -> QueueEntry:
    if body.mode == "command":
        return await services.sessions.command(agent_id, body.text, body.source)
    return services.sessions.enqueue(agent_id, body.text, body.source)


@router.get("/api/agents/{agent_id}/commands", response_model=list[SlashCommand])
async def commands(agent_id: str, services: ServicesDep) -> list[SlashCommand]:
    """The slash commands the agent's CLI announced; empty while it is not running. The user's
    prompt ``/<name> [args]`` goes to the CLI unchanged; other sources never run one."""
    services.graph.get_agent(agent_id)
    session = services.sessions.session(agent_id)
    return session.slash_commands() if session is not None else []


@router.get("/api/agents/{agent_id}/queue", response_model=list[QueueEntry])
async def get_queue(agent_id: str, services: ServicesDep) -> list[QueueEntry]:
    return services.sessions.queue(agent_id)


@router.delete("/api/agents/{agent_id}/queue/{entry_id}", status_code=204)
async def remove_queued(agent_id: str, entry_id: str, services: ServicesDep) -> None:
    services.sessions.remove_queued(agent_id, entry_id)


@router.post("/api/agents/{agent_id}/cancel", status_code=204)
async def cancel(agent_id: str, services: ServicesDep) -> None:
    await services.sessions.cancel(agent_id)


@router.post("/api/agents/{agent_id}/permission", status_code=204)
async def permission(agent_id: str, body: PermissionResponse, services: ServicesDep) -> None:
    await services.sessions.respond_permission(agent_id, body.request_id, body.choice)


@router.post("/api/agents/{agent_id}/compact", status_code=204)
async def compact(agent_id: str, services: ServicesDep) -> None:
    await services.sessions.compact(agent_id)
