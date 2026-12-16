"""Requests of agents to open, create and delete bridges (PLAN.md 7.2, capability
``bridges.spawn``).

The capability is the first factor, the user's approval the second. An agent holding
``bridges.spawn`` asks; the request becomes an attention item of kind ``bridge`` that shows
exactly what would happen, and nothing happens before the user approves it. Then exactly that is
done, after the host checked again that the world is still the one the user saw: the requester
still holds the capability and reaches the agent, the agent and the bridge still exist, the
bridge is still offered to it, the machine is still known. Otherwise the request turns ``stale``
with the reason and nothing is done.

* ``open``: a bridge the user offered to the agent. An agent never changes offers.
* ``create``: a new environment on a machine the gateway knows and on which a bridge is already
  offered to the agent (so it stays inside the bridge scope). On approval the host adds it,
  offers it at ``node:<agent>`` only and opens it for that agent. Not on a machine that runs its
  containers in Slurm jobs: there a unit is another shared job on the cluster, the user's to set
  up.
* ``manage`` (needs the option ``bridges.manage``): one approval for all offered bridges of a
  machine. On approval the host keeps it as a mandate (``mandates.py``); from then on the agent
  opens and closes them without a request. Another scope, machine or job limit than the user saw
  makes it stale.
* ``delete``: only an environment that an approved request made, for an agent the requester
  reaches. Bridges the user made are never removed by agents.

On a Slurm machine an open unit lets the task use the unit's shared job and submit private jobs up
to the machine's limit; the request shows that number, and a changed limit makes it stale.

A request is taken (``approved``) before it is carried out, so two clicks act once; one that was
being carried out when the dashboard stopped is marked failed at the next start, never repeated.
The requester gets one message with the outcome. A gateway failure is reported, not retried.

Budget: ``MAX_PENDING`` pending requests per requester. The same request is returned while it
is pending. After a rejection the same request (action, unit, agent, environment) is refused for
``REJECTED_HOLD_S`` unless its reason is a different one: new facts are a new reason.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from agent_dashboard.bridge.gateway import TargetConfig
from agent_dashboard.bridge.models import (
    AgentBridge,
    BridgeRequest,
    EnvironmentSpec,
    NewEnvironment,
)
from agent_dashboard.bridge.registry import node_scope
from agent_dashboard.bridge.service import SPAWN_CAPABILITY, TARGET_NAME, env_slug, server_name
from agent_dashboard.capabilities.operations import Call, check_target
from agent_dashboard.capabilities.registry import ControlDenied, effective_capabilities
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.store import new_id

if TYPE_CHECKING:
    from agent_dashboard.bridge.service import BridgeService
    from agent_dashboard.services import Services

log = logging.getLogger(__name__)

CAPABILITY = SPAWN_CAPABILITY
KIND = "bridge"
MAX_PENDING = 3
REJECTED_HOLD_S = 3600
REASON_LIMIT = 600


class Refused(Exception):  # noqa: N818 - a reason, not a failure
    """The request cannot be made (asking) or carried out (approving): the message says why."""


class RequestConflict(Exception):
    """The request is no longer pending (HTTP 409)."""


def clean_reason(text: str) -> str:
    reason = " ".join(text.split())
    return reason if len(reason) <= REASON_LIMIT else reason[: REASON_LIMIT - 1] + "…"


def _key(req: BridgeRequest) -> tuple:
    env = req.environment.model_dump_json() if req.environment else ""
    return (req.action, req.target, req.for_agent, env)


def age_s(iso: str | None) -> float:
    if not iso:
        return float("inf")
    try:
        return time.time() - datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return float("inf")


def idle_text(seconds: int) -> str:
    if not seconds:
        return "never"
    if seconds % 86400 == 0:
        return f"{seconds // 86400} d"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} h"
    return f"{seconds} s"


class BridgeRequests:
    def __init__(self, services: Services, bridge: BridgeService) -> None:
        self.services = services
        self.bridge = bridge
        self.store = services.store

    # ------------------------------------------------------------------ storage

    def get(self, request_id: str) -> BridgeRequest:
        row = self.store.query_one("SELECT data FROM bridge_requests WHERE id=?", [request_id])
        if row is None:
            raise NotFound(f"unknown bridge request {request_id}")
        return BridgeRequest.model_validate_json(row["data"])

    def _rows(self, sql: str, params: list[Any]) -> list[BridgeRequest]:
        return [BridgeRequest.model_validate_json(r["data"]) for r in self.store.query(sql, params)]

    async def list(self, project: str | None = None, limit: int = 200) -> list[BridgeRequest]:
        """Newest first; pending ones say whether connecting needs the second factor now."""
        where, params = ("WHERE project=?", [project]) if project else ("", [])
        found = self._rows(
            f"SELECT data FROM bridge_requests {where} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            [*params, max(1, min(limit, 1000))],
        )
        if any(r.state == "pending" and r.action != "delete" for r in found):
            try:
                _, configs = await self.bridge._target_info()
            except Exception:  # noqa: BLE001 - the list must load without a gateway
                configs = {}
            for req in found:
                if req.state == "pending" and req.action != "delete":
                    unit = req.target if req.action == "open" else req.machine
                    req.needs_factor = unit in configs and self.bridge._needs_factor(unit, configs)
        return found

    def pending_of(self, requester: str) -> list[BridgeRequest]:
        return self._rows(
            "SELECT data FROM bridge_requests WHERE requested_by=? AND state='pending' "
            "ORDER BY created_at",
            [requester],
        )

    def _save(self, req: BridgeRequest, insert: bool = False) -> BridgeRequest:
        req.needs_factor = False  # read live, never kept
        if insert:
            self.store.execute(
                "INSERT INTO bridge_requests(id, project, requested_by, state, created_at, data) "
                "VALUES(?,?,?,?,?,?)",
                [
                    req.id,
                    req.project,
                    req.requested_by,
                    req.state,
                    req.created_at,
                    req.model_dump_json(),
                ],
            )
        else:
            self.store.execute(
                "UPDATE bridge_requests SET state=?, data=? WHERE id=?",
                [req.state, req.model_dump_json(), req.id],
            )
        self.services.bus.publish("bridges.requests", {"project": req.project, "id": req.id})
        return req

    def resume(self) -> None:
        """At startup: a request that was being carried out when the dashboard stopped has an
        unknown outcome. It is never carried out again by itself."""
        for req in self._rows("SELECT data FROM bridge_requests WHERE state='approved'", []):
            if req.action == "manage" and self.bridge.mandates.of_request(req.id):
                req.state = "done"  # the mandate is kept first; the rest follows from it
                self._save(req)
                self._tell(req, f"the user approved that you {self.what(req)}")
                continue
            req.state = "failed"
            req.error = (
                "The dashboard stopped while doing this; look at the Compute view first. "
                "Nothing is repeated."
            )
            self._save(req)
            self._tell(req, f"{self.what(req)}: {req.error}")

    # ------------------------------------------------------------------ the checks

    def _agent(self, agent_id: str) -> AgentNode:
        try:
            return self.services.graph.get_agent(agent_id)
        except (NotFound, GraphError):
            raise Refused(f"the agent {agent_id} does not exist any more") from None

    def _reach(self, requester: AgentNode, agent: AgentNode) -> None:
        """``agent`` is the requester itself or one it may act for (``check_target``)."""
        if CAPABILITY not in effective_capabilities(requester):
            raise Refused(f"{requester.name} does not hold {CAPABILITY} (any more)")
        if agent.id == requester.id:
            return
        state = self.services.graph.load().view(requester.project)
        if agent.id not in state.nodes:
            raise Refused(f"{agent.name} is in another project")
        try:
            check_target(Call(self.services, requester), state, agent, "ask for bridges of")
        except ControlDenied as exc:
            raise Refused(str(exc)) from None

    @staticmethod
    def _terok(agent: AgentNode) -> None:
        if agent.runtime != "terok":
            raise Refused(f"{agent.name} does not run on terok; bridges work only for terok tasks")

    async def _configs(self, refresh: bool) -> dict[str, TargetConfig]:
        info, configs = await self.bridge._target_info(refresh=refresh)
        if not info.available:
            raise Refused(f"the compute gateway does not work: {info.detail}")
        return configs

    def _offered(self, unit: str, agent: AgentNode) -> bool:
        """Offered by the user: what a mandate adds for the agent itself does not count."""
        return self.bridge.offers().by_entries(unit, node_scope(agent.id))

    def _check_open(
        self,
        agent: AgentNode,
        target: str,
        configs: dict[str, TargetConfig],
        entries_only: bool = True,
    ) -> None:
        self._terok(agent)
        if target not in configs:
            raise Refused(f"there is no bridge {target!r}; `anet ctl bridges.list` shows yours")
        if not self._offered(target, agent) and (
            entries_only or not self.bridge.offers().by_mandate(target, agent.id)
        ):
            raise Refused(
                f"{target} is not offered to {agent.name}. Only the user offers bridges (the "
                "Compute view); you can ask only for bridges offered to the agent. If the work "
                "needs it, tell the user why (anet blocker)."
            )

    def _check_machine(
        self, agent: AgentNode, machine: str, configs: dict[str, TargetConfig]
    ) -> TargetConfig:
        cfg = configs.get(machine)
        if cfg is None:
            raise Refused(f"the gateway knows no machine {machine!r}")
        if cfg.environment_of:
            raise Refused(f"{machine} is an environment of {cfg.environment_of}, not a machine")
        if cfg.multijob:
            raise Refused(
                f"{machine} runs its containers in Slurm jobs: a new environment there is another "
                "shared job on the cluster, which only the user sets up (Compute view). Ask to "
                "open one of its offered units instead"
            )
        if not cfg.can_have_environments or not self.bridge._own_file(machine):
            raise Refused(f"{machine} cannot get environments from the dashboard")
        if not any(
            (c.environment_of or n) == machine and self._offered(n, agent)
            for n, c in configs.items()
        ):
            raise Refused(
                f"no bridge of {machine} is offered to {agent.name}. Only the user offers "
                "bridges (the Compute view); a new environment is asked for only on a machine "
                "whose bridges the agent is offered."
            )
        return cfg

    def _check_new_unit(self, unit: str, configs: dict[str, TargetConfig]) -> None:
        if unit in configs:
            raise Refused(f"there is already an environment {unit}; ask to open it instead")
        taken = {server_name(n): n for n in configs}
        if server_name(unit) in taken:
            raise Refused(
                f"{unit} would get the same server name as {taken[server_name(unit)]}; choose "
                "another name"
            )
        if not TARGET_NAME.fullmatch(unit):
            raise Refused(f"{unit} is too long for a computeMCP target name; choose a shorter one")

    def _slurm_jobs(self, unit: str, configs: dict[str, TargetConfig]) -> int | None:
        cfg = configs.get(unit)
        return self.bridge._job_limit(cfg) if cfg is not None and cfg.multijob else None

    def _check_slurm(self, req: BridgeRequest, configs: dict[str, TargetConfig]) -> None:
        now = self._slurm_jobs(req.target, configs)
        if now != req.slurm_jobs:
            was = (
                "on the login host" if req.slurm_jobs is None else f"{req.slurm_jobs} private jobs"
            )
            is_ = "on the login host" if now is None else f"{now} private jobs"
            raise Refused(
                f"the Slurm settings of {req.machine_name or req.machine} changed since the "
                f"request ({was}, now {is_})"
            )

    def _open_for(self, unit: str) -> list[str]:
        return sorted(a.id for a in self.services.graph.agents() if unit in a.bridge_targets)

    async def _check(self, req: BridgeRequest, refresh: bool) -> None:
        """Everything that must hold for ``req``; raises ``Refused``."""
        requester = self._agent(req.requested_by)
        agent = self._agent(req.for_agent)
        self._reach(requester, agent)
        configs = await self._configs(refresh)
        if req.action == "open":
            self._check_open(agent, req.target, configs)
            if req.target in agent.bridge_targets:
                raise Refused(f"{req.target} is already open for {agent.name}")
            self._check_slurm(req, configs)
        elif req.action == "manage":
            self._check_manage(req, requester, configs)
            self._check_slurm(req, configs)
        elif req.action == "create":
            self._terok(agent)
            info = await self.bridge.targets()
            if not info.environments:
                raise Refused("the gateway does not know environments yet (computeMCP update)")
            self._check_machine(agent, req.machine, configs)
            self._check_new_unit(req.target, configs)
        else:
            made = self.bridge.registry.made_for(req.target)
            if made is None or made != req.for_agent:
                raise Refused(f"{req.target} was not made by a request; only the user removes it")
            if req.target not in configs:
                raise Refused(f"{req.target} does not exist any more")
            more = sorted(set(self._open_for(req.target)) - set(req.closes))
            if more:
                names = ", ".join(self._agent(a).name for a in more)
                raise Refused(f"{req.target} is open for more tasks now ({names})")
            self._check_slurm(req, configs)

    def _check_manage(
        self, req: BridgeRequest, agent: AgentNode, configs: dict[str, TargetConfig]
    ) -> None:
        from agent_dashboard.bridge.mandates import MANAGE, has_use, place_of  # noqa: PLC0415

        mandates = self.bridge.mandates
        if not has_use(agent, MANAGE):
            raise Refused(f"{agent.name} does not hold {MANAGE} (any more)")
        cfg = configs.get(req.machine)
        if cfg is None:
            raise Refused(f"the gateway knows no machine {req.machine!r}")
        if cfg.environment_of:
            raise Refused(
                f"{req.machine} is an environment; name its machine, {cfg.environment_of}"
            )
        if mandates.held(agent.id, req.machine):
            raise Refused(f"you already manage the bridges of {req.machine}")
        if req.scope != place_of(agent):
            raise Refused(f"{agent.name} was moved since the request, so its scope is another one")
        if not mandates.covered(agent, req.machine, self.bridge.offers())[0]:
            raise Refused(
                f"no bridge of {req.machine} is offered to an agent in your scope, so there is "
                "nothing to manage. Only the user offers bridges"
            )

    # ------------------------------------------------------------------ asking

    def what(self, req: BridgeRequest) -> str:
        """``open hal for alice``, ... (the requester's view)."""
        try:
            name = self.services.graph.get_agent(req.for_agent).name
        except (NotFound, GraphError):
            name = req.for_agent
        target = req.target_name or req.target
        if req.action == "open":
            return f"open {target} for {name}"
        if req.action == "manage":
            return f"manage the bridges of {req.machine_name}"
        if req.action == "create":
            return f"create the environment {req.target} on {req.machine_name} for {name}"
        return f"remove the environment {target} on {req.machine_name}"

    async def ask(
        self,
        requester: AgentNode,
        action: str,
        for_agent: AgentNode,
        target: str,
        reason: str,
        environment: EnvironmentSpec | None = None,
    ) -> tuple[BridgeRequest, bool]:
        """Check, then make the request and its attention item. Returns the request and whether
        it was waiting already. Raises ``Refused``."""
        names = self.bridge.registry.names()
        configs = await self._configs(refresh=False)
        cfg = configs.get(target)
        machine = (cfg.environment_of or target) if cfg else target
        if action == "create":
            machine = target
            target = f"{machine}.{env_slug(environment.name if environment else '')}"
        req = BridgeRequest(
            id=new_id(),
            project=requester.project,
            requested_by=requester.id,
            for_agent=for_agent.id,
            action=action,  # type: ignore[arg-type]
            target=target,
            target_name=(environment.name if environment else names.get(target, target)),
            machine=machine,
            machine_name=names.get(machine, machine),
            environment=environment,
            reason=clean_reason(reason),
            created_at=now_iso(),
        )
        if action == "delete":
            req.closes = self._open_for(target)
        if action != "create":
            req.slurm_jobs = self._slurm_jobs(target, configs)
        if action == "manage":
            from agent_dashboard.bridge.mandates import place_of  # noqa: PLC0415

            req.scope = place_of(requester)
            req.scope_name = self.bridge.mandates.scope_text(req.scope)
            units, agents = self.bridge.mandates.covered(requester, machine, self.bridge.offers())
            req.units, req.covers = units, [a.id for a in agents]
        waiting = next(
            (
                r
                for r in self._rows(
                    "SELECT data FROM bridge_requests WHERE project=? AND state='pending'",
                    [req.project],
                )
                if _key(r) == _key(req)
            ),
            None,
        )
        if waiting is not None:
            return waiting, True
        await self._check(req, refresh=False)
        if len(self.pending_of(requester.id)) >= MAX_PENDING:
            raise Refused(
                f"{MAX_PENDING} of your requests already wait for the user; wait for their "
                "answers before asking for more"
            )
        for old in self._rows(
            "SELECT data FROM bridge_requests WHERE project=? AND state='rejected'", [req.project]
        ):
            if (
                _key(old) == _key(req)
                and old.reason.casefold() == req.reason.casefold()
                and age_s(old.decided_at) < REJECTED_HOLD_S
            ):
                raise Refused(
                    "the user rejected this very request less than an hour ago. Do not ask "
                    "again without new facts; a request whose reason states them is shown again."
                )
        req.attention = self._raise_item(requester, for_agent, req)
        return self._save(req, insert=True), False

    def _raise_item(self, requester: AgentNode, agent: AgentNode, req: BridgeRequest) -> str | None:
        try:
            attention = self.services.get("attention")
        except LookupError:
            return None
        machine = req.machine_name or req.machine
        jobs = (
            f". It runs in Slurm jobs on the cluster: {agent.name} uses the unit's shared job and "
            f"may submit up to {req.slurm_jobs} private job{'s' if req.slurm_jobs != 1 else ''} "
            "of its own"
            if req.slurm_jobs is not None and req.action == "open"
            else ""
        )
        if req.action == "open":
            what = (
                f"open the bridge {req.target_name or req.target} on {machine} for {agent.name}"
                + jobs
            )
        elif req.action == "manage":
            what = self._manage_text(requester, machine, req)
        elif req.action == "create":
            env = req.environment or EnvironmentSpec(name=req.target)
            details = [f"image {env.image or 'as the machine'}"]
            details.append(
                f"GPUs {', '.join(env.gpus) if env.gpus is not None else 'as the machine'}"
            )
            details.append(f"idle stop {idle_text(env.idle_stop)}")
            what = (
                f"add the environment {env.name} ({req.target}; {'; '.join(details)}) on "
                f"{machine}, offer it to {agent.name} only and open it for {agent.name}"
            )
        else:
            what = f"remove the environment {req.target_name or req.target} on {machine}"
            if req.closes:
                names = []
                for agent_id in req.closes:
                    try:
                        names.append(self.services.graph.get_agent(agent_id).name)
                    except (NotFound, GraphError):
                        names.append(agent_id)
                what += f", closing it for {', '.join(names)}"
        summary = (
            f"{requester.name} asks to {what}. Nothing happens unless you approve: your approval "
            f"is the second factor. Reason, in the agent's words: “{req.reason}” "
            f"[bridge request {req.id}]"
        )
        return attention.raise_item(requester.id, KIND, summary).id

    def _manage_text(self, agent: AgentNode, machine: str, req: BridgeRequest) -> str:
        from agent_dashboard.bridge.mandates import INSPECT, has_use  # noqa: PLC0415

        text = (
            f"manage the bridges of {machine}: open and close every bridge of that machine that "
            f"you offer to agents in its scope ({req.scope_name}), now or later, without asking "
            "you again"
        )
        if has_use(agent, INSPECT):
            text += f"; {agent.name} gets its own access to them as well"
        if req.slurm_jobs is not None:
            text += (
                f". It runs in Slurm jobs on the cluster: each task may submit up to "
                f"{req.slurm_jobs} private job{'s' if req.slurm_jobs != 1 else ''} of its own"
            )
        return text

    # ------------------------------------------------------------------ deciding

    def _claim(self, request_id: str, state: str) -> BridgeRequest:
        """Take a pending request at once (no await before the write): two clicks act once."""
        req = self.get(request_id)
        if req.state != "pending":
            raise RequestConflict(f"the request is already {req.state}")
        req.state = state  # type: ignore[assignment]
        req.decided_at = now_iso()
        self._save(req)
        self._resolve_item(req)
        return req

    async def approve(self, request_id: str, factor: str | None = None) -> BridgeRequest:
        """Carry out exactly what the user saw. ``factor`` goes once to the gateway's login and
        is kept nowhere."""
        req = self._claim(request_id, "approved")
        try:
            await self._check(req, refresh=True)
        except Refused as exc:
            req.state, req.error = "stale", str(exc)
            self._save(req)
            self._tell(req, f"{self.what(req)} was not done: {exc}. Ask again if still needed.")
            return req
        try:
            req.result = await self._carry_out(req, factor)
            req.state = "done"
        except HTTPException as exc:
            req.state, req.error = "failed", detail_of(exc)
        except Exception as exc:  # an answer this code does not expect
            log.exception("bridge request %s failed", req.id)
            req.state = "failed"
            req.error = f"unexpected error ({type(exc).__name__}); look at the Compute view"
        self._save(req)
        if req.state == "done":
            self._tell(req, f"the user approved: {req.result}")
        else:
            self._tell(
                req,
                f"the user approved your request to {self.what(req)}, but it failed: "
                f"{req.error} Nothing is retried.",
            )
        return req

    async def reject(self, request_id: str) -> BridgeRequest:
        req = self._claim(request_id, "rejected")
        req.result = "rejected by the user"
        self._save(req)
        self._tell(
            req,
            f"the user rejected your request to {self.what(req)}. Do not ask again without new "
            "facts.",
        )
        return req

    async def _carry_out(self, req: BridgeRequest, factor: str | None) -> str:
        agent = self._agent(req.for_agent)
        if req.action == "manage":
            return await self._manage(req, agent, factor)
        if req.action == "delete":
            await self.bridge.remove_bridge(req.target)
            return f"the environment {req.target} on {req.machine_name} is removed"
        done = ""
        if req.action == "create":
            env = req.environment or EnvironmentSpec(name=req.target)
            made = await self.bridge.add_environment(
                req.machine,
                NewEnvironment(
                    name=env.name,
                    image=env.image,
                    gpus=env.gpus,
                    idle_stop=env.idle_stop,
                ),
            )
            if made.id != req.target:  # the id is made from the name; it cannot differ
                raise HTTPException(409, f"the environment was made as {made.id}")
            self.bridge.registry.mark_made(made.id, req.id, agent.id)
            # Offered at the task only. Not through ``set_offer``: that may also set projects
            # up, which the user did not see here; a project without it fails the open below.
            offers = self.bridge.offers()
            offers.set(made.id, node_scope(agent.id), True)
            self.bridge.registry.save(offers)
            self.bridge._changed()
            self.bridge.mandates.soon()
            done = f"the environment {made.id} was added on {req.machine_name}, offered to "
            done += f"{agent.name} only, and "
        try:
            status = await self.bridge.open(agent.id, req.target)
        except HTTPException as exc:
            if done:
                raise HTTPException(409, f"{done}not opened: {detail_of(exc)}") from None
            raise
        status, login = await self._log_in(agent, req.target, status, factor)
        text = f"{done}{req.target} is open for {agent.name}"
        current = next((t for t in status.targets if t.name == req.target), None)
        if current is not None and current.needs_restart:
            text += (
                f". {agent.name}'s session started before it was offered, so it needs one restart "
                "to see the server"
            )
        return text + login

    async def _manage(self, req: BridgeRequest, agent: AgentNode, factor: str | None) -> str:
        """Keep the mandate; the agent's own access opens in the background."""
        from agent_dashboard.bridge.mandates import INSPECT, has_use  # noqa: PLC0415

        mandates = self.bridge.mandates
        try:
            mandates.grant(req)
        except Refused as exc:
            raise HTTPException(409, str(exc)) from None
        text = (
            f"you manage the bridges of {req.machine_name} for {req.scope_name}. `bridges.open` "
            "and `bridges.close` act at once there"
        )
        if factor:
            # One login for all units of the machine. On a Slurm machine it starts no job.
            unit = req.units[0] if req.units else req.machine
            multijob = req.slurm_jobs is not None
            login = self.bridge.open_login if multijob else self.bridge.connect_unit
            try:
                await login(unit, factor)
            except HTTPException as exc:
                text += f". The login failed ({detail_of(exc)}); the user is asked again"
        if has_use(agent, INSPECT):
            text += (
                ". Your own access is being opened; your session needs one restart if it does "
                "not show the server of a machine that was not offered to you before"
            )
        mandates.soon()
        return text

    async def _log_in(
        self, agent: AgentNode, target: str, status: AgentBridge, factor: str | None
    ) -> tuple[AgentBridge, str]:
        current = next((t for t in status.targets if t.name == target), None)
        if current is None or not current.login:
            return status, ""
        if not factor:
            return status, ". It waits for the user's second factor in the Bridge menu"
        try:
            return await self.bridge.submit_factor(agent.id, target, factor), ""
        except HTTPException as exc:
            return status, f". The login failed ({detail_of(exc)}); the Bridge menu asks again"

    # ------------------------------------------------------------------ notes

    def _resolve_item(self, req: BridgeRequest) -> None:
        if not req.attention:
            return
        try:
            self.services.get("attention").resolve(req.attention)
        except (LookupError, NotFound):
            pass

    def _tell(self, req: BridgeRequest, text: str) -> None:
        """One message from the host to the requester."""
        try:
            self.services.get("messaging").send(
                "user", req.requested_by, f"[bridges] {text}", project=req.project
            )
        except Exception as exc:  # noqa: BLE001 - a note must never fail the decision
            log.info("bridge note to %s not delivered: %s", req.requested_by, exc)


def detail_of(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, dict):
        text = str(detail.get("message") or "")
        if detail.get("needs_setup"):
            text += " Open the bridge once in the agent's Bridge menu, which sets it up."
        return text.strip()
    return str(detail)
