"""Control operations behind ``anet repo`` (PLAN.md 11.10).

``repos.list`` and ``repos.submit`` need no capability (every agent that sees a repo may hand
work in); ``repos.fetch``, ``repos.publish``, ``repos.drop`` and ``repos.ci`` need
``repos.manage`` and cover the repos of the caller's level and below. ``repos.share`` and
``repos.unshare`` hand a repo over to the caller's level or below it: allowed with
``repos.manage`` for the repo, or for a manager and the repos it sees
(``RepoService.hand_over_refusal``). No operation adds, removes or edits a repo.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import Field

from agent_dashboard.capabilities.operations import Args, Call, operation
from agent_dashboard.capabilities.registry import ControlDenied, ControlError
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.repos import ci
from agent_dashboard.repos.git import GitError, check_branch
from agent_dashboard.repos.service import RepoConflict, RepoService
from agent_dashboard.repos.shares import RepoShares


def _service(call: Call) -> RepoService:
    return call.service("repos")


def _find(call: Call, name: str, manage: bool = False):
    try:
        return _service(call).find(call.caller, name, manage=manage)
    except PermissionError as exc:
        raise ControlDenied(str(exc)) from None


def _errors(exc: Exception, what: str) -> Exception:
    if isinstance(exc, PermissionError):
        return ControlDenied(f"{what}: {exc}")
    return ControlError(f"{what}: {exc}")


class NoArgs(Args):
    pass


class RepoRef(Args):
    repo: str = Field(max_length=200, description="repo name")


class SubmitArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    branch: str = Field(max_length=200, description="branch name in your clone")
    sha: str = Field(max_length=64, description="commit the branch points to")
    staged: str | None = Field(None, max_length=64, description="outbox folder of the bundle")
    bundle: str | None = Field(None, max_length=64, description="bundle file name (repo.bundle)")


class PublishArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    branch: str = Field(max_length=250, description="branch of the mirror, e.g. agents/bob/fix")
    target: str | None = Field(None, max_length=200, description="branch on the forge")
    force: bool = Field(False, description="force-with-lease against the last fetch")
    reason: str = Field("", max_length=2000, description="why (required with force)")


class DropArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    branch: str = Field(max_length=250, description="agents/<slug>/<branch> to delete")


@operation(
    "repos.list",
    None,
    "Repos you can see: clone path, default branch, last fetch, agent branches.",
    NoArgs,
)
async def repos_list(call: Call, args: NoArgs) -> dict[str, Any]:
    service = _service(call)
    state = call.services.graph.load()
    out = []
    for repo in service.list(call.caller.project):
        visible = service.visible(state, call.caller, repo)
        manage = service.manages(state, call.caller, repo)
        if not (visible or manage):
            continue
        branches = await service.branches(repo.id)
        out.append(
            {
                "name": repo.name,
                "clone_path": service.clone_path(call.caller, repo),
                "default_branch": repo.default_branch,
                "status": repo.status,
                "error": repo.error,
                "last_fetch_at": repo.last_fetch_at,
                "level": repo.level,
                "publish": repo.publish,
                "protected": repo.protected,
                "you_manage": manage,
                "shares": [
                    {
                        "form": sh.form,
                        "ref": sh.ref,
                        "name": sh.name,
                        "path": sh.path,
                        "level": sh.level.model_dump(),
                    }
                    for sh in repo.shares
                ],
                "agent_branches": [
                    {"name": b.name, "agent": b.agent, "sha": b.sha, "subject": b.subject}
                    for b in branches.agents
                ],
            }
        )
    return {"repos": out}


@operation(
    "repos.submit",
    None,
    "Hand a branch in (use `anet repo submit` inside your clone; it makes the bundle).",
    SubmitArgs,
)
async def repos_submit(call: Call, args: SubmitArgs) -> dict[str, Any]:
    try:
        return await _service(call).submit(
            call.caller, args.repo, args.branch, args.sha, args.staged, args.bundle
        )
    except (ValueError, PermissionError, RepoConflict, GitError) as exc:
        raise _errors(exc, "repos.submit") from None


@operation("repos.fetch", "repos.manage", "Fetch a repo from its forge into the mirror.", RepoRef)
async def repos_fetch(call: Call, args: RepoRef) -> dict[str, Any]:
    repo = _find(call, args.repo, manage=True)
    repo, moved = await _service(call).fetch(repo.id)
    if repo.error:
        raise ControlError(f"repos.fetch: {repo.error}")
    return {
        "repo": repo.name,
        "status": repo.status,
        "last_fetch_at": repo.last_fetch_at,
        "moved": {name: {"from": old, "to": new} for name, (old, new) in moved.items()},
        "default_branch_moved": repo.default_branch in moved,
    }


@operation(
    "repos.publish",
    "repos.manage",
    "Push a branch of the mirror to the forge; published at once or waiting for the user.",
    PublishArgs,
)
async def repos_publish(call: Call, args: PublishArgs) -> dict[str, Any]:
    repo = _find(call, args.repo, manage=True)
    if args.force and not args.reason.strip():
        raise ControlError("repos.publish: --force needs a stated reason (--reason)")
    try:
        req = await _service(call).request_publish(
            call.caller, repo, args.branch, args.target, args.force, args.reason.strip()
        )
    except (ValueError, RepoConflict, GitError) as exc:
        raise _errors(exc, "repos.publish") from None
    answer = {
        "pending": "waiting for the user",
        "published": "published",
        "failed": "failed",
    }.get(req.status, req.status)
    return {
        "result": answer,
        "request": req.id,
        "source": req.source,
        "target": req.target,
        "commits": len(req.commits),
        "error": req.error,
        "output": req.output,
    }


class CiArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    mr: int | None = Field(
        None, ge=1, description="merge request (GitLab) or pull request (GitHub) number"
    )
    branch: str | None = Field(None, max_length=200, description="branch (default: the repo's)")
    project: str | None = Field(
        None,
        max_length=200,
        description="group/name on the repo's host (default: the repo's CI project)",
    )


@operation(
    "repos.ci",
    "repos.manage",
    "Failed jobs of the current CI runs (GitLab pipelines, GitHub Actions), read by the host with "
    "the user's token: with no mr or branch, the default branch and every open merge or pull "
    "request; logs land in your shared folder.",
    CiArgs,
)
async def repos_ci(call: Call, args: CiArgs) -> dict[str, Any]:
    repo = _find(call, args.repo, manage=True)
    if args.mr is not None and args.branch:
        raise ControlError("repos.ci: give --mr or --branch, not both")
    if args.branch:
        try:
            await check_branch(args.branch)
        except (ValueError, GitError) as exc:
            raise _errors(exc, "repos.ci") from None
    folders = call.services.extras.get("shared")
    if folders is None:
        raise ControlError("repos.ci: the shared folder is not available on this host")
    try:
        seen = call.services.runtimes.get(call.caller.runtime).agent_paths(call.caller).shared
    except Exception as exc:
        raise ControlError(f"repos.ci: no shared folder for you: {exc}") from None
    folder = folders.for_agent(call.caller)
    agent_dir = folder.agents / call.caller.id
    try:
        agent_dir.mkdir(parents=True, exist_ok=True)
        agent_dir.chmod(0o755)
        out = ci.new_report_dir(agent_dir / "ci")
        report = await asyncio.to_thread(
            ci.failed_jobs,
            repo.url,
            out,
            args.mr,
            args.branch,
            args.project or repo.ci_project,
            repo.default_branch,
        )
    except ci.CiError as exc:
        raise ControlError(f"repos.ci: {exc}") from None
    except OSError as exc:
        raise ControlError(f"repos.ci: writing the report failed: {exc}") from None
    keys = (
        "name",
        "id",
        "web_url",
        "failure_reason",
        "failed_steps",
        "allow_failure",
        "log",
        "error",
    )
    return {
        "folder": f"{seen.rstrip('/')}/agents/{call.caller.id}/ci/{out.name}",
        "forge": report["forge"],
        "project": report["project"],
        "contexts": [
            {
                "context": c["context"],
                "runs": c["runs"],
                "jobs": [{k: j.get(k) for k in keys if j.get(k) is not None} for j in c["jobs"]],
                "triggers": [{"name": t["name"], "status": t["status"]} for t in c["triggers"]],
                "truncated": bool(c.get("truncated")),
            }
            for c in report["contexts"]
        ],
        "truncated": bool(report.get("truncated")),
        "errors": report["errors"],
    }


@operation("repos.drop", "repos.manage", "Delete an agents/* branch in the mirror.", DropArgs)
async def repos_drop(call: Call, args: DropArgs) -> dict[str, Any]:
    repo = _find(call, args.repo, manage=True)
    try:
        ref = await _service(call).drop(call.caller, repo, args.branch)
    except (ValueError, RepoConflict, GitError) as exc:
        raise _errors(exc, "repos.drop") from None
    return {"dropped": ref}


class ShareArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    form: Literal["mirror", "checkout"] = Field("checkout", description="mirror or checkout")
    ref: str | None = Field(None, max_length=200, description="branch for a checkout")
    name: str | None = Field(None, max_length=120, description="folder name")
    at: str | None = Field(
        None, max_length=200, description="group or agent at your level or below (default: yours)"
    )


class UnshareArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    name: str | None = Field(None, max_length=120, description="folder name")
    at: str | None = Field(
        None, max_length=200, description="group or agent at your level or below (default: yours)"
    )


class BundleArgs(Args):
    bundle: str = Field(max_length=120, description="bundle id or name")
    repo: str = Field(max_length=200, description="repo name")
    form: Literal["mirror", "checkout"] = Field("checkout", description="mirror or checkout")
    ref: str | None = Field(None, max_length=200, description="branch for a checkout")


def level_at(call: Call, at: str | None):
    """The share level ``--at`` names: the caller's level or below it."""
    try:
        return RepoShares.level_at(call.state(), call.caller, at)
    except PermissionError as exc:
        raise ControlDenied(str(exc)) from None
    except (GraphError, NotFound) as exc:
        raise ControlError(str(exc)) from None


