"""Backup API: export to and restore from a file, for one project or the whole dashboard."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute

from agent_dashboard.backup.service import BackupBusy, BackupService
from agent_dashboard.backup.trees import BadArchive
from agent_dashboard.domain.backups import (
    Backup,
    BackupExport,
    BackupImport,
    BackupInspect,
    BackupJob,
    BackupList,
)
from agent_dashboard.files.policy import PathRefused
from agent_dashboard.services import Services, ServicesDep


class BackupRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except BadArchive as exc:
                raise HTTPException(400, str(exc)) from None
            except PathRefused as exc:
                raise HTTPException(403, str(exc)) from None
            except BackupBusy as exc:
                raise HTTPException(409, str(exc)) from None

        return route


router = APIRouter(tags=["backups"], route_class=BackupRoute)


def backups(services: Services) -> BackupService:
    return services.get("backups")


def register(services: Services) -> None:
    service = BackupService(services)
    services.provide("backups", service)
    services.sessions.before_session.append(service.fill_workspace)


async def shutdown(services: Services) -> None:
    await backups(services).stop()


@router.get("/api/backups", response_model=BackupList)
async def list_backups(services: ServicesDep) -> BackupList:
    return await asyncio.to_thread(backups(services).list)


@router.get("/api/backups/job", response_model=BackupJob | None)
async def get_job(services: ServicesDep) -> BackupJob | None:
    """The running export or restore, or the last one since the dashboard started."""
    return backups(services).job


@router.post("/api/backups/inspect", response_model=Backup)
async def inspect_backup(body: BackupInspect, services: ServicesDep) -> Backup:
    return await asyncio.to_thread(backups(services).inspect, body.path)


@router.post("/api/backups/export", response_model=BackupJob, status_code=202)
async def export_backup(body: BackupExport, services: ServicesDep) -> BackupJob:
    return backups(services).export(body)


@router.post("/api/backups/import", response_model=BackupJob, status_code=202)
async def import_backup(body: BackupImport, services: ServicesDep) -> BackupJob:
    return backups(services).restore(body)


@router.delete("/api/backups/{name}", status_code=204)
async def delete_backup(name: str, services: ServicesDep) -> None:
    backups(services).delete(name)
