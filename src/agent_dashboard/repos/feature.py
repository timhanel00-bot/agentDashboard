"""Repos feature (PLAN.md 11.10): service ``repos``, the HTTP API and the ``anet repo``
control operations. Event ``repos.changed`` ``{project_id}`` after every change."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute

from agent_dashboard.repos import operations  # noqa: F401 - registers the control operations
from agent_dashboard.repos.ci import forge_project
from agent_dashboard.repos.forges import CiError, forge_for
from agent_dashboard.repos.forges import tokens as forge_tokens
from agent_dashboard.repos.git import GitError
from agent_dashboard.repos.models import (
    Branches,
    ChangeRequest,
    ForgeRepoRequest,
    ForgeStatus,
    ForgeToken,
    PublishBody,
    PublishRequest,
    Repo,
    RepoCreate,
    RepoPatch,
    RepoShare,
    RepoShareCreate,
)
from agent_dashboard.repos.service import RepoConflict, RepoService
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)


class ReposRoute(APIRoute):
    """Conflicts with the current state are 409, invalid input 400."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except (RepoConflict, GitError) as exc:
                raise HTTPException(409, str(exc)) from None
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None

        return route


router = APIRouter(tags=["repos"], route_class=ReposRoute)


def repos(services: Services) -> RepoService:
    return services.get("repos")


def register(services: Services) -> None:
    service = RepoService(services)
    services.provide("repos", service)
    forge_tokens.use(forge_tokens.TokenStore(services.config.state_dir))

    def on_project(event: Any) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        project_id = data.get("id") or getattr(event.data, "id", None)
        if event.type == "project.deleted" and project_id:
            service.remove_project(project_id)

    services.bus.subscribe("project", on_project)

    def on_share_deleted(event: Any) -> None:
        # A repo share removed through the sharing API (or with its node): drop our record.
        share_id = (event.data or {}).get("id") if isinstance(event.data, dict) else None
        record = service.shares.forget(share_id) if share_id else None
        if record is not None:
            try:
                service.changed(service.get(record.repo_id).project_id)
            except Exception:  # noqa: BLE001 - the repo may be gone as well
                pass

    services.bus.subscribe("share.deleted", on_share_deleted)


async def startup(services: Services) -> None:
    try:
        await repos(services).resume()
    except Exception:  # never block the app's startup over housekeeping
        log.exception("repos startup failed")


async def shutdown(services: Services) -> None:
    service = repos(services)
    for task in list(service._tasks):
        task.cancel()


def _forge_hosts(services: Services) -> dict[str, list[str]]:
    hosts: dict[str, list[str]] = {}
    for repo in repos(services).list():
        try:
            host, _ = forge_project(repo.url)
        except CiError:
            continue  # a local or file URL: no forge
        hosts.setdefault(host.lower(), []).append(repo.name)
    for host in forge_tokens.TokenStore(services.config.state_dir).hosts():
        hosts.setdefault(host, [])
    return hosts


def _forge_status(host: str, names: list[str]) -> ForgeStatus:
    """Blocking: which token the host would use and whether it may read its own user."""
    forge = forge_for(host)
    status = ForgeStatus(
        host=host,
        kind=forge.kind,
        repos=sorted(names),
        token_set=forge_tokens.stored(host) is not None,
    )
    try:
        _, status.source = forge.token_and_source()
    except CiError as exc:
        status.problem = str(exc)
        return status
    try:
        status.login = forge.login()
    except CiError as exc:
        if exc.status == 403:
            status.problem = (
                "the token may not read its own user; merge and pull requests are made as the "
                "repo's account or the owner of its project"
            )
        else:
            status.problem = str(exc)
    return status


@router.get("/api/forges", response_model=list[ForgeStatus])
async def list_forges(services: ServicesDep) -> list[ForgeStatus]:
    hosts = _forge_hosts(services)
    return list(
        await asyncio.gather(
            *(asyncio.to_thread(_forge_status, h, names) for h, names in sorted(hosts.items()))
        )
    )


@router.put("/api/forges/{host}/token", response_model=ForgeStatus)
async def put_forge_token(host: str, body: ForgeToken, services: ServicesDep) -> ForgeStatus:
    host = forge_tokens.check_host(host)
    hosts = _forge_hosts(services)
    if host not in hosts:
        raise HTTPException(404, f"no repo is on {host}")
    store = forge_tokens.TokenStore(services.config.state_dir)
    await asyncio.to_thread(store.set, host, body.token)
    return await asyncio.to_thread(_forge_status, host, hosts.get(host, []))


