"""Change requests: what agents ask to write on the forge beside a push (PLAN.md 11.16).

A *change* is a pull request (GitHub) or merge request (GitLab). Opening and editing one,
commenting, approving, auto-merge and merging each need their own capability, and every request
waits for the user: it becomes an attention item that shows
the account, the project and the exact text. Nothing is sent before the user approves.

What was approved is what is sent. The request keeps the text, the account and the state of the
branch or change it was made for; on approval the host reads that state again and refuses when
it moved. Merging and approving also pass the commit to the forge, which refuses another one.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.repos.ci import forge_project
from agent_dashboard.repos.forges import CiError, Forge, forge_for
from agent_dashboard.repos.models import ChangeRequest, ChangeState, Repo
from agent_dashboard.store import new_id

log = logging.getLogger(__name__)

# Actions that stand for one exact commit.
PINNED = {"approve", "automerge", "merge"}
WHAT = {
    "open": "open a {noun}",
    "edit": "edit {mark}{number}",
    "close": "close {mark}{number} without merging",
    "comment": "comment on {mark}{number}",
    "approve": "approve {mark}{number}",
    "automerge": "switch on auto-merge for {mark}{number}",
    "merge": "merge {mark}{number}",
}


class RepoChanges:
    def __init__(self, repos: Any) -> None:
        self.repos = repos
        self.store = repos.store

    # ------------------------------------------------------------------ storage

    def get(self, request_id: str) -> ChangeRequest:
        row = self.store.query_one("SELECT data FROM repo_change_requests WHERE id=?", [request_id])
        if row is None:
            raise NotFound(f"unknown change request {request_id}")
        return ChangeRequest.model_validate_json(row["data"])

    def list(self, project_id: str, limit: int = 200) -> list[ChangeRequest]:
        rows = self.store.query(
            "SELECT data FROM repo_change_requests WHERE project=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            [project_id, limit],
        )
        return [ChangeRequest.model_validate_json(r["data"]) for r in rows]

    def _save(self, req: ChangeRequest, project_id: str, insert: bool = False) -> ChangeRequest:
        if insert:
            self.store.execute(
                "INSERT INTO repo_change_requests(id, repo, project, created_at, data) "
                "VALUES(?,?,?,?,?)",
                [req.id, req.repo_id, project_id, req.created_at, req.model_dump_json()],
            )
        else:
            self.store.execute(
                "UPDATE repo_change_requests SET data=? WHERE id=?",
                [req.model_dump_json(), req.id],
            )
        self.repos.changed(project_id)
        return req

    def drop_repo(self, repo_id: str) -> None:
        """The repo goes: so do its requests and their attention items."""
        rows = self.store.query("SELECT data FROM repo_change_requests WHERE repo=?", [repo_id])
        for row in rows:
            req = ChangeRequest.model_validate_json(row["data"])
            if req.status == "pending":
                self.repos._resolve_attention(req)
        self.store.execute("DELETE FROM repo_change_requests WHERE repo=?", [repo_id])

    def resume(self) -> None:
        """At startup: a request that was being sent when the dashboard stopped has an unknown
        outcome. It is never sent again by itself."""
        for row in self.store.query("SELECT project, data FROM repo_change_requests"):
            req = ChangeRequest.model_validate_json(row["data"])
            if req.status == "running":
                req.status = "failed"
                req.error = "the dashboard stopped while sending this; look at the forge first"
                self._save(req, row["project"])

    # ------------------------------------------------------------------ the forge

    @staticmethod
    def _forge(repo: Repo) -> tuple[Forge, str, str]:
        """``(forge, project of the changes, own project)``: ``Repo.change_project``, else a
        fork's upstream (``Repo.ci_project``), else the repo's own project."""
        host, own = forge_project(repo.url)
        project = repo.change_project or repo.ci_project or own
        return forge_for(host, repo.forge_account, repo.forge_token), project, own

    @staticmethod
    def other_target(repo: Repo, project: str) -> str:
        return (
            f"changes of {repo.name} go to {project}; another target needs the user's option "
            "'Reaches other projects'"
        )

    async def show(self, repo: Repo, number: int | None) -> dict[str, Any]:
        """Read only: one change, or the numbers of the open ones."""

        def read() -> dict[str, Any]:
            forge, project, own = self._forge(repo)
            found: dict[str, Any] = {"forge": forge.kind, "project": project}
            if number is None:
                found["open"] = forge.open_changes(project, own)
            else:
                found["change"] = forge.read_change(project, number).model_dump()
            return found

        return await asyncio.to_thread(read)

    # ------------------------------------------------------------------ asking

    async def ask(
        self,
        agent: AgentNode,
        repo: Repo,
        action: str,
        *,
        number: int | None = None,
        source: str = "",
        target: str | None = None,
        title: str | None = None,
        body: str | None = None,
        draft: bool = False,
        method: str | None = None,
        reason: str = "",
        target_project: str | None = None,
    ) -> ChangeRequest:
        """Read the current state from the forge, keep it with the request and ask the user."""

        def read() -> ChangeRequest:
            forge, project, own = self._forge(repo)
            # The project the entry names is the user's choice; only another one needs more.
            override = target_project not in (None, project)
            if override:
                if not agent.options.cross_project:
                    raise CiError(self.other_target(repo, project))
                project = target_project
            req = ChangeRequest(
                host=repo.destination[0],
                target_override=override,
                id=new_id(),
                repo_id=repo.id,
                requested_by=agent.id,
                action=action,
                forge=forge.kind,
                account=forge.account_in_use(own),
                project=project,
                source_project=own,
                number=number,
                source=source,
                target=target,
                title=title,
                body=body,
                draft=draft,
                method=method,
                reason=reason,
                created_at=now_iso(),
            )
            req.project_fork_of = forge.fork_of(project)
            if action == "open":
                req.sha = forge.branch_sha(own, source)
            else:
                req.before = forge.read_change(project, number or 0)
                req.sha = req.before.sha
                if req.before.state != "open" and action != "comment":
                    raise CiError(f"{forge.change_mark}{number} is {req.before.state}")
            return req

        req = await asyncio.to_thread(read)
        if action == "edit" and not self._edits(req):
            raise GraphError("nothing would change: title, body and target are already so")
        req.attention = self._raise_item(agent, repo, req)
        return self._save(req, repo.project_id, insert=True)

    @staticmethod
    def _edits(req: ChangeRequest) -> bool:
        before = req.before
        return before is not None and any(
            new is not None and new != old
            for new, old in (
                (req.title, before.title),
                (req.body, before.body),
                (req.target, before.target),
            )
        )

    @staticmethod
    def what(req: ChangeRequest) -> str:
        github = req.forge == "github"
        return WHAT[req.action].format(
            noun="pull request" if github else "merge request",
            mark="#" if github else "!",
            number=req.number,
        )

    def _raise_item(self, agent: AgentNode, repo: Repo, req: ChangeRequest) -> str | None:
        attention = self.repos._attention()
        if attention is None:
            return None
        title = req.title or (req.before.title if req.before else "")
        fork = f" (a fork of {req.project_fork_of})" if req.project_fork_of else ""
        if req.action == "open":
            where = (
                f" IN {req.project}{fork}: from {req.source_project}:{req.source} "
                f"into {req.project}:{req.target}"
            )
        elif req.before:
            where = (
                f" IN {req.project}{fork} ({req.before.source} into "
                f"{req.project}:{req.before.target})"
            )
        else:
            where = f" IN {req.project}{fork}"
        summary = (
            f"{agent.name} asks to {self.what(req)}{where}, as {req.account}: "
            f"{title[:200]}"
            + (f". Reason: {req.reason}" if req.reason else "")
            + f" [request {req.id}]"
        )
        return attention.raise_item(agent.id, "change", summary).id

    # ------------------------------------------------------------------ deciding

    def _claim(self, request_id: str, status: str) -> tuple[ChangeRequest, str]:
        """Take a pending request, at once, so that two clicks never send it twice."""
        from agent_dashboard.repos.service import RepoConflict  # noqa: PLC0415

        req = self.get(request_id)
        if req.status != "pending":
            raise RepoConflict(f"the request is already {req.status}")
        row = self.store.query_one(
            "SELECT project FROM repo_change_requests WHERE id=?", [request_id]
        )
        req.status = status  # type: ignore[assignment]
        req.decided_at = now_iso()
        self._save(req, row["project"])
        self.repos._resolve_attention(req)
        return req, row["project"]

    async def approve(self, request_id: str) -> ChangeRequest:
        try:
            repo = self.repos.get(self.get(request_id).repo_id)
        except NotFound:
            raise GraphError("the request or its repo is gone") from None
        req, project_id = self._claim(request_id, "running")
        try:
            req.number, req.url = await asyncio.to_thread(self._send, repo, req)
            req.status = "done"
        except CiError as exc:
            req.status, req.error = "failed", str(exc)
        except Exception as exc:  # an answer of the forge this code does not expect
            log.exception("change request %s failed", req.id)
            req.status = "failed"
            req.error = f"unexpected answer of the forge ({type(exc).__name__}); look there first"
        self._save(req, project_id)
        done = "done" if req.status == "done" else "failed"
        note = f"request to {self.what(req)} in {req.project} (approved by the user): {done}"
        note += f"\n{req.url}" if req.url else ""
        note += f"\n{req.error}" if req.error else ""
        self.repos._tell_requester(req, repo, note)
        if req.status == "failed":
            what = f"The request to {self.what(req)} in {req.project}"
            self.repos.show_failure(req.requested_by, what, req.error)
        return req

    async def reject(self, request_id: str) -> ChangeRequest:
        req, _ = self._claim(request_id, "rejected")
        try:
            repo = self.repos.get(req.repo_id)
        except NotFound:
            return req
        self.repos._tell_requester(
            req, repo, f"the user rejected your request to {self.what(req)} in {req.project}"
        )
        return req

    def _send(self, repo: Repo, req: ChangeRequest) -> tuple[int | None, str]:
        """Blocking: check that everything is as the user saw it, then do it."""
        forge, project, own = self._forge(repo)
        if repo.destination[0] != req.host:
            raise CiError("forge host changed or unknown; ask again")
        if req.target_override:
            project = req.project
        if req.action == "open" and (req.target_override or project != own):
            agent = self.repos.services.graph.get_agent(req.requested_by)
            if (
                (req.target_override and not agent.options.cross_project)
                or agent.project != repo.project_id
                or "repos.pr" not in effective_capabilities(agent)
            ):
                raise CiError("the agent may no longer open this; ask again")
        if (project, own) != (req.project, req.source_project):
            raise CiError("the repo's settings name another project now; ask again")
        account = forge.account_in_use(own)
        if account != req.account:
            raise CiError(f"the host would act as {account} now, the request was for {req.account}")
        if req.action == "open":
            if forge.branch_sha(own, req.source) != req.sha:
                raise CiError(f"{req.source} moved on the forge since the request; ask again")
            return forge.open_change(
                project, own, req.source, req.target or "", req.title or "", req.body or "",
                req.draft,
            )  # fmt: skip
        number = req.number or 0
        if req.action != "comment":
            self._check_unchanged(req, forge.read_change(project, number))
        if req.action == "edit":
            url = forge.edit_change(project, number, req.title, req.body, req.target)
        elif req.action == "close":
            url = forge.close_change(project, number)
        elif req.action == "comment":
            url = forge.comment(project, number, req.body or "")
        elif req.action == "approve":
            url = forge.approve(project, number, req.sha, req.body or "")
        elif req.action == "automerge":
            url = forge.automerge(project, number, req.sha, req.method or "merge")
        else:
            url = forge.merge(project, number, req.sha, req.method or "merge")
        return req.number, url or (req.before.web_url if req.before else "")

    @staticmethod
    def _check_unchanged(req: ChangeRequest, now: ChangeState) -> None:
        before = req.before
        if now.state != "open":
            raise CiError(f"it is {now.state} now")
        if before is None:
            raise CiError("the request does not say what it was made for; ask again")
        if req.action in PINNED and (now.sha != req.sha or now.target != before.target):
            raise CiError("it has other commits or another target since the request; ask again")
        if req.action == "edit" and (now.title, now.body, now.target) != (
            before.title,
            before.body,
            before.target,
        ):
            raise CiError("its title, body or target was changed since the request; ask again")
