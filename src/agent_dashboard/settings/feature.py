"""Dashboard-wide settings API. A project's overrides are part of the project
(``PATCH /api/projects/{id}``).

Also the guidance every agent gets (PLAN.md 9.8): the dashboard-wide text, then its project's,
as a section of the instructions the dashboard installs for every CLI alike, and the Claude
login that gives Claude agents a folder of their own (``runtime/terok/claude_login.py``).
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.settings import Settings
from agent_dashboard.graph.core import NotFound
from agent_dashboard.services import Services, ServicesDep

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
    if settings.guidance != before:
        await refresh_instructions(services)
    return settings


class ClaudeLoginStatus(DomainModel):
    # A token is stored: Claude agents start with a folder of their own.
    set: bool
    config_dir: str


class ClaudeLoginBody(DomainModel):
    token: str


def _login(services: Services):
    runtime = services.runtimes.get("terok") if "terok" in services.runtimes.names() else None
    login = getattr(runtime, "claude_login", None)
    if login is None:
        raise HTTPException(404, "the terok runtime is not available")
    return login


@router.get("/api/settings/claude-login", response_model=ClaudeLoginStatus)
async def get_claude_login(services: ServicesDep) -> ClaudeLoginStatus:
    from agent_dashboard.runtime.terok.claude_login import CONFIG_DIR  # noqa: PLC0415

    login = _login(services)
    return ClaudeLoginStatus(
        set=await asyncio.to_thread(login.token) is not None, config_dir=CONFIG_DIR
    )


@router.put("/api/settings/claude-login", response_model=ClaudeLoginStatus)
async def put_claude_login(body: ClaudeLoginBody, services: ServicesDep) -> ClaudeLoginStatus:
    """Store the token of ``claude setup-token``. Agents started (or restarted) afterwards
    run Claude in a folder of their own; it is never shown again."""
    try:
        await asyncio.to_thread(_login(services).set, body.token)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return await get_claude_login(services)


@router.delete("/api/settings/claude-login", response_model=ClaudeLoginStatus)
async def delete_claude_login(services: ServicesDep) -> ClaudeLoginStatus:
    await asyncio.to_thread(_login(services).clear)
    return await get_claude_login(services)
