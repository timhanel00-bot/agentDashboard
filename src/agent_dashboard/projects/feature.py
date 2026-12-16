"""Projects REST API (PLAN.md 11.3). The service itself is core (``services.projects``)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from agent_dashboard.domain.projects import (
    BindingPreview,
    BindingRequest,
    BindingTarget,
    ProjectCreate,
    ProjectDeletePreview,
    ProjectOrder,
    ProjectPatch,
    ProjectView,
    RuntimeBinding,
)
from agent_dashboard.graph.core import GraphError
from agent_dashboard.runtime import RuntimeFailure
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.settings import inherit
from agent_dashboard.settings.feature import refresh_instructions

router = APIRouter(tags=["projects"])


class ProjectRemoved(BaseModel):
    removed: list[str]


def _views(services: Services) -> list[ProjectView]:
    return [services.projects.view(p) for p in services.projects.list()]


@router.get("/api/projects", response_model=list[ProjectView])
async def list_projects(services: ServicesDep) -> list[ProjectView]:
    return _views(services)


@router.post("/api/projects", response_model=ProjectView, status_code=201)
async def create_project(body: ProjectCreate, services: ServicesDep) -> ProjectView:
    """A new, blank dashboard with its own orchestrator."""
    project = services.projects.create(body.name, body.runtime, body.settings)
    presets = services.extras.get("presets")
    if presets is not None:
        presets.ensure_orchestrator(project.id)
    return services.projects.view(services.projects.get(project.id))


@router.get("/api/projects/{project_id}", response_model=ProjectView)
async def get_project(project_id: str, services: ServicesDep) -> ProjectView:
    return services.projects.view(services.projects.get(project_id))


@router.patch("/api/projects/{project_id}", response_model=ProjectView)
async def patch_project(project_id: str, body: ProjectPatch, services: ServicesDep) -> ProjectView:
    project, _ = services.projects.update(
        project_id,
        name=body.name,
        runtime=body.runtime,
        settings=body.settings,
        guidance=body.guidance,
    )
    if body.guidance is not None:
        await refresh_instructions(services, project_id)
    if body.settings is not None or body.runtime is not None:
        inherit.reapply(services, project_id)
    if body.order is not None:
        ids = [p.id for p in services.projects.list() if p.id != project_id]
        ids.insert(max(0, min(body.order, len(ids))), project_id)
        services.projects.reorder(ids)
    return services.projects.view(services.projects.get(project_id))


@router.post("/api/projects/order", response_model=list[ProjectView])
async def order_projects(body: ProjectOrder, services: ServicesDep) -> list[ProjectView]:
    services.projects.reorder(body.ids)
    return _views(services)


def _release_preview(services: Services, project_id: str) -> str:
    project = services.projects.get(project_id)
    try:
        runtime = services.runtimes.get(services.projects.effective_runtime(project))
    except KeyError:
        return ""
    preview = getattr(runtime, "release_preview", None)
    return preview(project) if preview else ""


@router.get("/api/projects/{project_id}/delete-preview", response_model=ProjectDeletePreview)
async def delete_preview(project_id: str, services: ServicesDep) -> ProjectDeletePreview:
    view = services.projects.view(services.projects.get(project_id))
    return ProjectDeletePreview(
        agents=view.agents, nodes=view.nodes, runtime_cleanup=_release_preview(services, project_id)
    )


@router.delete("/api/projects/{project_id}", response_model=ProjectRemoved)
async def delete_project(
    project_id: str, services: ServicesDep, release: bool = True
) -> ProjectRemoved:
    """Stops and removes the project's agents; with ``release`` also deletes a terok project
    the dashboard provisioned for it (an adopted one is left alone)."""
    removed = await services.projects.delete(project_id, services.sessions, release=release)
    return ProjectRemoved(removed=removed)


def _binding_runtime(services: Services, project_id: str):
    project = services.projects.get(project_id)
    runtime = services.runtimes.get(services.projects.effective_runtime(project))
    if getattr(runtime, "adopt", None) is None:
        raise GraphError(
            f"the {runtime.name} runtime has no per-project setting; nothing to choose"
        )
    return project, runtime


@router.get("/api/projects/{project_id}/binding-targets", response_model=list[BindingTarget])
async def binding_targets(project_id: str, services: ServicesDep) -> list[BindingTarget]:
    project = services.projects.get(project_id)
    try:
        runtime = services.runtimes.get(services.projects.effective_runtime(project))
    except KeyError:
        return []
    targets = getattr(runtime, "binding_targets", None)
    if targets is None:
        return []
    refresh = getattr(runtime, "refresh_projects", None)
    if refresh is not None:
        await refresh()
    return [BindingTarget(**t) for t in targets()]


@router.post("/api/projects/{project_id}/binding", response_model=BindingPreview)
async def set_binding(
    project_id: str, body: BindingRequest, services: ServicesDep
) -> BindingPreview:
    """Adopt an existing terok project (``target``), or go back to one the dashboard
    provisions (``target`` null). Refused while agents of the project have tasks in the
    current one. Without ``confirm`` nothing changes and the text to confirm comes back."""
    project, runtime = _binding_runtime(services, project_id)
    current = project.runtime_binding
    if body.target == current.target and (body.target is not None or current.mode != "adopted"):
        return BindingPreview(needs_confirmation=False, project=services.projects.view(project))
    with_tasks = [a.name for a in services.projects.agents(project_id) if a.runtime_ref]
    if with_tasks:
        raise GraphError(
            "agents of this project already have tasks in its current terok project ("
            + ", ".join(with_tasks[:5])
            + "); delete them, or open a new project for the other terok project"
        )
    if body.target is None:
        services.projects.set_binding(project_id, RuntimeBinding())
        return BindingPreview(
            needs_confirmation=False,
            project=services.projects.view(services.projects.get(project_id)),
        )
    try:
        text = await runtime.adopt_preview(project, body.target)
    except RuntimeFailure as exc:
        raise GraphError(str(exc)) from exc
    if text and not body.confirm:
        return BindingPreview(needs_confirmation=True, text=text)
    binding = await runtime.adopt(project, body.target)
    services.projects.set_binding(project_id, binding)
    if current.mode == "provisioned" and current.target:
        await runtime.release_project(project)  # no task uses it (checked above)
    return BindingPreview(
        needs_confirmation=False, project=services.projects.view(services.projects.get(project_id))
    )
