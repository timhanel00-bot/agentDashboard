"""Dashboard-wide settings API. A project's overrides are part of the project
(``PATCH /api/projects/{id}``).

Also the guidance every agent gets (PLAN.md 9.8): the dashboard-wide text, then its project's,
as a section of the instructions the dashboard installs for every CLI alike, and the Claude
login that gives Claude agents a folder of their own (``runtime/terok/claude_login.py``).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.settings import Settings
from agent_dashboard.graph.core import NotFound
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.settings import inherit

router = APIRouter(tags=["settings"])
log = logging.getLogger(__name__)


def guidance(services: Services, agent: AgentNode) -> str | None:
    """The dashboard-wide guidance, then the project's: what the user wants of every agent."""
    parts = []
    general = services.settings.general().guidance.strip()
    if general:
        parts.append("## Guidance for every agent\n\n" + general)
    if agent.project:
        try:
            project = services.projects.get(agent.project)
        except NotFound:
            project = None
        if project is not None and project.guidance.strip():
            parts.append(
                f"## Guidance for the project {project.name}\n\n{project.guidance.strip()}"
            )
    return "\n\n".join(parts) or None


async def refresh_instructions(services: Services, project: str | None = None) -> None:
    """Install the instructions again for running agents (of ``project``, else all); the CLI
    reads them when its session starts next."""
    for node in services.graph.load().nodes.values():
        if not isinstance(node, AgentNode) or (project is not None and node.project != project):
            continue
        if not services.sessions.is_running(node.id):
            continue
        try:
            await services.sessions.reinstall_instructions(node.id)
        except Exception:  # noqa: BLE001 - one agent's runtime must not stop the others
            log.exception("reinstalling the instructions of %s failed", node.id)


def register(services: Services) -> None:
    # First after the role: guidance frames everything the other sections say.
    services.sessions.instruction_providers.insert(0, lambda agent: guidance(services, agent))


@router.get("/api/settings", response_model=Settings)
async def get_settings(services: ServicesDep) -> Settings:
    return services.settings.general()


@router.put("/api/settings", response_model=Settings)
async def put_settings(body: Settings, services: ServicesDep) -> Settings:
    before = services.settings.general().guidance
    settings = services.settings.save(body)
    for project in services.projects.list():  # their effective settings changed
        services.bus.publish("project.updated", services.projects.view(project))
    inherit.reapply(services)
    if settings.guidance != before:
        await refresh_instructions(services)
    return settings


async def startup(services: Services) -> None:
    try:
        inherit.settle(services)
    except Exception:
        log.exception("could not settle which agents inherit their model")