def hands_over(agent) -> bool:
    """Managers and agents holding repos.manage hand repos and bundles over (downwards)."""
    from agent_dashboard.capabilities.registry import effective_capabilities  # noqa: PLC0415

    return agent.options.manager or "repos.manage" in effective_capabilities(agent)


def _hand_over_target(call: Call, name: str, at: str | None):
    """The repo and level of a share/unshare: managers and repos.manage holders only."""
    caller = call.caller
    if not hands_over(caller):
        raise ControlDenied(
            "handing a repo over needs repos.manage or the manager role; ask your manager or "
            "the RepoController of your level"
        )
    repo = _find(call, name)
    level = level_at(call, at)
    refusal = _service(call).hand_over_refusal(call.services.graph.load(), caller, repo, level)
    if refusal:
        raise ControlDenied(refusal)
    return repo, level


@operation(
    "repos.share",
    None,
    "Hand a repo over to your level or one below it (--at a group or agent in your scope), "
    "as mirror or checkout. Needs repos.manage for the repo, or the manager role.",
    ShareArgs,
    available=hands_over,
)
async def repos_share(call: Call, args: ShareArgs) -> dict[str, Any]:
    repo, level = _hand_over_target(call, args.repo, args.at)
    try:
        record = await _service(call).share_as_agent(
            call.caller, repo, args.form, args.ref, args.name, level
        )
    except (ValueError, PermissionError, RepoConflict, GitError, GraphError) as exc:
        raise _errors(exc, "repos.share") from None
    return {
        "share": record.id,
        "form": record.form,
        "ref": record.ref,
        "path": record.path,
        "level": record.level.model_dump(),
    }


