"""Sharing host files by level, with bundles (PLAN.md 11.7). Provides ``sharing``.

Events: ``share.updated`` (a ``Share``), ``share.deleted`` ``{id}``, ``share.errors``
``{agent, errors}`` (bundles that could not be applied to a new agent), ``bundle.updated``
``{id}`` and ``bundle.deleted`` ``{id}``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.files.policy import LimitExceeded, PathRefused
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.sharing import (
    mirror,
    operations,  # noqa: F401 - registers the control operations
)
from agent_dashboard.sharing.models import (
    Bundle,
    BundleApply,
    BundleApplyResult,
    BundleBody,
    EffectiveShare,
    Share,
    ShareCreate,
    ShareLimits,
    SharePatch,
    SharePreview,
)
from agent_dashboard.sharing.service import POLL_INTERVAL_S, ConfirmationNeeded, ShareService

log = logging.getLogger(__name__)


class SharingRoute(APIRoute):
    """Policy refusals are 403, limits 413, missing confirmations 409 with the consequences."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except PathRefused as exc:
                raise HTTPException(403, str(exc)) from None
            except LimitExceeded as exc:
                raise HTTPException(413, str(exc)) from None
            except ConfirmationNeeded as exc:
                raise HTTPException(
                    409,
                    {
                        "message": "confirm the consequences first",
                        "consequences": [c.model_dump() for c in exc.items],
                    },
                ) from None

        return route


router = APIRouter(tags=["sharing"], route_class=SharingRoute)


def sharing(services: Services) -> ShareService:
    return services.get("sharing")


