"""Presets REST API (PLAN.md sections 8 and 11.1) and the automatic orchestrator.

At startup the orchestrator is created when the network has no nodes. Set
``AGENT_DASHBOARD_AUTO_ORCHESTRATOR=0`` to turn that off (the shared test fixtures do, so tests
of other packages start from an empty network).
"""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from agent_dashboard.domain.graph import AgentNode, Position
from agent_dashboard.presets import operations  # noqa: F401 - registers the control operations
from agent_dashboard.presets.loader import Preset, PresetLibrary
from agent_dashboard.presets.logo import HEADERS
from agent_dashboard.presets.service import PresetService
from agent_dashboard.presets.writer import PresetWrite
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)
router = APIRouter(tags=["presets"])


class InstantiateRequest(BaseModel):
    position: Position = Field(default_factory=Position)
    parent: str | None = None
    name: str | None = None
    # Null means the preset's runtime, else the registry default.
    runtime: str | None = None
    runtime_options: dict[str, Any] | None = None
    # Project of the new agent (null: the parent group's, else the first project).
    project: str | None = None


class PresetOrder(BaseModel):
    # The palette from top to bottom: preset ids, and ":blank" for the blank agent.
    order: list[str] = Field(max_length=1000)


class BootstrapResult(BaseModel):
    # The orchestrator that was created, or null when the network already had nodes.
    created: AgentNode | None


def register(services: Services) -> None:
    services.provide("presets", PresetService(services, PresetLibrary(services.config.presets_dir)))


def auto_orchestrator_enabled() -> bool:
    return os.environ.get("AGENT_DASHBOARD_AUTO_ORCHESTRATOR", "1") not in ("0", "false", "no")


async def startup(services: Services) -> None:
    try:
        services.get("presets").settle()
    except Exception:
        log.exception("could not copy preset values into older agents")
    if not auto_orchestrator_enabled():
        return
    try:
        for project in services.projects.list():
            created = services.get("presets").ensure_orchestrator(project.id)
            if created:
                log.info("created orchestrator %s in project %s", created.id, project.name)
    except Exception:
        log.exception("could not create the orchestrator")


def _presets(services: Services) -> PresetService:
    return services.get("presets")


@router.get("/api/presets", response_model=list[Preset])
async def list_presets(services: ServicesDep) -> list[Preset]:
    return _presets(services).all()


# Not below /api/presets: "order" could be the id of a preset.
@router.get("/api/preset-order", response_model=PresetOrder)
async def preset_order(services: ServicesDep) -> PresetOrder:
    return PresetOrder(order=_presets(services).order())


@router.put("/api/preset-order", response_model=PresetOrder)
async def set_preset_order(body: PresetOrder, services: ServicesDep) -> PresetOrder:
    return PresetOrder(order=_presets(services).set_order(body.order))


@router.get("/api/presets/{preset_id}", response_model=Preset)
async def get_preset(preset_id: str, services: ServicesDep) -> Preset:
    return _presets(services).get(preset_id)


@router.post("/api/presets", response_model=Preset, status_code=201)
async def create_preset(body: PresetWrite, services: ServicesDep) -> Preset:
    """Save a user preset; its id is made from its name."""
    return _presets(services).create(body)


@router.put("/api/presets/{preset_id}", response_model=Preset)
async def update_preset(preset_id: str, body: PresetWrite, services: ServicesDep) -> Preset:
    """Replace a user preset, or save an own version of a built-in one. Agents made from it
    before stay as they are."""
    return _presets(services).update(preset_id, body)


@router.delete("/api/presets/{preset_id}", status_code=204)
async def delete_preset(preset_id: str, services: ServicesDep) -> None:
    _presets(services).delete(preset_id)


@router.get("/api/presets/{preset_id}/logo", response_class=Response)
async def preset_logo(preset_id: str, services: ServicesDep) -> Response:
    content, media_type = _presets(services).logo(preset_id)
    return Response(
        content,
        media_type=media_type,
        # ``Preset.logo`` names another URL once the file changes.
        headers={**HEADERS, "Cache-Control": "private, max-age=86400"},
    )


@router.post("/api/presets/{preset_id}/instantiate", response_model=AgentNode, status_code=201)
async def instantiate_preset(
    preset_id: str, body: InstantiateRequest, services: ServicesDep
) -> AgentNode:
    return _presets(services).instantiate(
        preset_id,
        name=body.name,
        parent=body.parent,
        position=body.position,
        runtime=body.runtime,
        runtime_options=body.runtime_options,
        project=body.project,
    )


@router.post("/api/presets/bootstrap", response_model=BootstrapResult)
async def bootstrap(services: ServicesDep, project: str | None = None) -> BootstrapResult:
    """Create the orchestrator if the project (default: the first) is empty."""
    return BootstrapResult(created=_presets(services).ensure_orchestrator(project))