@operation(
    "repos.unshare",
    None,
    "Remove a share of a repo at your level or one below it (--at).",
    UnshareArgs,
    available=hands_over,
)
async def repos_unshare(call: Call, args: UnshareArgs) -> dict[str, Any]:
    service = _service(call)
    repo, level = _hand_over_target(call, args.repo, args.at)
    found = service.own_shares(call.caller, repo, args.name, level)
    where = "your level" if not args.at else args.at
    if not found:
        raise ControlError(f"repos.unshare: repo {repo.name} is not shared at {where}")
    if len(found) > 1:
        names = ", ".join(s.name for s in found)
        raise ControlError(
            f"repos.unshare: shared more than once at {where}; give --name ({names})"
        )
    await service.shares.unshare(found[0].id)
    return {"unshared": found[0].path}


@operation(
    "repos.bundle",
    "repos.manage",
    "Add a repo to a file bundle made by repo commands (never one the user wrote).",
    BundleArgs,
)
async def repos_bundle(call: Call, args: BundleArgs) -> dict[str, Any]:
    from agent_dashboard.sharing.bundles import ID_RE, slug_of  # noqa: PLC0415
    from agent_dashboard.sharing.models import BundleBody, BundleEntry  # noqa: PLC0415

    repo = _find(call, args.repo, manage=True)
    if args.form == "checkout" and args.ref:
        try:
            await check_branch(args.ref.removeprefix("refs/heads/"), "ref")
        except ValueError as exc:
            raise ControlError(f"repos.bundle: {exc}") from None
    store = call.service("sharing").bundles
    existing = None
    for bundle in store.list():
        if args.bundle in (bundle.id, bundle.name):
            existing = bundle
            break
    if existing is not None and existing.managed_by != "repos":
        raise ControlDenied(
            f"bundle {existing.name} was written by the user; agents change only bundles made "
            "by repo commands. Pick another bundle name."
        )
    entry = BundleEntry(repo=repo.name, as_=args.form, ref=args.ref)
    if existing is None:
        if not ID_RE.match(slug_of(args.bundle)):
            raise ControlError("repos.bundle: invalid bundle name")
        body = BundleBody(name=args.bundle, entries=[entry], managed_by="repos")
        bundle = store.put(None, body)
    else:
        entries = [e for e in existing.entries if e.repo != repo.name] + [entry]
        body = BundleBody(
            name=existing.name,
            description=existing.description,
            entries=entries,
            managed_by="repos",
        )
        bundle = store.put(existing.id, body)
    call.services.bus.publish("bundle.updated", {"id": bundle.id})
    return {"bundle": bundle.id, "entries": len(bundle.entries)}