def register(services: Services) -> None:
    service = ShareService(services)
    services.provide("sharing", service)
    services.sessions.instruction_providers.append(service.instruction_provider)
    pending: set[asyncio.Task] = set()

    def spawn(coro: Coroutine[Any, Any, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        task = loop.create_task(coro)
        pending.add(task)
        task.add_done_callback(pending.discard)

    async def after_graph_change(node_id: str | None) -> None:
        # Membership changed: mounts follow, files.json and instructions are rewritten.
        if node_id:
            for share in service.list():
                if share.mode == "mount":
                    await service.realise(share.id)
        service.publish_agent_files()
        await service.refresh_instructions()

    def on_node(event: Any) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        node_id = data.get("id")
        if event.type == "node.deleted" and node_id:
            service.on_node_deleted(node_id)
            return
        if event.type == "node.created" and data.get("kind") == "agent":
            spawn(service.on_agent_created(node_id, data.get("preset"), data["project"]))
        if event.type in ("node.created", "node.updated"):
            key = (data.get("parent"), data.get("kind"))
            if service_keys.get(node_id) != key:
                service_keys[node_id] = key
                spawn(after_graph_change(node_id if event.type == "node.updated" else None))

    service_keys: dict[str, Any] = {}

    def on_project(event: Any) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        project_id = data.get("id")
        if not project_id:
            return
        if event.type == "project.deleted":
            service.on_project_deleted(project_id)
        elif event.type == "project.created":
            spawn(service.on_project_created(project_id))

    services.bus.subscribe("node", on_node)
    services.bus.subscribe("project", on_project)

    async def on_started(agent: AgentNode) -> None:
        await service.reconcile_agent(agent.id)
        service.publish_agent_files()

    services.sessions.on_started.append(on_started)


async def startup(services: Services) -> None:
    service = sharing(services)
    try:
        removed = await asyncio.to_thread(service.sweep)
        if removed:
            log.info("removed %d half-built mirrors left by an interrupted run", len(removed))
        await service.refresh_all()
        service.publish_agent_files()
    except Exception:  # never block the app's startup over housekeeping
        log.exception("sharing startup failed")


async def watch_sources(services: Services) -> None:
    """Refresh mirrors whose source changed (polling; no dependency on inotify)."""
    while True:
        await asyncio.sleep(POLL_INTERVAL_S)
        try:
            await sharing(services).poll_once()
        except Exception:
            log.exception("watching shared sources failed")


background_tasks = [watch_sources]


# ---------------------------------------------------------------------- shares


@router.get("/api/shares", response_model=list[Share])
async def list_shares(services: ServicesDep, project: str | None = None) -> list[Share]:
    """Shares visible in a project's dashboard (its own and the shared level)."""
    return sharing(services).list(services.projects.resolve(project))


@router.get("/api/shares/limits", response_model=ShareLimits)
async def share_limits() -> ShareLimits:
    return ShareLimits(
        max_entries=mirror.MAX_ENTRIES,
        max_copy_bytes=mirror.MAX_COPY_BYTES,
        max_depth=mirror.MAX_DEPTH,
        poll_interval_s=POLL_INTERVAL_S,
    )


@router.post("/api/shares/preview", response_model=SharePreview)
async def preview_share(body: ShareCreate, services: ServicesDep) -> SharePreview:
    return await sharing(services).preview(body)


@router.post("/api/shares", response_model=Share, status_code=201)
async def create_share(body: ShareCreate, services: ServicesDep) -> Share:
    return await sharing(services).create(body)


@router.get("/api/shares/effective/{node_id}", response_model=list[EffectiveShare])
async def effective_shares(node_id: str, services: ServicesDep) -> list[EffectiveShare]:
    """What an agent (or every member of a group) sees, each with its level."""
    return sharing(services).effective(node_id)


@router.get("/api/shares/{share_id}", response_model=Share)
async def get_share(share_id: str, services: ServicesDep) -> Share:
    return sharing(services).get(share_id)


@router.post("/api/shares/{share_id}/refresh", response_model=Share)
async def refresh_share(share_id: str, services: ServicesDep) -> Share:
    service = sharing(services)
    if service.get(share_id).mode == "copy":
        raise HTTPException(400, "a copy is frozen; share the path again for a new snapshot")
    return await service.realise(share_id)


@router.patch("/api/shares/{share_id}", response_model=Share)
async def patch_share(share_id: str, body: SharePatch, services: ServicesDep) -> Share:
    service = sharing(services)
    if body.mode is None:
        return service.get(share_id)
    return await service.set_mode(share_id, body.mode, body.confirm)


@router.delete("/api/shares/{share_id}", status_code=204)
async def delete_share(share_id: str, services: ServicesDep) -> None:
    await sharing(services).remove(share_id)


# ---------------------------------------------------------------------- bundles


@router.get("/api/bundles", response_model=list[Bundle])
async def list_bundles(services: ServicesDep) -> list[Bundle]:
    return sharing(services).bundles.list()


@router.post("/api/bundles", response_model=Bundle, status_code=201)
async def create_bundle(body: BundleBody, services: ServicesDep) -> Bundle:
    bundle = sharing(services).bundles.put(None, body)
    services.bus.publish("bundle.updated", {"id": bundle.id})
    return bundle


@router.get("/api/bundles/{bundle_id}", response_model=Bundle)
async def get_bundle(bundle_id: str, services: ServicesDep) -> Bundle:
    return sharing(services).bundles.get(bundle_id)


@router.put("/api/bundles/{bundle_id}", response_model=Bundle)
async def put_bundle(bundle_id: str, body: BundleBody, services: ServicesDep) -> Bundle:
    bundle = sharing(services).bundles.put(bundle_id, body)
    services.bus.publish("bundle.updated", {"id": bundle.id})
    return bundle


@router.delete("/api/bundles/{bundle_id}", status_code=204)
async def delete_bundle(bundle_id: str, services: ServicesDep) -> None:
    sharing(services).bundles.delete(bundle_id)
    services.bus.publish("bundle.deleted", {"id": bundle_id})


@router.post("/api/bundles/{bundle_id}/apply", response_model=BundleApplyResult)
async def apply_bundle(
    bundle_id: str, body: BundleApply, services: ServicesDep
) -> BundleApplyResult:
    """Share every entry of the bundle at a level (each entry becomes a share)."""
    return await sharing(services).apply_bundle(bundle_id, body.level, body.target, body.confirm)