@router.get("/api/repos", response_model=list[Repo])
async def list_repos(services: ServicesDep, project: str | None = None) -> list[Repo]:
    return repos(services).list(services.projects.resolve(project))


@router.post("/api/repos", response_model=Repo, status_code=201)
async def create_repo(body: RepoCreate, services: ServicesDep) -> Repo:
    return await repos(services).create(body)


@router.get("/api/repos/requests", response_model=list[PublishRequest])
async def list_requests(services: ServicesDep, project: str | None = None) -> list[PublishRequest]:
    """Publish requests of a project, newest first."""
    return repos(services).requests(services.projects.resolve(project))


@router.post("/api/repos/requests/{request_id}/approve", response_model=PublishRequest)
async def approve_request(request_id: str, services: ServicesDep) -> PublishRequest:
    return await repos(services).approve(request_id)


@router.post("/api/repos/requests/{request_id}/reject", response_model=PublishRequest)
async def reject_request(request_id: str, services: ServicesDep) -> PublishRequest:
    return await repos(services).reject(request_id)


@router.get("/api/repos/changes", response_model=list[ChangeRequest])
async def list_change_requests(
    services: ServicesDep, project: str | None = None
) -> list[ChangeRequest]:
    """What agents asked to write on the forge beside pushes, newest first."""
    return repos(services).changes.list(services.projects.resolve(project))


@router.post("/api/repos/changes/{request_id}/approve", response_model=ChangeRequest)
async def approve_change_request(request_id: str, services: ServicesDep) -> ChangeRequest:
    return await repos(services).changes.approve(request_id)


@router.post("/api/repos/changes/{request_id}/reject", response_model=ChangeRequest)
async def reject_change_request(request_id: str, services: ServicesDep) -> ChangeRequest:
    return await repos(services).changes.reject(request_id)


@router.get("/api/repos/forge-requests", response_model=list[ForgeRepoRequest])
async def list_forge_requests(
    services: ServicesDep, project: str | None = None
) -> list[ForgeRepoRequest]:
    """What agents asked to create, archive or delete on a forge, newest first."""
    return repos(services).forge_repos.list(services.projects.resolve(project))


@router.post("/api/repos/forge-requests/{request_id}/approve", response_model=ForgeRepoRequest)
async def approve_forge_request(request_id: str, services: ServicesDep) -> ForgeRepoRequest:
    return await repos(services).forge_repos.approve(request_id)


@router.post("/api/repos/forge-requests/{request_id}/reject", response_model=ForgeRepoRequest)
async def reject_forge_request(request_id: str, services: ServicesDep) -> ForgeRepoRequest:
    return await repos(services).forge_repos.reject(request_id)


@router.patch("/api/repos/{repo_id}", response_model=Repo)
async def patch_repo(repo_id: str, body: RepoPatch, services: ServicesDep) -> Repo:
    return await repos(services).update(repo_id, body)


@router.delete("/api/repos/{repo_id}", status_code=204)
async def delete_repo(repo_id: str, services: ServicesDep) -> None:
    await repos(services).remove(repo_id)


@router.get("/api/repos/{repo_id}/branches", response_model=Branches)
async def repo_branches(repo_id: str, services: ServicesDep) -> Branches:
    return await repos(services).branches(repo_id)


@router.post("/api/repos/{repo_id}/fetch", response_model=Repo)
async def fetch_repo(repo_id: str, services: ServicesDep) -> Repo:
    repo, _ = await repos(services).fetch(repo_id)
    return repo


@router.post("/api/repos/{repo_id}/publish", response_model=PublishRequest)
async def publish_repo(repo_id: str, body: PublishBody, services: ServicesDep) -> PublishRequest:
    """A publish the user starts runs at once (no approval); the answer is already
    ``published`` or ``failed``."""
    return await repos(services).publish_as_user(repo_id, body.branch, body.target, body.force)


@router.post("/api/repos/{repo_id}/shares", response_model=RepoShare, status_code=201)
async def share_repo(repo_id: str, body: RepoShareCreate, services: ServicesDep) -> RepoShare:
    """Share a repo at any level of its project (the user; agents only at their own level)."""
    service = repos(services)
    return await service.shares.share(
        service.get(repo_id), body.level, body.form, body.ref, body.name, None
    )


@router.delete("/api/repos/shares/{share_id}", status_code=204)
async def unshare_repo(share_id: str, services: ServicesDep) -> None:
    await repos(services).shares.unshare(share_id)
