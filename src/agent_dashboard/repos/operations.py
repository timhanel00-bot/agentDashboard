"""Control operations behind ``anet repo`` (PLAN.md 11.10).

``repos.list`` and ``repos.submit`` need no capability (every agent that sees a repo may hand
work in); the others need ``repos.manage``. What reads or writes the forge (``repos.fetch``,
``repos.ci``, ``repos.pr_show``; ``repos.publish`` and ``repos.pr_*`` with their own option on
top) covers every repo of the caller's project (``RepoService.reaches``); what changes what
other agents have in the dashboard (``repos.drop``, ``repos.bundle``, sharing) the repos of the
caller's level and below (``RepoService.manages``). ``repos.share`` and
``repos.unshare`` hand a repo over to the caller's level or below it: allowed with
``repos.manage`` for the repo, or for a manager and the repos it sees
(``RepoService.hand_over_refusal``). With the ``repos.configure`` option on top,
``repos.add``, ``repos.set`` and ``repos.remove`` edit the project's repo entries as the Repos
view does: a forge URL only (never a path on the host), at the top level of the project.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field

from agent_dashboard.capabilities.operations import Args, Call, operation
from agent_dashboard.capabilities.registry import ControlDenied, ControlError
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.repos import ci
from agent_dashboard.repos.git import GitError, check_branch
from agent_dashboard.repos.models import Repo, RepoCreate, RepoPatch
from agent_dashboard.repos.service import RepoConflict, RepoService, RepoSide
from agent_dashboard.repos.shares import RepoShares


def _service(call: Call) -> RepoService:
    return call.service("repos")


def _find(call: Call, name: str, side: RepoSide = "see"):
    try:
        return _service(call).find(call.caller, name, side)
    except PermissionError as exc:
        raise ControlDenied(str(exc)) from None


def _errors(exc: Exception, what: str) -> Exception:
    if isinstance(exc, PermissionError):
        return ControlDenied(f"{what}: {exc}")
    return ControlError(f"{what}: {exc}")


def _public_url(repo: Repo) -> str | None:
    # Never disclose host paths, URL credentials, query strings or fragments.
    if not repo.destination[0]:
        return None
    if "://" not in repo.url:
        return repo.url
    parsed = urlsplit(repo.url)
    return parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()


def _route(repo: Repo) -> dict[str, Any]:
    host, push = repo.destination
    ci_project = repo.ci_project or push
    changes = repo.change_project or ci_project
    return {
        "url": _public_url(repo),
        "role": repo.role,
        "forge_host": host,
        "push_project": push,
        "ci_project": ci_project,
        "change_project": changes,
        "targets_differ": len({push, changes, ci_project}) > 1,
    }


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
    project: str | None = Field(None, max_length=300, description="expected push owner/name")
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
    "Visible repos, push, change and CI projects, role, clone path, last fetch and branches.",
    NoArgs,
)
async def repos_list(call: Call, args: NoArgs) -> dict[str, Any]:
    service = _service(call)
    state = call.services.graph.load()
    out = []
    for repo in service.list(call.caller.project):
        visible = service.visible(state, call.caller, repo)
        manage = service.manages(state, call.caller, repo)
        forge = service.reaches(call.caller, repo)
        if not (visible or manage or forge):
            continue
        branches = await service.branches(repo.id)
        out.append(
            {
                **_route(repo),
                "name": repo.name,
                "clone_path": service.clone_path(call.caller, repo),
                "default_branch": repo.default_branch,
                "status": repo.status,
                "error": repo.error,
                "last_fetch_at": repo.last_fetch_at,
                "level": repo.level,
                "protected": repo.protected,
                # Drop, bundle and share it (its level is the caller's or below).
                "you_manage": manage,
                # Fetch, CI and pull requests; publish with its option (every repo of the project).
                "you_reach_forge": forge,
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


class RepoAddArgs(Args):
    url: str = Field(max_length=2000, description="forge URL: https://, ssh:// or user@host:path")
    name: str | None = Field(None, max_length=100, description="name (default: from the URL)")
    default_branch: str | None = Field(None, max_length=200, description="default: remote HEAD")
    protected: list[str] | None = Field(None, max_length=50, description="protected branch globs")
    forge_account: str | None = Field(None, max_length=100, description="login to act as")


class RepoSetArgs(Args):
    name: str | None = Field(None, max_length=64, description="rename the entry")
    repo: str = Field(max_length=200, description="repo name")
    default_branch: str | None = Field(None, max_length=200)
    protected: list[str] | None = Field(None, max_length=50)
    # "" clears, as in the Repos view.
    ci_project: str | None = Field(None, max_length=300, description="owner/name whose CI is read")
    change_project: str | None = Field(
        None, max_length=300, description="owner/name pull or merge requests go to"
    )
    forge_account: str | None = Field(None, max_length=100, description="login to act as")


def _forge_url(url: str) -> str:
    """Agents add forge repos only: a path or ``file://`` would mirror a folder of the host."""
    url = url.strip()
    if url.startswith(("https://", "ssh://")) or (
        "@" in url.split(":", 1)[0] and ":" in url and not url.startswith("/")
    ):
        return url
    raise ControlDenied(
        "repos.add: give a forge URL (https://, ssh:// or user@host:path); paths and file:// "
        "URLs are for the user only"
    )


