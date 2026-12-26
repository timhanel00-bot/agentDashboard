"""Repos feature (PLAN.md 11.10): service ``repos``, the HTTP API and the ``anet repo``
control operations. Event ``repos.changed`` ``{project_id}`` after every change."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute

from agent_dashboard.repos import operations  # noqa: F401 - registers the control operations
from agent_dashboard.repos.ci import forge_project
from agent_dashboard.repos.forges import CiError, check_account, forge_for
from agent_dashboard.repos.forges import tokens as forge_tokens
from agent_dashboard.repos.forges.base import FALLBACK_ONLY
from agent_dashboard.repos.git import GitError
from agent_dashboard.repos.models import (
    ApprovalScope,
    Branches,
    ChangeRequest,
    ForgeAccounts,
    ForgeDefault,
    ForgeRepoRequest,
    ForgeStatus,
    ForgeToken,
    ForgeTokenCreate,
    ForgeTokenInfo,
    ForgeTokenPatch,
    PublishBody,
    PublishRequest,
    Repo,
    RepoAccess,
    RepoCreate,
    RepoPatch,
    RepoShare,
    RepoShareCreate,
    SshKeyInfo,
    SshKeys,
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


def _forge_repos(services: Services, project: str | None) -> dict[str, list[Repo]]:
    """The repos on each forge host, of one project or of all; with ``project`` unset, the
    hosts that only have tokens too."""
    hosts: dict[str, list[Repo]] = {}
    for repo in repos(services).list(project):
        try:
            host, _ = forge_project(repo.url)
        except CiError:
            continue  # a local or file URL: no forge
        hosts.setdefault(host.lower(), []).append(repo)
    if project is None:
        for host in _store(services).hosts():
            hosts.setdefault(host, [])
    return hosts


def _store(services: Services) -> forge_tokens.TokenStore:
    return forge_tokens.store() or forge_tokens.TokenStore(services.config.state_dir)


def _who(
    host: str, token_id: str | None, account: str | None = None
) -> tuple[str | None, str | None, str | None]:
    """Blocking: ``(source, login, problem)`` of the token a forge would use."""
    forge = forge_for(host, account, token_id)
    try:
        _, source = forge.token_and_source()
    except CiError as exc:
        return None, None, str(exc)
    try:
        return source, forge.login(), None
    except CiError as exc:
        if exc.status == 403:
            return (
                source,
                None,
                (
                    "the token may not read its own user; merge and pull requests are made as the "
                    "repo's account or the owner of its project"
                ),
            )
        return source, None, str(exc)


def _forge_status(
    host: str, found: list[Repo], stored: list[forge_tokens.StoredToken]
) -> ForgeStatus:
    """Blocking: the host's tokens with their logins, and what each repo uses."""
    mine = [t for t in stored if t.host == host]
    store = forge_tokens.store()
    chosen = store.default_account(host) if store is not None else None
    ids = {t.id for t in mine}
    # Every account is asked for once, however many repos act as it, and all at the same time.
    wanted: set[tuple[str | None, str | None]] = {(t.id, None) for t in mine}
    wanted |= {(FALLBACK_ONLY, None)} | ({(None, None)} if chosen else set())
    wanted |= {
        (None, r.forge_account) for r in found if r.forge_account and r.forge_token not in ids
    }
    with ThreadPoolExecutor(max_workers=8) as pool:
        machine = pool.submit(forge_for(host).machine_accounts)
        asked = {key: pool.submit(_who, host, *key) for key in wanted}
    who = {key: answer.result() for key, answer in asked.items()}
    status = ForgeStatus(
        host=host,
        kind=forge_for(host).kind,
        repos=sorted(r.name for r in found),
        token_set=any(t.default for t in mine),
        accounts=machine.result().logins,
        default_account=chosen,
    )
    logins: dict[str, str | None] = {}
    for token in mine:
        _, login, problem = who[token.id, None]
        logins[token.id] = login
        if login and login != token.login and store is not None:
            store.remember_login(token, login)
        status.tokens.append(
            ForgeTokenInfo(
                id=token.id, label=token.label, host=host, default=token.default,
                login=login, problem=problem,
            )
        )  # fmt: skip
    status.fallback_source, status.fallback_login, fallback_problem = who[FALLBACK_ONLY, None]
    default = next((t for t in mine if t.default), None)
    # What the host's repos without a choice of their own use, and what is wrong with it.
    if default is not None:
        status.source = f"dashboard token {default.label} (host default)"
        status.login = logins[default.id]
        status.problem = next(t.problem for t in status.tokens if t.id == default.id)
    elif chosen:
        status.source, status.login, status.problem = who[None, None]
    else:
        status.source, status.login, status.problem = (
            status.fallback_source, status.fallback_login, fallback_problem,
        )  # fmt: skip
    for repo in sorted(found, key=lambda r: r.name):
        own = next((t for t in mine if t.id == repo.forge_token), None)
        access = RepoAccess(
            repo_id=repo.id, name=repo.name, project_id=repo.project_id,
            token=own.id if own else None, account=repo.forge_account,
        )  # fmt: skip
        if own is not None:
            access.source, access.login = f"dashboard token {own.label}", logins[own.id]
        elif repo.forge_account:
            access.source, access.login, _ = who[None, repo.forge_account]
            if access.login and access.login.lower() != repo.forge_account.lower():
                access.source, access.login = f"no login for {repo.forge_account}", None
        else:
            access.source, access.login = status.source, status.login
        status.access.append(access)
    return status


