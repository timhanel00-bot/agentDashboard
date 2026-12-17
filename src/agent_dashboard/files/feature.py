"""Files API (PLAN.md 7.1 and 8): path picker, uploads, embeds for agents and groups."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from agent_dashboard.domain.graph import AgentNode, GroupNode
from agent_dashboard.files import policy
from agent_dashboard.files.models import (
    AgentEmbed,
    Embed,
    EmbedCreate,
    EmbedPatch,
    EmbedPreview,
    EmbedPreviewRequest,
    FsLimits,
    FsListing,
    UploadInfo,
)
from agent_dashboard.files.policy import LimitExceeded, PathRefused
from agent_dashboard.files.service import EmbedService
from agent_dashboard.graph.core import GraphError
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)


class FilesRoute(APIRoute):
    """Maps the policy's exceptions to 403 and 413 for this router only."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except PathRefused as exc:
                raise HTTPException(403, str(exc)) from None
            except LimitExceeded as exc:
                raise HTTPException(413, str(exc)) from None

        return route


router = APIRouter(tags=["files"], route_class=FilesRoute)


def embeds(services: Services) -> EmbedService:
    return services.get("embeds")


def register(services: Services) -> None:
    service = EmbedService(services)
    services.provide("embeds", service)

    def on_node_event(event) -> None:
        # Graph changes made outside an event loop (sync tests, scripts) are reconciled at the
        # agent's next start instead.
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(service.on_node_event(event))
        pending.add(task)
        task.add_done_callback(pending.discard)
        data = event.data if isinstance(event.data, dict) else {}
        if event.type == "node.created" and data.get("kind") == "agent" and data.get("preset"):
            task = loop.create_task(preset_files(data["id"], data["preset"], data["project"]))
            pending.add(task)
            task.add_done_callback(pending.discard)

    async def preset_files(agent_id: str, preset_id: str, project: str) -> None:
        """A new agent of a preset gets the preset's files (copies of an agent included:
        theirs come from the preset, not from the original, ``EmbedService.copy_setup``)."""
        try:
            preset = services.get("presets").find(preset_id, project)
        except LookupError:
            return
        if preset is not None and getattr(preset, "files", None):
            await service.apply_preset_files(agent_id, preset.files)

    pending: set[asyncio.Task] = set()
    services.bus.subscribe("node", on_node_event)

    async def on_started(agent: AgentNode) -> None:
        await service.reconcile(agent.id)

    services.sessions.on_started.append(on_started)


async def startup(services: Services) -> None:
    service = embeds(services)
    try:
        service.remember_parents()
        await asyncio.to_thread(service.sweep_uploads)
    except Exception:  # never block the app's startup over housekeeping
        log.exception("files startup housekeeping failed")


async def sweep_uploads(services: Services) -> None:
    while True:
        await asyncio.sleep(3600)
        try:
            await asyncio.to_thread(embeds(services).sweep_uploads)
        except Exception:
            log.exception("upload sweep failed")


background_tasks = [sweep_uploads]


# ---------------------------------------------------------------------- path picker


@router.get("/api/fs", response_model=FsListing)
async def list_fs(
    services: ServicesDep, path: str | None = None, hidden: bool = False
) -> FsListing:
    return await asyncio.to_thread(embeds(services).list_dir, path, hidden)


@router.get("/api/fs/limits", response_model=FsLimits)
async def fs_limits() -> FsLimits:
    return FsLimits(
        upload_max_request_bytes=policy.UPLOAD_MAX_REQUEST_BYTES,
        upload_max_file_bytes=policy.UPLOAD_MAX_FILE_BYTES,
        upload_max_files=policy.UPLOAD_MAX_FILES,
        copy_max_bytes=policy.COPY_MAX_BYTES,
        copy_max_files=policy.COPY_MAX_FILES,
    )


# ---------------------------------------------------------------------- uploads

UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "files": {"type": "array", "items": {"type": "string", "format": "binary"}},
                        "paths": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["files"],
                }
            }
        },
    }
}