def _summary(repo) -> dict[str, Any]:
    note = {}
    if repo.forge_account and not repo.url.startswith("https://"):
        note["note"] = (
            "over SSH the key decides who pushes; use the https URL to push as "
            f"{repo.forge_account} too"
        )
    return {
        **note,
        "repo": repo.name,
        "url": _public_url(repo),
        "role": repo.role,
        "status": repo.status,
        "default_branch": repo.default_branch,
        "protected": repo.protected,
        "ci_project": repo.ci_project,
        "change_project": repo.change_project,
        "forge_account": repo.forge_account,
    }


@operation(
    "repos.add",
    "repos.configure",
    "Dashboard internal: add an entry for a forge repo to the project's Repos view (top "
    "level); the dashboard clones it. Nothing changes on the forge.",
    RepoAddArgs,
)
async def repos_add(call: Call, args: RepoAddArgs) -> dict[str, Any]:
    body = RepoCreate(
        project_id=call.caller.project,
        url=_forge_url(args.url),
        name=args.name,
        default_branch=args.default_branch,
        level=None,
        protected=args.protected,
        forge_account=args.forge_account,
    )
    try:
        repo = await _service(call).create(body)
    except (GraphError, RepoConflict, ValueError) as exc:
        raise _errors(exc, "repos.add") from None
    return _summary(repo)


@operation(
    "repos.set",
    "repos.configure",
    "Dashboard internal: edit a repo entry (default and protected branches, CI project, where "
    "pull requests go, the forge account). Nothing changes on the forge.",
    RepoSetArgs,
)
async def repos_set(call: Call, args: RepoSetArgs) -> dict[str, Any]:
    repo = _find(call, args.repo, "forge")
    given = args.model_dump(exclude_unset=True)
    given.pop("repo", None)
    if not given:
        raise ControlError("repos.set: name at least one field to change")
    try:
        repo = await _service(call).update(repo.id, RepoPatch(**given))
    except (GraphError, RepoConflict, ValueError) as exc:
        raise _errors(exc, "repos.set") from None
    return _summary(repo)


@operation(
    "repos.remove",
    "repos.configure",
    "Dashboard internal: remove a repo entry and its mirror (agents' unpublished branches in "
    "it go too). The repository on the forge stays.",
    RepoRef,
)
async def repos_remove(call: Call, args: RepoRef) -> dict[str, Any]:
    repo = _find(call, args.repo, "forge")
    await _service(call).remove(repo.id)
    return {"removed": repo.name}


@operation("repos.fetch", "repos.manage", "Fetch a repo from its forge into the mirror.", RepoRef)
async def repos_fetch(call: Call, args: RepoRef) -> dict[str, Any]:
    repo = _find(call, args.repo, "forge")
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
    "repos.publish",
    "Request a push. Repeat fast-forwards can use a user-approved route.",
    PublishArgs,
)
async def repos_publish(call: Call, args: PublishArgs) -> dict[str, Any]:
    repo = _find(call, args.repo, "forge")
    if args.force and not args.reason.strip():
        raise ControlError("repos.publish: --force needs a stated reason (--reason)")
    try:
        req = await _service(call).request_publish(
            call.caller,
            repo,
            args.branch,
            args.target,
            args.force,
            args.reason.strip(),
            expected_project=args.project,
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
        **_route(repo),
        "forge_project": req.forge_project,
        "scope": req.scope,
        "source": req.source,
        "target": req.target,
        "commits": len(req.commits),
        "push": req.push,
        "overwrites": len(req.overwrites),
        "error": req.error,
        "output": req.output,
    }


class DeleteBranchArgs(RepoRef):
    branch: str = Field(max_length=200)
    reason: str = Field(min_length=1, max_length=2000)


