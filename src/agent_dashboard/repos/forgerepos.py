"""Repositories on the forge: agents ask to create, archive or delete one (options
``repos.create``, ``repos.archive``, ``repos.delete`` of ``repos.manage``).

The host acts as the account the agent names, else as the owner of the repository when this machine
has a login for it, else with the host's default token (Dashboard settings, else the forge's own
places). What it may do is what that account's token may do. Every request waits for the
user as an attention item that names the action, the forge, the account and the repository.
On approval the host reads the repository again and refuses when it changed since the agent
asked (created meanwhile, already archived, gone).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.repos.forges import CiError, Forge, check_account, forge_for, kind_of
from agent_dashboard.repos.forges.tokens import check_host
from agent_dashboard.repos.models import ForgeRepoRequest
from agent_dashboard.store import new_id

log = logging.getLogger(__name__)

SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}"
PATH_RE = re.compile(rf"{SEGMENT}(/{SEGMENT}){{1,4}}")
WHAT = {
    "create": "create the {visibility} repository {path} on {host}",
    "archive": "archive {path} on {host} (read-only, can be undone)",
    "unarchive": "unarchive {path} on {host}",
    "delete": "DELETE {path} on {host} for good, with its issues, pull requests and wiki",
}


def check_path(path: str, kind: str) -> str:
    path = path.strip().strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not PATH_RE.fullmatch(path) or ".." in path:
        raise GraphError(f"give the repository as owner/name, not {path!r}")
    if kind == "github" and path.count("/") != 1:
        raise GraphError(f"a GitHub repository is owner/name, not {path!r}")
    return path


class ForgeRepos:
    def __init__(self, repos: Any) -> None:
        self.repos = repos
        self.store = repos.store

    # ------------------------------------------------------------------ storage

    def get(self, request_id: str) -> ForgeRepoRequest:
        row = self.store.query_one("SELECT data FROM forge_repo_requests WHERE id=?", [request_id])
        if row is None:
            raise NotFound(f"unknown forge request {request_id}")
        return ForgeRepoRequest.model_validate_json(row["data"])

    def list(self, project_id: str, limit: int = 200) -> list[ForgeRepoRequest]:
        rows = self.store.query(
            "SELECT data FROM forge_repo_requests WHERE project=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            [project_id, limit],
        )
        return [ForgeRepoRequest.model_validate_json(r["data"]) for r in rows]

    def _save(self, req: ForgeRepoRequest, insert: bool = False) -> ForgeRepoRequest:
        if insert:
            self.store.execute(
                "INSERT INTO forge_repo_requests(id, project, created_at, data) VALUES(?,?,?,?)",
                [req.id, req.project_id, req.created_at, req.model_dump_json()],
            )
        else:
            self.store.execute(
                "UPDATE forge_repo_requests SET data=? WHERE id=?", [req.model_dump_json(), req.id]
            )
        self.repos.changed(req.project_id)
        return req

    def drop_project(self, project_id: str) -> None:
        for req in self.list(project_id, limit=100000):
            if req.status == "pending":
                self.repos._resolve_attention(req)
        self.store.execute("DELETE FROM forge_repo_requests WHERE project=?", [project_id])

    def resume(self) -> None:
        """A request that was being sent when the dashboard stopped is never sent again."""
        for row in self.store.query("SELECT data FROM forge_repo_requests"):
            req = ForgeRepoRequest.model_validate_json(row["data"])
            if req.status == "running":
                req.status = "failed"
                req.error = "the dashboard stopped while sending this; look at the forge first"
                self._save(req)

    @staticmethod
    def what(req: ForgeRepoRequest) -> str:
        visibility = "private" if req.private else "public"
        return WHAT[req.action].format(path=req.path, host=req.host, visibility=visibility)

    # ------------------------------------------------------------------ asking

    async def ask(
        self,
        agent: AgentNode,
        action: str,
        host: str,
        path: str,
        *,
        private: bool = True,
        description: str = "",
        reason: str = "",
        account: str | None = None,
    ) -> ForgeRepoRequest:
        try:
            host = check_host(host)
            wanted = check_account(account)
        except ValueError as exc:
            raise GraphError(str(exc)) from None

        def read() -> ForgeRepoRequest:
            clean = check_path(path, kind_of(host))
            owner = clean.split("/", 1)[0]
            if wanted is None and forge_for(host, owner).account_token() is not None:
                forge = forge_for(host, owner)
            else:
                forge = forge_for(host, wanted)
            req = ForgeRepoRequest(
                id=new_id(),
                project_id=agent.project,
                requested_by=agent.id,
                action=action,
                host=host,
                forge=forge.kind,
                account=forge.account_in_use(clean),
                path=clean,
                private=private,
                description=description,
                reason=reason,
                created_at=now_iso(),
            )
            req.before = forge.read_repo(clean)
            self._check(req, req.before)
            if req.before:
                req.private = req.before["private"]
            return req

        req = await asyncio.to_thread(read)
        req.attention = self._raise_item(agent, req)
        return self._save(req, insert=True)

    @staticmethod
    def _check(req: ForgeRepoRequest, now: dict | None) -> None:
        if req.action == "create":
            if now is not None:
                raise CiError(f"{req.path} already exists on {req.host}")
            return
        if now is None:
            raise CiError(f"no repository {req.path} on {req.host} that this token can see")
        if req.action == "archive" and now["archived"]:
            raise CiError(f"{req.path} is already archived")
        if req.action == "unarchive" and not now["archived"]:
            raise CiError(f"{req.path} is not archived")

    def _raise_item(self, agent: AgentNode, req: ForgeRepoRequest) -> str | None:
        attention = self.repos._attention()
        if attention is None:
            return None
        summary = (
            f"{agent.name} asks to {self.what(req)}, as {req.account}"
            + (f": {req.description[:200]}" if req.action == "create" and req.description else "")
            + (f". Reason: {req.reason}" if req.reason else "")
            + f" [request {req.id}]"
        )
        return attention.raise_item(agent.id, "forge", summary).id

    # ------------------------------------------------------------------ deciding

    def _claim(self, request_id: str, status: str) -> ForgeRepoRequest:
        from agent_dashboard.repos.service import RepoConflict  # noqa: PLC0415

        req = self.get(request_id)
        if req.status != "pending":
            raise RepoConflict(f"the request is already {req.status}")
        req.status = status  # type: ignore[assignment]
        req.decided_at = now_iso()
        self._save(req)
        self.repos._resolve_attention(req)
        return req

    def _tell(self, req: ForgeRepoRequest, text: str) -> None:
        if req.requested_by:
            self.repos.tell(req.requested_by, req.project_id, text)

    async def approve(self, request_id: str) -> ForgeRepoRequest:
        req = self._claim(request_id, "running")
        try:
            req.url = await asyncio.to_thread(self._send, req)
            req.status = "done"
        except CiError as exc:
            req.status, req.error = "failed", str(exc)
        except Exception as exc:  # an answer of the forge this code does not expect
            log.exception("forge request %s failed", req.id)
            req.status = "failed"
            req.error = f"unexpected answer of the forge ({type(exc).__name__}); look there first"
        self._save(req)
        note = f"request to {self.what(req)} (approved by the user): {req.status}"
        note += f"\n{req.url}" if req.url else ""
        if req.action == "create" and req.status == "done":
            note += f"\nto work with it: anet repo add {req.url}.git --account {req.account}"
        note += f"\n{req.error}" if req.error else ""
        self._tell(req, note)
        if req.status == "failed":
            what = f"The request to {self.what(req)}"
            self.repos.show_failure(req.requested_by, what, req.error)
        return req

    async def reject(self, request_id: str) -> ForgeRepoRequest:
        req = self._claim(request_id, "rejected")
        self._tell(req, f"the user rejected your request to {self.what(req)}")
        return req

    def _send(self, req: ForgeRepoRequest) -> str:
        forge: Forge = forge_for(req.host, req.account)
        login = forge.account_in_use(req.path)
        now = forge.read_repo(req.path)
        self._check(req, now)
        if req.action == "create":
            return forge.create_repo(req.path, req.private, req.description, login)
        if req.action == "delete":
            forge.delete_repo(req.path)
            return ""
        return forge.archive_repo(req.path, req.action == "archive") or (now or {}).get("url", "")