@router.post(
    "/api/uploads", response_model=list[UploadInfo], status_code=201, openapi_extra=UPLOAD_BODY
)
async def upload(request: Request, services: ServicesDep) -> list[UploadInfo]:
    """Store files dropped from the desktop. ``paths[i]`` is the relative path of ``files[i]``
    (``folder/sub/a.txt`` for a dropped folder); without it the file's own name is used."""
    length = request.headers.get("content-length")
    if length is None:
        raise HTTPException(411, "Content-Length is required")
    if not length.isdigit() or int(length) > policy.UPLOAD_MAX_REQUEST_BYTES:
        raise LimitExceeded(
            f"uploads are limited to {policy.UPLOAD_MAX_REQUEST_BYTES // policy.MiB} MiB "
            "per request"
        )
    try:
        form = await request.form(
            max_files=policy.UPLOAD_MAX_FILES, max_fields=policy.UPLOAD_MAX_FILES + 10
        )
    except StarletteHTTPException as exc:
        if "Too many" in str(exc.detail):
            raise LimitExceeded(f"at most {policy.UPLOAD_MAX_FILES} files per upload") from None
        raise
    try:
        files = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
        paths = [p for p in form.getlist("paths") if isinstance(p, str)]
        if paths and len(paths) != len(files):
            raise HTTPException(400, "paths must match files one to one")
        parts = [(paths[i] if paths else (f.filename or ""), f) for i, f in enumerate(files)]
        return await embeds(services).save_upload(parts)
    finally:
        await form.close()


@router.delete("/api/uploads/{upload_id}", status_code=204)
async def discard_upload(upload_id: str, services: ServicesDep) -> None:
    service = embeds(services)
    service.upload(upload_id)
    service.discard_upload(upload_id)


# ---------------------------------------------------------------------- embeds


@router.post("/api/embeds/preview", response_model=EmbedPreview)
async def preview_embed(body: EmbedPreviewRequest, services: ServicesDep) -> EmbedPreview:
    return await embeds(services).preview(body)


def _require(services: Services, node_id: str, kind: type) -> None:
    node = services.graph.get_node(node_id)
    if not isinstance(node, kind):
        raise GraphError(f"{node_id} is not {'an agent' if kind is AgentNode else 'a group'}")


@router.get("/api/agents/{agent_id}/embeds", response_model=list[AgentEmbed])
async def agent_embeds(agent_id: str, services: ServicesDep) -> list[AgentEmbed]:
    return embeds(services).for_agent(agent_id)


@router.post("/api/agents/{agent_id}/embeds", response_model=Embed, status_code=201)
async def create_agent_embed(agent_id: str, body: EmbedCreate, services: ServicesDep) -> Embed:
    _require(services, agent_id, AgentNode)
    return await embeds(services).create(agent_id, body)


@router.post("/api/agents/{agent_id}/embeds/retry", response_model=list[AgentEmbed])
async def retry_agent_embeds(agent_id: str, services: ServicesDep) -> list[AgentEmbed]:
    """Place pending and failed embeds of the agent again."""
    service = embeds(services)
    await service.reconcile(agent_id)
    return service.for_agent(agent_id)


@router.delete("/api/agents/{agent_id}/embeds/{embed_id}", status_code=204)
async def delete_agent_embed(
    agent_id: str, embed_id: str, services: ServicesDep, force: bool = False
) -> None:
    service = embeds(services)
    embed = service.get(embed_id)
    if embed.target != agent_id:
        raise GraphError("this embed belongs to a group; remove it from the group")
    await service.remove(embed_id, force=force)


@router.patch("/api/embeds/{embed_id}", response_model=Embed)
async def patch_embed(embed_id: str, body: EmbedPatch, services: ServicesDep) -> Embed:
    """Whether it is part of the node's setup, and for later placements its destination,
    fresh read and command."""
    return await embeds(services).update(embed_id, body)


@router.get("/api/groups/{group_id}/embeds", response_model=list[Embed])
async def group_embeds(group_id: str, services: ServicesDep) -> list[Embed]:
    _require(services, group_id, GroupNode)
    return embeds(services).of_target(group_id)


@router.post("/api/groups/{group_id}/embeds", response_model=Embed, status_code=201)
async def create_group_embed(group_id: str, body: EmbedCreate, services: ServicesDep) -> Embed:
    _require(services, group_id, GroupNode)
    return await embeds(services).create(group_id, body)


@router.delete("/api/groups/{group_id}/embeds/{embed_id}", status_code=204)
async def delete_group_embed(
    group_id: str, embed_id: str, services: ServicesDep, force: bool = False
) -> None:
    service = embeds(services)
    if service.get(embed_id).target != group_id:
        raise GraphError("this embed does not belong to this group")
    await service.remove(embed_id, force=force)