@operation(
    "repos.delete_branch",
    "repos.publish",
    "Request deletion of one fetched, unprotected forge branch. Always asks the user.",
    DeleteBranchArgs,
)
async def delete_branch(call: Call, args: DeleteBranchArgs) -> dict[str, Any]:
    repo = _find(call, args.repo, "forge")
    try:
        req = await _service(call).request_publish(
            call.caller, repo, args.branch, args.branch, False, args.reason.strip(), delete=True
        )
    except (ValueError, RepoConflict, GitError) as exc:
        raise _errors(exc, "repos.delete_branch") from None
    return {
        **_route(repo),
        "request": req.id,
        "target": req.target,
        "sha": req.expected_sha,
        "result": "waiting for the user",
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
        description="group/name on the repo's host, for runs and changes (default: the repo's "
        "CI project for runs, its change project for merge or pull requests)",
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
    repo = _find(call, args.repo, "forge")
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
            args.project or repo.change_project,
            repo.forge_token,
            repo.forge_account,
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
    repo = _find(call, args.repo, "local")
    try:
        ref = await _service(call).drop(call.caller, repo, args.branch)
    except (ValueError, RepoConflict, GitError) as exc:
        raise _errors(exc, "repos.drop") from None
    return {"dropped": ref}


class PrShowArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    number: int | None = Field(None, ge=1, description="pull or merge request (default: list)")


class PrArgs(Args):
    repo: str = Field(max_length=200, description="repo name")
    number: int = Field(ge=1, description="pull or merge request")
    reason: str = Field("", max_length=1000, description="shown to the user")


class PrOpenArgs(Args):
    target_project: str | None = Field(
        None,
        min_length=1,
        max_length=300,
        description="one request only, owner/name on this forge (--target-project)",
    )
    repo: str = Field(max_length=200, description="repo name")
    branch: str = Field(max_length=250, description="published branch on the forge")
    target: str | None = Field(None, max_length=250, description="default: the default branch")
    title: str = Field(min_length=1, max_length=250)
    body: str = Field("", max_length=60_000, description="description, Markdown")
    draft: bool = False
    reason: str = Field("", max_length=1000, description="shown to the user")


class PrEditArgs(PrArgs):
    title: str | None = Field(None, min_length=1, max_length=250)
    body: str | None = Field(None, max_length=60_000, description="replaces the description")
    target: str | None = Field(None, max_length=250)


class PrCommentArgs(PrArgs):
    body: str = Field(min_length=1, max_length=60_000, description="Markdown")


class PrApproveArgs(PrArgs):
    body: str = Field("", max_length=60_000, description="text of the review")


class PrMergeArgs(PrArgs):
    method: Literal["merge", "squash", "rebase"] = "merge"


@operation(
    "repos.pr_show",
    "repos.manage",
    "Read a pull or merge request (title, text, branches, state), or list the open ones.",
    PrShowArgs,
)
async def repos_pr_show(call: Call, args: PrShowArgs) -> dict[str, Any]:
    repo = _find(call, args.repo, "forge")
    try:
        return await _service(call).changes.show(repo, args.number)
    except (ci.CiError, KeyError, TypeError) as exc:
        raise ControlError(f"repos.pr_show: {exc}") from None


async def _ask(call: Call, action: str, args: Any, **fields: Any) -> dict[str, Any]:
    """Put a change request before the user; every one waits for the decision."""
    repo = _find(call, args.repo, "forge")
    for field in ("title", "reason"):
        text = getattr(args, field, None)
        if text is not None and (text != text.strip() or "\n" in text):
            raise ControlError(f"repos.pr_{action}: {field} must be one line without outer spaces")
    for branch in (fields.get("source"), fields.get("target")):
        if branch:
            try:
                await check_branch(branch)
            except (ValueError, GitError) as exc:
                raise _errors(exc, f"repos.pr_{action}") from None
    try:
        req = await _service(call).changes.ask(
            call.caller, repo, action, reason=args.reason, **fields
        )
    except (ci.CiError, GraphError, KeyError, TypeError) as exc:
        raise ControlError(f"repos.pr_{action}: {exc}") from None
    return {
        "result": "waiting for the user",
        "request": req.id,
        "project": req.project,
        "account": req.account,
        "number": req.number,
    }


@operation(
    "repos.pr_open",
    "repos.pr",
    "Ask the user to open a pull or merge request from a published branch.",
    PrOpenArgs,
)
async def repos_pr_open(call: Call, args: PrOpenArgs) -> dict[str, Any]:
    project = None
    if args.target_project is not None:
        if not call.caller.options.cross_project:
            raise ControlDenied("this role cannot override the target project")
        try:
            project = ci.check_project(args.target_project)
        except ci.CiError as exc:
            raise ControlError(str(exc)) from None
    if args.branch.startswith("agents/"):
        raise ControlError(
            "repos.pr_open: publish the branch first and name it as it is on the forge"
        )
    repo = _find(call, args.repo, "forge")
    return await _ask(
        call, "open", args, source=args.branch, target=args.target or repo.default_branch,
        title=args.title, body=args.body, draft=args.draft, target_project=project,
    )  # fmt: skip


@operation(
    "repos.pr_edit",
    "repos.pr",
    "Ask the user to change the title, text or target of a pull or merge request.",
    PrEditArgs,
)
async def repos_pr_edit(call: Call, args: PrEditArgs) -> dict[str, Any]:
    return await _ask(
        call, "edit", args, number=args.number, target=args.target, title=args.title,
        body=args.body,
    )  # fmt: skip


@operation(
    "repos.pr_close",
    "repos.close",
    "Ask the user to close a pull or merge request without merging it (superseded, abandoned).",
    PrArgs,
)
async def repos_pr_close(call: Call, args: PrArgs) -> dict[str, Any]:
    return await _ask(call, "close", args, number=args.number)


@operation(
    "repos.pr_comment",
    "repos.comment",
    "Ask the user to post a comment on a pull or merge request.",
    PrCommentArgs,
)
async def repos_pr_comment(call: Call, args: PrCommentArgs) -> dict[str, Any]:
    return await _ask(call, "comment", args, number=args.number, body=args.body)


@operation(
    "repos.pr_approve",
    "repos.approve",
    "Ask the user to approve a pull or merge request in their name.",
    PrApproveArgs,
)
async def repos_pr_approve(call: Call, args: PrApproveArgs) -> dict[str, Any]:
    return await _ask(call, "approve", args, number=args.number, body=args.body)


@operation(
    "repos.pr_automerge",
    "repos.automerge",
    "Ask the user to switch on auto-merge (merges once the checks pass, at once if they have).",
    PrMergeArgs,
)
async def repos_pr_automerge(call: Call, args: PrMergeArgs) -> dict[str, Any]:
    return await _ask(call, "automerge", args, number=args.number, method=args.method)


@operation(
    "repos.pr_merge",
    "repos.merge",
    "Ask the user to merge a pull or merge request.",
    PrMergeArgs,
)
async def repos_pr_merge(call: Call, args: PrMergeArgs) -> dict[str, Any]:
    return await _ask(call, "merge", args, number=args.number, method=args.method)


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

    repo = _find(call, args.repo, "local")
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


class ForgeRepoArgs(Args):
    path: str = Field(max_length=300, description="owner/name on the forge")
    host: str = Field("github.com", max_length=253, description="forge host")
    reason: str = Field("", max_length=2000, description="why, shown to the user")
    account: str | None = Field(
        None,
        max_length=100,
        description="login to act as (default: the owner when it is logged in, else the host's)",
    )


class ForgeCreateArgs(ForgeRepoArgs):
    public: bool = Field(False, description="public instead of private")
    description: str = Field("", max_length=350, description="one line shown on the forge")


async def _ask_forge(call: Call, action: str, args: ForgeRepoArgs, **more: Any) -> dict[str, Any]:
    what = f"repos.forge_{action}"
    try:
        req = await _service(call).forge_repos.ask(
            call.caller,
            action,
            args.host,
            args.path,
            reason=args.reason,
            account=args.account,
            **more,
        )
    except (GraphError, ci.CiError, PermissionError) as exc:
        raise _errors(exc, what) from None
    return {
        "request": req.id,
        "status": "waiting for the user",
        "forge": req.forge,
        "account": req.account,
        "path": req.path,
    }


@operation(
    "repos.forge_create",
    "repos.create",
    "Ask to create a repository on the forge (private unless --public); the user approves it.",
    ForgeCreateArgs,
)
async def repos_forge_create(call: Call, args: ForgeCreateArgs) -> dict[str, Any]:
    if "\n" in args.description or "\r" in args.description:
        raise ControlError("repos.forge_create: the description is one line")
    return await _ask_forge(
        call, "create", args, private=not args.public, description=args.description.strip()
    )


class ForgeArchiveArgs(ForgeRepoArgs):
    undo: bool = Field(False, description="unarchive instead")


@operation(
    "repos.forge_archive",
    "repos.archive",
    "Ask to archive (or with undo, unarchive) a forge repository; the user approves it.",
    ForgeArchiveArgs,
)
async def repos_forge_archive(call: Call, args: ForgeArchiveArgs) -> dict[str, Any]:
    return await _ask_forge(call, "unarchive" if args.undo else "archive", args)


@operation(
    "repos.forge_delete",
    "repos.delete",
    "Ask to delete a forge repository for good; the user approves it.",
    ForgeRepoArgs,
)
async def repos_forge_delete(call: Call, args: ForgeRepoArgs) -> dict[str, Any]:
    return await _ask_forge(call, "delete", args)
