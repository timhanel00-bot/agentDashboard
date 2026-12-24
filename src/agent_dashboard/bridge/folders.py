"""Folders of Slurm clusters for agents (capabilities ``folders.request``, ``folders.approve``).

A job sees its own home folder and nothing else of the cluster. An agent asks for another folder
with the tool ``computeMCP_data_request`` of its compute server. The gateway keeps the request
and, once approved, what was granted; it checks the folder and mounts it. Who may ask and who
decides is the dashboard's part, and it is decided here:

* A request of an agent without ``folders.request`` is denied at once.
* Any other becomes an attention item of kind ``folder`` for the user. The nearest agent above
  the asking one that holds ``folders.approve`` gets a message as well. The first decision counts
  and takes the item away, whoever made it.
* An agent with ``folders.approve`` decides for the other agents in its scope. Its own requests go
  to the user or to another such agent, like everyone's.
* Nobody gives more than was asked for: writing that was asked for may become reading only.

The gateway approves only while the machine's login is open, because it looks at the folder
first. When that fails, the request goes on waiting.

What was granted belongs to the agent's client at the gateway, so it ends when the bridge closes.
The dashboard reads the waiting requests at every poll, and at once when it sees an agent call the
tool (``on_event``).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from agent_dashboard.bridge.clients import ClientRecord
from agent_dashboard.bridge.gateway import GatewayError
from agent_dashboard.bridge.models import (
    Folder,
    FolderAccess,
    FolderRequest,
    FolderRevoked,
    NewFolder,
)
from agent_dashboard.bridge.requests import Refused, RequestConflict, clean_reason
from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import Event, now_iso
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.messaging.models import Refused as NotSent

if TYPE_CHECKING:
    from agent_dashboard.bridge.service import BridgeService
    from agent_dashboard.services import Services

log = logging.getLogger(__name__)

REQUEST = "folders.request"
APPROVE = "folders.approve"
KIND = "folder"
USER = "user"
WORDS = {"ro": "read", "rw": "read and write"}
# The end of the title of a tool call that makes or cancels a request, as the runtimes write it.
_CALL = re.compile(r"computeMCP_data_request(_cancel)?$")
NO_CAPABILITY = (
    f"the agent does not hold {REQUEST}. Only then may it ask for folders; the user gives it in "
    "the agent's settings"
)
LOGIN = (
    "The gateway looks at the folder on the cluster first, and the login to {machine} is not "
    "open. Open it (Compute view, or the agent's Bridge menu) and approve again; the request "
    "goes on waiting."
)


def _iso(value: Any) -> str | None:
    if not isinstance(value, int | float):
        return None
    return datetime.fromtimestamp(value, UTC).isoformat()


def _access(value: Any) -> FolderAccess:
    return "rw" if value == "rw" else "ro"


class Folders:
    def __init__(self, services: Services, bridge: BridgeService) -> None:
        self.services = services
        self.bridge = bridge
        self.store = services.store
        # One reading or decision at a time: two decisions cannot both count.
        self._lock = asyncio.Lock()
        # Tool calls that ask for a folder and have not ended: (transcript, call id).
        self._calls: set[tuple[str, str]] = set()
        # Runs work in the background (set by the feature).
        self.soon: Callable[[Callable[[], Any]], None] = lambda work: None

    # ------------------------------------------------------------------ storage

    def _rows(self, where: str = "", params: tuple = ()) -> list[FolderRequest]:
        rows = self.store.query(
            f"SELECT data FROM folder_requests {where} ORDER BY created_at DESC, rowid DESC",
            list(params),
        )
        return [FolderRequest.model_validate_json(r["data"]) for r in rows]

    def get(self, request_id: str) -> FolderRequest:
        found = self._rows("WHERE id=?", (request_id,))
        if not found:
            raise NotFound(f"unknown folder request {request_id}")
        return found[0]

    def pending(self, project: str | None = None) -> list[FolderRequest]:
        """The requests that wait, newest first."""
        found = self._rows("WHERE state='pending'")
        return [r for r in found if project in (None, r.project)]

    def _save(self, req: FolderRequest) -> None:
        self.store.execute(
            "INSERT INTO folder_requests(id, project, client, state, created_at, data) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, "
            "data=excluded.data",
            [
                req.id,
                req.project,
                req.client,
                req.state,
                req.created_at,
                req.model_dump_json(),
            ],
        )
        self.services.bus.publish("folders.requests", {"project": req.project, "id": req.id})
        self.bridge._changed()

    # ------------------------------------------------------------------ reading the gateway

    def on_event(self, event: Event) -> None:
        """``session.event``: an agent called the tool, so its request is shown at once."""
        data = event.data if isinstance(event.data, dict) else {}
        kind, source = data.get("kind"), str(data.get("agent") or "")
        if kind not in ("tool_call", "tool_update"):
            return
        body = data.get("data") or {}
        key = (source, str(body.get("id") or ""))
        if kind == "tool_call" and _CALL.search(str(body.get("title") or "").strip()):
            self._calls.add(key)
        if key in self._calls and body.get("status") in ("completed", "failed"):
            self._calls.discard(key)
            self.soon(self.sync)

    async def sync(self) -> None:
        """Take over what changed at the gateway: new requests, and those that agents cancelled
        or that were decided somewhere else. Quiet while the gateway does not answer."""
        async with self._lock:
            await self._sync()

    async def _sync(self) -> None:
        clients = {r.client_id: r for r in self.bridge.store.all()}
        known = {r.id: r for r in self.pending()}
        configs = self.bridge._configs()
        asking = any(
            r.active and r.target in configs and configs[r.target].multijob
            for r in clients.values()
        )
        if not known and not asking:
            return
        try:
            waiting = {
                str(r.get("request_id")): r for r in await self.bridge.gateway.folder_requests()
            }
        except GatewayError as exc:  # down, or a computeMCP without folders
            log.debug("folder requests: %s", exc)
            return
        for request_id, raw in waiting.items():
            record = clients.get(str(raw.get("client") or ""))
            if request_id in known or record is None:
                continue  # clients of others are the business of whoever made them
            try:
                await self._take(request_id, raw, record)
            except GatewayError as exc:
                log.warning("folder request %s: %s", request_id, exc)
        for request_id, req in known.items():
            record = clients.get(req.client)
            if record is not None and record.active and request_id in waiting:
                continue
            try:
                if request_id in waiting:
                    await self.bridge.gateway.cancel_folder(request_id, "the bridge was closed")
                await self._settle(req)
            except GatewayError as exc:
                log.warning("folder request %s: %s", request_id, exc)

    async def _take(
        self,
        request_id: str,
        raw: dict[str, Any],
        record: ClientRecord,
    ) -> None:
        """A request the dashboard has not seen: refused here, or shown to who decides."""
        gateway = self.bridge.gateway
        try:
            agent = self.services.graph.get_agent(record.agent)
        except (NotFound, GraphError):
            await gateway.cancel_folder(request_id, "the agent is gone")
            return
        if not record.active:
            await gateway.cancel_folder(request_id, "the bridge was closed")
            return
        names = self.bridge.registry.names()
        req = FolderRequest(
            id=request_id,
            project=agent.project,
            agent=agent.id,
            agent_name=agent.name,
            unit=record.target,
            unit_name=names.get(record.target, record.target),
            machine=self.bridge.machine_of_unit(record.target),
            client=record.client_id,
            path=str(raw.get("requested_path") or ""),
            access=_access(raw.get("requested_access")),
            reason=clean_reason(str(raw.get("reason") or "")),
            created_at=_iso(raw.get("created_at")) or now_iso(),
        )
        if REQUEST not in effective_capabilities(agent):
            await gateway.deny_folder(request_id, NO_CAPABILITY)
            req.state, req.note, req.decided_at = "denied", NO_CAPABILITY, now_iso()
            self._save(req)
            self._tell(req, f"your request for {req.path} was refused: {NO_CAPABILITY}.")
            return
        req.attention = self._raise_item(req)
        self._save(req)
        self._ask_approver(req, agent)

    async def _settle(self, req: FolderRequest) -> None:
        """A request that no longer waits, without a decision made here."""
        try:
            raw = await self.bridge.gateway.folder_request(req.id)
        except GatewayError as exc:
            if exc.status != 404:
                raise
            raw = {}
        state = raw.get("state")
        if state == "approved":
            self._approved(req, raw, USER, "the user")
        elif state == "denied":
            self._finish(req, "denied", USER, "the user", str(raw.get("decision_reason") or ""))
            self._tell_denied(req)
        elif state == "cancelled" and raw.get("decision_actor") == req.client:
            self._finish(req, "cancelled", req.agent, req.agent_name)
        else:
            self._finish(req, "ended", note=str(raw.get("decision_reason") or "it is gone"))

    async def closed(self, client_id: str) -> None:
        """The client was taken out of the gateway: nobody can decide on its requests now."""
        if any(r.client == client_id for r in self.pending()):
            await self.sync()

    # ------------------------------------------------------------------ who decides

    def approver_of(self, agent: AgentNode) -> AgentNode | None:
        """The nearest other agent that may decide for ``agent``."""
        state = self.services.graph.load()
        found = [
            (-state.level(a.id), a.name, a)
            for a in state.nodes.values()
            if isinstance(a, AgentNode)
            and a.id != agent.id
            and APPROVE in effective_capabilities(a)
            and any(s.id == agent.id for s in self.bridge.mandates.serves(a, state))
        ]
        return min(found, key=lambda f: f[:2])[2] if found else None

    def _may_decide(self, by: AgentNode, agent_id: str, what: str) -> None:
        """Raises ``Refused`` unless the agent ``by`` decides about folders of the other."""
        if APPROVE not in effective_capabilities(by):
            raise Refused(f"{by.name} does not hold {APPROVE} (any more)")
        if by.id == agent_id:
            raise Refused(
                f"it is your own request, and you never {what} those. The user or another agent "
                f"holding {APPROVE} decides"
            )
        try:
            agent = self.services.graph.get_agent(agent_id)
        except (NotFound, GraphError):
            raise Refused("the agent does not exist any more") from None
        self.bridge.mandates.in_scope(by, agent)

    def _claimed(self, request_id: str, by: AgentNode | None, what: str) -> FolderRequest:
        req = self.get(request_id)
        if by is not None:
            self._may_decide(by, req.agent, what)
        if req.state != "pending":
            who = f" by {req.decided_by_name}" if req.decided_by_name else ""
            raise RequestConflict(f"the request is already {req.state}{who}")
        return req

    async def approve(
        self, request_id: str, access: FolderAccess | None = None, by: AgentNode | None = None
    ) -> FolderRequest:
        """Give the folder. ``by``: the agent that decides; None: the user. Raises ``Refused``,
        ``RequestConflict`` or ``HTTPException`` (the gateway did not take it; the request goes
        on waiting)."""
        async with self._lock:
            await self._sync()  # cancelled, or decided somewhere else, a moment ago
            req = self._claimed(request_id, by, "approve")
            wanted = access or req.access
            if wanted == "rw" and req.access == "ro":
                raise Refused("it asked for reading only, and nobody gives more than that")
            decider, name = (by.id, by.name) if by else (USER, "the user")
            try:
                raw = await self.bridge.gateway.approve_folder(
                    req.id, wanted, f"approved by {f'the agent {name}' if by else name}"
                )
            except GatewayError as exc:
                raise HTTPException(409, self._problem(exc, req.machine)) from exc
            self._approved(req, raw, decider, name)
            return req

    async def deny(
        self, request_id: str, reason: str = "", by: AgentNode | None = None
    ) -> FolderRequest:
        async with self._lock:
            await self._sync()
            req = self._claimed(request_id, by, "deny")
            decider, name = (by.id, by.name) if by else (USER, "the user")
            note = clean_reason(reason)
            try:
                await self.bridge.gateway.deny_folder(req.id, note or f"denied by {name}")
            except GatewayError as exc:
                raise HTTPException(409, f"Could not deny it: {exc.message}") from exc
            self._finish(req, "denied", decider, name, note)
            self._tell_denied(req)
            return req

    def _problem(self, exc: GatewayError, machine: str) -> str:
        if exc.code == "route_required":
            names = self.bridge.registry.names()
            return LOGIN.format(machine=names.get(machine, machine))
        return f"The gateway did not give the folder: {exc.message}"

    def _approved(self, req: FolderRequest, raw: dict[str, Any], by: str, name: str) -> None:
        req.approved_path = str(raw.get("approved_path") or req.path)
        req.approved_access = _access(raw.get("approved_access") or req.access)
        req.handle = str(raw.get("handle") or "")
        req.grant = str(raw.get("grant_id") or "")
        self._finish(req, "approved", by, name)
        less = " (not to write)" if req.approved_access != req.access else ""
        self._tell(
            req,
            f"{name} approved {req.path} on {req.unit} to {WORDS[req.approved_access]}{less}. "
            + self._how_to_use(req.handle, str(raw.get("approved_mount_path") or "")),
        )

    @staticmethod
    def _how_to_use(handle: str, mount: str) -> str:
        at = f" It is at {mount} in the job." if mount else ""
        return (
            f'Start a job with `data_handles: ["{handle}"]` to have it there; a job that runs '
            f"already does not get it.{at}"
        )

    def _finish(
        self, req: FolderRequest, state: str, by: str = "", name: str = "", note: str = ""
    ) -> None:
        req.state = state  # type: ignore[assignment]
        req.decided_at, req.decided_by, req.decided_by_name = now_iso(), by, name
        req.note = clean_reason(note)
        self._save(req)
        if req.attention:
            try:
                self.services.get("attention").resolve(req.attention)
            except (LookupError, NotFound):
                pass

    # ------------------------------------------------------------------ folders agents have

    async def shared(self) -> list[Folder]:
        """The folders the dashboard's agents have now. Raises ``GatewayError``."""
        clients = {r.client_id: r for r in self.bridge.store.all()}
        agents = {a.id: a for a in self.services.graph.agents()}
        configs = self.bridge._configs()
        if not any(c.multijob for c in configs.values()):
            return []
        decided = {r.grant: r for r in self._rows("WHERE state='approved'")}
        found = []
        for raw in await self.bridge.gateway.folder_grants():
            record = clients.get(str(raw.get("client") or ""))
            if record is None or record.agent not in agents:
                continue
            req = decided.get(str(raw.get("grant_id") or ""))
            found.append(self._folder(raw, record, agents[record.agent], req))
        return sorted(found, key=lambda f: (f.path, f.agent_name, f.unit))

    def _folder(
        self,
        raw: dict[str, Any],
        record: ClientRecord,
        agent: AgentNode,
        req: FolderRequest | None = None,
    ) -> Folder:
        """A grant of the gateway; ``req``: the request it came from, None when the user gave it."""
        return Folder(
            id=str(raw.get("grant_id") or ""),
            handle=str(raw.get("handle") or ""),
            agent=agent.id,
            agent_name=agent.name,
            unit=record.target,
            unit_name=self.bridge.registry.names().get(record.target, record.target),
            machine=self.bridge.machine_of_unit(record.target),
            path=str(raw.get("native_path") or ""),
            mount_path=str(raw.get("mount_path") or ""),
            access=_access(raw.get("access")),
            approved_at=_iso(raw.get("approved_at")),
            approved_by=req.decided_by if req else USER,
            approved_by_name=req.decided_by_name if req else "the user",
        )

    async def share(self, body: NewFolder) -> Folder:
        """The user gives an agent a folder it did not ask for."""
        try:
            agent = self.services.graph.get_agent(body.agent)
        except (NotFound, GraphError):
            raise HTTPException(404, f"there is no agent {body.agent}") from None
        cfg = self.bridge._configs().get(body.unit)
        if cfg is None or not cfg.multijob:
            raise HTTPException(
                409, f"{body.unit} does not run Slurm jobs; only those take folders"
            )
        record = self.bridge.store.get(agent.id, body.unit)
        if record is None or not record.active or body.unit not in agent.bridge_targets:
            raise HTTPException(
                409, f"{agent.name} does not have {body.unit} open. Open the bridge for it first"
            )
        try:
            raw = await self.bridge.gateway.share_folder(
                body.unit, record.client_id, body.path, body.access, "given by the user"
            )
        except GatewayError as exc:
            machine = cfg.environment_of or body.unit
            raise HTTPException(409, self._problem(exc, machine)) from exc
        folder = self._folder(raw, record, agent)
        self._note(
            agent.id,
            agent.project,
            f"the user gave you {folder.path} on {body.unit} to {WORDS[folder.access]}. "
            + self._how_to_use(folder.handle, folder.mount_path),
        )
        self.bridge._changed()
        return folder

    async def revoke(
        self, grant_id: str, reason: str = "", by: AgentNode | None = None
    ) -> FolderRevoked:
        """Take a folder back. Jobs that run with it keep it until they end; the answer says how
        many."""
        try:
            found = next((f for f in await self.shared() if f.id == grant_id), None)
        except GatewayError as exc:
            raise HTTPException(409, exc.message) from exc
        if found is None:
            raise NotFound(f"no agent has the folder {grant_id} (any more)")
        if by is not None and by.id != found.agent:
            self._may_decide(by, found.agent, "revoke")
        name, note = by.name if by else "the user", clean_reason(reason)
        try:
            raw = await self.bridge.gateway.revoke_folder(grant_id, note or f"revoked by {name}")
        except GatewayError as exc:
            raise HTTPException(409, f"Could not revoke it: {exc.message}") from exc
        affected = raw.get("affected") or {}
        running = len(affected.get("running") or []) + len(affected.get("in_flight") or [])
        if by is None or by.id != found.agent:
            why = f" “{note}”" if note else ""
            agent = self.services.graph.get_agent(found.agent)
            self._note(
                agent.id,
                agent.project,
                f"{name} took {found.path} on {found.unit} away from you.{why}",
            )
        self.bridge._changed()
        return FolderRevoked(running=running)

    # ------------------------------------------------------------------ messages

    def _raise_item(self, req: FolderRequest) -> str | None:
        try:
            attention = self.services.get("attention")
        except LookupError:
            return None
        summary = (
            f"{req.agent_name} asks to {WORDS[req.access]} the folder {req.path} on "
            f"{req.unit_name}, in its Slurm jobs there. Reason, in the agent's words: "
            f"“{req.reason}” [folder request {req.id}]"
        )
        return attention.raise_item(req.agent, KIND, summary).id

    def _ask_approver(self, req: FolderRequest, agent: AgentNode) -> None:
        """Tell the nearest agent that may decide. The user has the item in any case."""
        approver = self.approver_of(agent)
        if approver is None:
            return
        try:
            self.services.get("messaging").carry(
                agent.id,
                approver.id,
                f"[folders] {agent.name} asks to {WORDS[req.access]} {req.path} on {req.unit}. "
                f"Why: “{req.reason}” Decide with `folders.approve` or `folders.deny`, request "
                f"{req.id}. The user was asked as well; the first answer counts.",
            )
        except (NotSent, LookupError) as exc:
            log.info("folder request %s not sent to %s: %s", req.id, approver.id, exc)

    def _tell_denied(self, req: FolderRequest) -> None:
        why = f": “{req.note}”" if req.note else "."
        self._tell(
            req,
            f"{req.decided_by_name} denied your request for {req.path} on {req.unit}{why} Do not "
            "ask again without new facts.",
        )

    def _tell(self, req: FolderRequest, text: str) -> None:
        self._note(req.agent, req.project, text)

    def _note(self, agent_id: str, project: str, text: str) -> None:
        """One message from the host to an agent."""
        try:
            self.services.get("messaging").send(
                USER, agent_id, f"[folders] {text}", project=project
            )
        except Exception as exc:  # noqa: BLE001 - a note must never fail the decision
            log.info("folder note to %s not delivered: %s", agent_id, exc)
