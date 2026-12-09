"""Attention backend (PLAN.md 11.1): service ``attention`` and its endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from agent_dashboard.attention.service import AttentionService
from agent_dashboard.domain.messages import AttentionItem
from agent_dashboard.events import Event
from agent_dashboard.services import Services, ServicesDep

router = APIRouter(tags=["attention"])


def register(services: Services) -> None:
    def project_of(agent_id: str) -> str:
        try:
            return services.graph.get_node(agent_id).project
        except Exception:  # noqa: BLE001 - a deleted agent has no project any more
            return ""

    service = AttentionService(services.store, services.bus, project_of)
    services.provide("attention", service)

    def on_node_deleted(event: Event) -> None:
        node_id = (event.data or {}).get("id")
        if node_id:
            service.resolve_for_agent(node_id)

    services.bus.subscribe("node.deleted", on_node_deleted)


@router.get("/api/attention", response_model=list[AttentionItem])
async def list_attention(
    services: ServicesDep,
    open_only: bool = True,
    agent: str | None = None,
    limit: int = 500,
    project: str | None = None,
) -> list[AttentionItem]:
    """Items of one project when ``project`` is given (the UI always gives it)."""
    service: AttentionService = services.get("attention")
    return service.list(
        open_only=open_only, agent=agent, limit=min(max(limit, 1), 5000), project=project
    )


@router.post("/api/attention/{item_id}/resolve", response_model=AttentionItem)
async def resolve_attention(item_id: str, services: ServicesDep) -> AttentionItem:
    service: AttentionService = services.get("attention")
    return service.resolve(item_id)
