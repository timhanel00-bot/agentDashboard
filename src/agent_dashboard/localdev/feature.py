"""Local development (WP-L): open an agent's work in the IDE, export mirror branches into the
user's own checkout of a repo and open that checkout.

* ``GET  /api/agents/{id}/workspace``  the IDE found and the git repos in the agent's workspace
* ``POST /api/agents/{id}/open-ide``   open the workspace (or one repo in it) in the IDE; refused
  when its git config or hooks could start a program the agent chose, unless ``force``
* ``GET  /api/repos/{id}/local-candidates``  checkouts on this machine whose remote matches
* ``POST /api/repos/{id}/export``      fetch a mirror branch into the local checkout as a branch
  (fast-forward only unless ``force``; the working tree is never touched)
* ``POST /api/repos/{id}/open-ide``    open the local checkout in the IDE

Exports come from the mirror only: handed-in work, object-checked on submit. git never runs in
an agent's workspace on the host.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from agent_dashboard.localdev import ide, local
from agent_dashboard.repos import git
from agent_dashboard.repos.git import GitError
from agent_dashboard.services import ServicesDep

router = APIRouter(tags=["localdev"])


class WorkspaceRepo(BaseModel):
    path: str
    branch: str | None = None
    sha: str | None = None
    risks: list[str] = []


class AgentWorkspace(BaseModel):
    ide: str | None
    workspace: str
    repos: list[WorkspaceRepo]


class OpenAgentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Folder below the workspace; "" is the workspace itself.
    path: str = ""
    # Open even though the repo's git config or hooks could run a program.
    force: bool = False


class Opened(BaseModel):
    ide: str
    folder: str


class LocalCandidate(BaseModel):
    path: str
    match: str


class ExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Branch of the mirror (``Branch.name``), e.g. ``agents/bob/fix``.
    branch: str
    # Local branch name; default: the branch without ``agents/<slug>/``.
    name: str | None = None
    # Overwrite a local branch that is not an ancestor.
    force: bool = False
    # Open the checkout in the IDE afterwards.
    open: bool = False


class Exported(BaseModel):
    local_path: str
    branch: str
    sha: str
    opened: str | None = None


def _workspace(services, agent_id: str) -> Path:
    agent = services.graph.get_agent(agent_id)
    try:
        return Path(services.runtimes.get(agent.runtime).workspace_dir(agent))
    except Exception as exc:  # no task yet, or a runtime without a workspace
        raise HTTPException(409, f"the agent has no workspace on this machine yet: {exc}") from None


def _launch(folder: Path) -> Opened:
    try:
        return Opened(ide=ide.launch(folder), folder=str(folder))
    except ide.IdeError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/api/agents/{agent_id}/workspace", response_model=AgentWorkspace)
async def agent_workspace(agent_id: str, services: ServicesDep) -> AgentWorkspace:
    workspace = _workspace(services, agent_id)
    return AgentWorkspace(
        ide=ide.describe(),
        workspace=str(workspace),
        repos=[WorkspaceRepo(**r) for r in local.workspace_repos(workspace)],
    )


@router.post("/api/agents/{agent_id}/open-ide", response_model=Opened)
async def open_agent(agent_id: str, body: OpenAgentBody, services: ServicesDep) -> Opened:
    workspace = _workspace(services, agent_id)
    try:
        folder = local.inside(workspace, body.path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if not body.force:
        found = [
            f"{r['path'] or '.'}: {risk}"
            for r in local.workspace_repos(folder)
            for risk in r["risks"]
        ]
        if found:
            raise HTTPException(
                409,
                "The agent's repo could make git start a program when the IDE runs it:\n"
                + "\n".join(found[:20])
                + "\nOpen it anyway only if you trust these settings.",
            )
    return _launch(folder)


def _repo(services, repo_id: str):
    return services.get("repos").get(repo_id)


@router.get("/api/repos/{repo_id}/local-candidates", response_model=list[LocalCandidate])
async def local_candidates(repo_id: str, services: ServicesDep) -> list[LocalCandidate]:
    repo = _repo(services, repo_id)
    return [LocalCandidate(**c) for c in local.candidates(repo.url, repo.name)]


async def _local_path(services, repo) -> Path:
    if repo.local_path:
        return local.check_local(repo.local_path)
    found = local.candidates(repo.url, repo.name)
    exact = [c for c in found if c["match"] == "exact"]
    if len(exact) == 1:
        # One checkout of exactly this repo: remember it.
        from agent_dashboard.repos.models import RepoPatch  # noqa: PLC0415

        await services.get("repos").update(repo.id, RepoPatch(local_path=exact[0]["path"]))
        return Path(exact[0]["path"])
    listed = ", ".join(c["path"] for c in found[:6]) or "none found"
    raise HTTPException(
        409,
        f"Set the local checkout of {repo.name} first (candidates: {listed}).",
    )


def default_name(branch: str) -> str:
    parts = branch.split("/")
    return "/".join(parts[2:]) if parts[0] == "agents" and len(parts) > 2 else branch


@router.post("/api/repos/{repo_id}/export", response_model=Exported)
async def export_branch(repo_id: str, body: ExportBody, services: ServicesDep) -> Exported:
    repo = _repo(services, repo_id)
    target = await _local_path(services, repo)
    mirror = services.get("repos").mirror(repo)
    try:
        branch = await git.check_branch(body.branch.removeprefix("refs/heads/"))
        name = await git.check_branch((body.name or default_name(branch)).strip(), "local branch")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        sha = (
            await git.run(["rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}"], mirror)
        ).stdout.strip()
        spec = f"{'+' if body.force else ''}refs/heads/{branch}:refs/heads/{name}"
        await git.run(
            ["-C", str(target), "fetch", "--no-tags", "--no-write-fetch-head", str(mirror), spec],
            timeout=git.NETWORK_TIMEOUT_S,
        )
    except GitError as exc:
        text = str(exc)
        if "non-fast-forward" in text or "rejected" in text:
            text += (
                f"\n(the local branch {name} has commits the export does not: pick another "
                "name or export with force)"
            )
        elif "checked out" in text:
            text += f"\n(switch away from {name} in {target} or pick another name)"
        raise HTTPException(409, text) from None
    opened = _launch(target).ide if body.open else None
    return Exported(local_path=str(target), branch=name, sha=sha, opened=opened)


@router.post("/api/repos/{repo_id}/open-ide", response_model=Opened)
async def open_repo(repo_id: str, services: ServicesDep) -> Opened:
    repo = _repo(services, repo_id)
    return _launch(await _local_path(services, repo))