async def _statuses(services: Services, project: str | None) -> list[ForgeStatus]:
    hosts = _forge_repos(services, project)
    stored = await asyncio.to_thread(_store(services).all)
    return list(
        await asyncio.gather(
            *(
                asyncio.to_thread(_forge_status, h, found, stored)
                for h, found in sorted(hosts.items())
            )
        )
    )


@router.get("/api/forges", response_model=list[ForgeStatus])
async def list_forges(services: ServicesDep, project: str | None = None) -> list[ForgeStatus]:
    """The forge hosts of one project's repos (all repos when unset), their tokens and which
    token each repo uses."""
    if project is not None:
        project = services.projects.resolve(project)
    return await _statuses(services, project)


async def _one(services: Services, host: str) -> ForgeStatus:
    hosts = _forge_repos(services, None)
    stored = await asyncio.to_thread(_store(services).all)
    return await asyncio.to_thread(_forge_status, host, hosts.get(host, []), stored)


@router.put("/api/forges/{host}/token", response_model=ForgeStatus)
async def put_forge_token(host: str, body: ForgeToken, services: ServicesDep) -> ForgeStatus:
    """The host's default token (the older one-token-per-host form)."""
    host = forge_tokens.check_host(host)
    if host not in _forge_repos(services, None):
        raise HTTPException(404, f"no repo is on {host}")
    await asyncio.to_thread(_store(services).set, host, body.token)
    return await _one(services, host)


@router.get("/api/forges/{host}/accounts", response_model=ForgeAccounts)
async def list_forge_accounts(host: str, services: ServicesDep) -> ForgeAccounts:
    """What a repo on ``host`` can act as: the stored tokens and this machine's logins. The host
    may be one no repo is on yet (a URL being typed), so nothing is sent to it."""
    host = forge_tokens.check_host(host)
    store = _store(services)
    machine = await asyncio.to_thread(forge_for(host).machine_accounts)
    tokens = await list_forge_tokens(services, host)
    chosen = await asyncio.to_thread(store.default_account, host)
    default = next((t for t in tokens if t.default), None)
    return ForgeAccounts(
        host=host, tokens=tokens, accounts=machine.logins, default_account=chosen,
        default_login=default.login if default else chosen or machine.active,
    )  # fmt: skip


@router.put("/api/forges/{host}/default", response_model=ForgeStatus)
async def put_forge_default(host: str, body: ForgeDefault, services: ServicesDep) -> ForgeStatus:
    """Whom the host's repos without a choice of their own act as."""
    host = forge_tokens.check_host(host)
    if host not in _forge_repos(services, None):
        raise HTTPException(404, f"no repo is on {host}")
    account = check_account(body.account)
    if body.token and account:
        raise HTTPException(400, "choose a token or an account, not both")
    if account and await asyncio.to_thread(forge_for(host).machine_token, account) is None:
        raise HTTPException(400, f"this machine is not logged in to {host} as {account}")
    try:
        await asyncio.to_thread(
            _store(services).set_default, host, token_id=body.token, account=account
        )
    except KeyError:
        raise HTTPException(404, f"no forge token {body.token!r} for {host}") from None
    return await _one(services, host)


