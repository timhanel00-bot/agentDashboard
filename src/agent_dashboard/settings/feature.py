"""Dashboard-wide settings API. A project's overrides are part of the project
(``PATCH /api/projects/{id}``)."""

from __future__ import annotations

from fastapi import APIRouter

from agent_dashboard.domain.settings import Settings
from agent_dashboard.services import ServicesDep

router = APIRouter(tags=["settings"])


@router.get("/api/settings", response_model=Settings)
async def get_settings(services: ServicesDep) -> Settings:
    return services.settings.general()


@router.put("/api/settings", response_model=Settings)
async def put_settings(body: Settings, services: ServicesDep) -> Settings:
    settings = services.settings.save(body)
    for project in services.projects.list():  # their effective settings changed
        services.bus.publish("project.updated", services.projects.view(project))
    return settings