@router.post("/api/forges/{host}/tokens", response_model=ForgeStatus, status_code=201)
async def add_forge_token(host: str, body: ForgeTokenCreate, services: ServicesDep) -> ForgeStatus:
    """A new named token for ``host``, for the repos listed (and the host's other repos when
    it becomes the default)."""
    host = forge_tokens.check_host(host)
    if host not in _forge_repos(services, None):
        raise HTTPException(404, f"no repo is on {host}")
    service = repos(services)
    for repo_id in body.repos:
        service.get(repo_id)  # 404 before anything is stored
    token = await asyncio.to_thread(
        _store(services).add, host, body.label, body.token, body.default
    )
    try:
        for repo_id in body.repos:
            await service.update(repo_id, RepoPatch(forge_token=token.id))
    except Exception:
        await asyncio.to_thread(_store(services).remove, token.id)
        raise
    return await _one(services, host)


@router.get("/api/forge-tokens", response_model=list[ForgeTokenInfo])
async def list_forge_tokens(services: ServicesDep, host: str | None = None) -> list[ForgeTokenInfo]:
    """The stored tokens (of ``host`` when given) with the logins known so far: what a repo can
    be given. ``/api/forges`` asks the forge as whom each acts."""
    wanted = forge_tokens.check_host(host) if host else None
    stored = await asyncio.to_thread(_store(services).all)
    return [
        ForgeTokenInfo(
            id=t.id, label=t.label, host=t.host, default=t.default, login=t.login or None
        )
        for t in sorted(stored, key=lambda t: (t.host, t.label.lower()))
        if wanted is None or t.host == wanted
    ]


@router.get("/api/ssh-keys", response_model=SshKeys)
async def list_ssh_keys(url: str, services: ServicesDep) -> SshKeys:
    """The keys of the user's SSH agent and as whom the host of the SSH ``url`` logs each in,
    plus the account plain ssh ends up as (no key chosen). Asks the host once per key."""
    from agent_dashboard.repos import sshkeys  # noqa: PLC0415

    target = sshkeys.ssh_target(url.strip())
    if target is None:
        raise HTTPException(400, "not an SSH URL: over https git logs in with a token")
    state = services.config.state_dir
    found, agent_problem = await sshkeys.agent_keys()

    async def probe(line: str) -> SshKeyInfo:
        login, problem = await sshkeys.login(url.strip(), sshkeys.key_file(state, line))
        return SshKeyInfo(
            public_key=line, fingerprint=sshkeys.fingerprint(line),
            comment=sshkeys.comment(line), login=login, problem=problem,
        )  # fmt: skip

    keys = await asyncio.gather(*(probe(line) for line in found))
    default_login, default_problem = await sshkeys.login(url.strip(), None)
    return SshKeys(
        host=target[1], keys=list(keys), default_login=default_login,
        default_problem=default_problem, agent_problem=agent_problem,
    )  # fmt: skip


@router.patch("/api/forge-tokens/{token_id}", response_model=ForgeStatus)
async def patch_forge_token(
    token_id: str, body: ForgeTokenPatch, services: ServicesDep
) -> ForgeStatus:
    try:
        token = await asyncio.to_thread(
            _store(services).update,
            token_id,
            label=body.label,
            token=body.token,
            default=body.default,
        )
    except KeyError:
        raise HTTPException(404, f"no forge token {token_id!r}") from None
    return await _one(services, token.host)


@router.delete("/api/forge-tokens/{token_id}", response_model=ForgeStatus)
async def delete_forge_token(token_id: str, services: ServicesDep) -> ForgeStatus:
    """Forget a token; the repos that used it take the host's default again."""
    token = await asyncio.to_thread(_store(services).remove, token_id)
    if token is None:
        raise HTTPException(404, f"no forge token {token_id!r}")
    service = repos(services)
    for repo in service.list():
        if repo.forge_token == token_id:
            await service.update(repo.id, RepoPatch(forge_token=None))
    return await _one(services, token.host)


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
async def approve_request(
    request_id: str, services: ServicesDep, scope: ApprovalScope = "once"
) -> PublishRequest:
    return await repos(services).approve(request_id, scope)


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
