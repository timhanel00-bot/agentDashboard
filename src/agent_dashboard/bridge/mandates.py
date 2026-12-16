"""Agents that manage the bridges of a machine (PLAN.md 7.2, option ``bridges.manage``).

The user approves one mandate per agent and machine (a request like the others, ``requests.py``).
While it holds, the agent opens and closes the bridges of that machine that the user offers to
every agent in its scope, now or later, without another question. The scope alone counts, not what
the agents hold (``check_target``): opening or closing a bridge that the user offered, on a machine
the user approved, steers nobody. Without a mandate ``check_target`` applies as everywhere else.
Every rule is checked here, on the host, each time it acts:

* The capability, the option, the mandate, the scope, the offer and the gateway are looked up
  fresh for each act, and again after a connect that took long.
* A mandate ends when the user revokes it, when the agent is deleted or loses the capability or
  the option, when the machine is removed, and when the agent is moved to another place: its
  scope would no longer be the one approved. It never comes back by itself.
* With the option ``bridges.inspect`` the agent is offered what its mandates cover
  (``Offers.managed``, derived, never stored) and the host opens it for the agent, each unit
  once. On a Slurm machine that access logs in and starts no job. Without the option, or when
  the mandate ends, the host closes this access again; the bridges of other agents stay.

Nothing here follows from a preset. Each act is kept (``bridge_actions``) for the Compute view;
none makes an attention item.

Agents ask the nearest agent above them that has a mandate for the machine (``ask``); the host
carries the message, so no channel is needed. What is known about the use of an open bridge is in
``usage.py``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from agent_dashboard.bridge.models import BridgeAction, BridgeMandate, BridgeRequest
from agent_dashboard.bridge.registry import DASHBOARD, Managed, Offers, node_scope, project_scope
from agent_dashboard.bridge.requests import Refused, age_s, clean_reason, detail_of
from agent_dashboard.bridge.usage import BridgeUse
from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphState
from agent_dashboard.messaging.models import Refused as NotSent
from agent_dashboard.store import new_id

if TYPE_CHECKING:
    from agent_dashboard.bridge.service import BridgeService
    from agent_dashboard.services import Services

log = logging.getLogger(__name__)

MANAGE = "bridges.manage"
INSPECT = "bridges.inspect"
OWN_REASON = "its own access, to look after the machine"
# The actions of a mandate kept, and those a view gets.
KEPT = 1000
SHOWN = 50
ENDED_SHOWN = 10
# An agent asks again for the same bridge after this long; a request nobody answered is
# forgotten after the second.
ASK_AGAIN_S = 1800
ASK_FORGOTTEN_S = 86400
MAX_WAITING = 3
# A control request waits this long for a bridge to open; the rest arrives as a message.
OPEN_WAIT_S = 60.0


def place_of(agent: AgentNode) -> str:
    """The scope entry of where the agent is: its scope is everything there."""
    return node_scope(agent.parent) if agent.parent else project_scope(agent.project)


def has_use(agent: AgentNode, option: str) -> bool:
    return option in effective_capabilities(agent)


class Mandates:
    def __init__(self, services: Services, bridge: BridgeService) -> None:
        self.services = services
        self.bridge = bridge
        self.store = services.store
        self.use = BridgeUse(services, bridge)
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._own_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ storage

    def _rows(self, where: str, params: list[Any]) -> list[BridgeMandate]:
        rows = self.store.query(f"SELECT data FROM bridge_mandates WHERE {where}", params)
        return [BridgeMandate.model_validate_json(r["data"]) for r in rows]

    def get(self, mandate_id: str) -> BridgeMandate | None:
        return next(iter(self._rows("id=?", [mandate_id])), None)

    def _stored(self) -> list[BridgeMandate]:
        return self._rows("state='active' ORDER BY approved_at, rowid", [])

    def _save(self, mandate: BridgeMandate) -> None:
        data = mandate.model_copy(update={"access": [], "needs_restart": [], "actions": []})
        self.store.execute(
            "INSERT INTO bridge_mandates(id, agent, machine, state, approved_at, data) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, "
            "data=excluded.data",
            [
                mandate.id,
                mandate.agent,
                mandate.machine,
                mandate.state,
                mandate.approved_at,
                data.model_dump_json(),
            ],
        )

    def _record(self, mandate: BridgeMandate, action: BridgeAction) -> None:
        with self.store.tx():
            self.store.execute(
                "INSERT INTO bridge_actions(mandate, data) VALUES(?,?)",
                [mandate.id, action.model_dump_json()],
            )
            self.store.execute(
                "DELETE FROM bridge_actions WHERE mandate=? AND id <= (SELECT id FROM "
                "bridge_actions WHERE mandate=? ORDER BY id DESC LIMIT 1 OFFSET ?)",
                [mandate.id, mandate.id, KEPT],
            )
        self.bridge._changed()

    def _action(self, kind: str, agent: AgentNode, unit: str, **fields: Any) -> BridgeAction:
        name = self.bridge.registry.names().get(unit, unit)
        return BridgeAction(
            at=now_iso(),
            action=kind,  # type: ignore[arg-type]
            agent=agent.id,
            agent_name=agent.name,
            unit=unit,
            unit_name=name,
            **fields,
        )

    # ------------------------------------------------------------------ which ones hold

    def _why_over(self, mandate: BridgeMandate, state: GraphState) -> str:
        """Why the mandate no longer holds; empty while it does."""
        agent = state.nodes.get(mandate.agent)
        if not isinstance(agent, AgentNode):
            return "the agent was deleted"
        if not has_use(agent, MANAGE):
            missing = MANAGE if "bridges.spawn" in agent.capabilities else "bridges.spawn"
            return f"{agent.name} no longer holds {missing}"
        if place_of(agent) != mandate.scope or agent.project != mandate.project:
            return f"{agent.name} was moved, so its scope is no longer the one that was approved"
        return ""

    def active(self, state: GraphState | None = None) -> list[BridgeMandate]:
        """The mandates that hold, judged now."""
        stored = self._stored()
        if not stored:
            return []
        graph = state or self.services.graph.load()
        return [m for m in stored if not self._why_over(m, graph)]

    def check(self, machines: set[str] | None = None) -> None:
        """End the mandates that no longer hold (``machines``: those the gateway knows). Called
        on every change of an agent that matters, so a mandate that was over for a moment does
        not come back."""
        stored = self._stored()
        if not stored:
            return
        state = self.services.graph.load()
        for mandate in stored:
            why = self._why_over(mandate, state)
            if not why and machines is not None and mandate.machine not in machines:
                why = "the machine was removed"
            if why:
                self._end(mandate, why)

    def removed(self, machine: str) -> None:
        for mandate in self._stored():
            if mandate.machine == machine:
                self._end(mandate, "the machine was removed")

    def _end(self, mandate: BridgeMandate, why: str) -> None:
        """End it and the agent's own access; what it opened for others stays open. The caller
        (or the next poll) has the gateway refuse the clients (``BridgeService.reconcile``)."""
        mandate.state, mandate.ended_at, mandate.end_reason = "ended", now_iso(), why
        self._save(mandate)
        self._drop_own(mandate)
        log.info("mandate of %s for %s ended: %s", mandate.agent, mandate.machine, why)
        self.bridge._changed()
        if mandate.agent in self.services.graph.load().nodes:
            self._tell(
                mandate.agent,
                f"your approval to manage the bridges of {mandate.machine_name} ended: {why}. "
                "The bridges you opened for others stay open; your own access is closed.",
            )
        self._renew_instructions(mandate)

    def _drop_own(self, mandate: BridgeMandate, units: set[str] | None = None) -> None:
        """Close what the host opened for the agent (``units``: only these)."""
        nodes = self.services.graph.load().nodes
        for unit, opened in list(mandate.own.items()):
            if units is not None and unit not in units:
                continue
            del mandate.own[unit]
            agent = nodes.get(mandate.agent)
            if opened and isinstance(agent, AgentNode) and unit in agent.bridge_targets:
                self.bridge._set_wanted(agent.id, unit, False)
                self._record(mandate, self._action("close", agent, unit, own=True))
        self._save(mandate)

    async def revoke(self, mandate_id: str) -> BridgeMandate:
        mandate = self.get(mandate_id)
        if mandate is None:
            raise HTTPException(404, f"unknown mandate {mandate_id}")
        if mandate.state == "active":
            self._end(mandate, "the user revoked it")
            await self.bridge.reconcile()
        return next(m for m in self.shown(everything=True) if m.id == mandate_id)

    def resume(self) -> None:
        """At startup: changes the dashboard did not see while it was stopped."""
        self.check()

    # ------------------------------------------------------------------ whom it serves

    def serves(self, agent: AgentNode, state: GraphState) -> list[AgentNode]:
        """Every agent in the scope of ``agent``, never itself."""
        view = state.view(agent.project)
        nodes = [view.nodes.get(node_id) for node_id in sorted(view.scope(agent.id))]
        return [n for n in nodes if isinstance(n, AgentNode) and n.id != agent.id]

    def in_scope(self, holder: AgentNode, agent: AgentNode) -> None:
        """Raises ``Refused`` unless ``agent`` is ``holder`` itself or in its scope."""
        served = self.serves(holder, self.services.graph.load())
        if agent.id != holder.id and all(a.id != agent.id for a in served):
            raise Refused(
                f"{agent.name} is outside your scope: your siblings and what is inside sibling "
                "groups"
            )

    def covers(self, holder: AgentNode, agent: AgentNode, unit: str) -> bool:
        """Whether a mandate of ``holder`` lets it close ``unit`` for ``agent``."""
        try:
            self.in_scope(holder, agent)
        except Refused:
            return False
        return self.held(holder.id, self.bridge.machine_of_unit(unit)) is not None

    def apply(self, offers: Offers) -> Offers:
        """Add what agents are offered through their mandates (``Offers.managed``)."""
        offers.machine_of = self.bridge.machine_of_unit
        for mandate in self.active(offers.state):
            agent = offers.state.nodes[mandate.agent]
            if isinstance(agent, AgentNode) and has_use(agent, INSPECT):
                served = tuple(a.id for a in self.serves(agent, offers.state))
                offers.managed.setdefault(agent.id, []).append(Managed(mandate.machine, served))
                looks = {unit for unit, opened in mandate.own.items() if opened}
                offers.looks.setdefault(agent.id, set()).update(looks)
        return offers

    def held(self, agent_id: str, machine: str) -> BridgeMandate | None:
        return next(
            (m for m in self.active() if m.agent == agent_id and m.machine == machine), None
        )

    def manager_of(self, agent: AgentNode, machine: str) -> AgentNode | None:
        """Whom ``agent`` asks for bridges of ``machine``: the nearest agent above it with a
        mandate for it."""
        state = self.services.graph.load()
        found = []
        for order, mandate in enumerate(self.active(state)):
            holder = state.nodes[mandate.agent]
            if (
                mandate.machine == machine
                and isinstance(holder, AgentNode)
                and any(a.id == agent.id for a in self.serves(holder, state))
            ):
                found.append((-state.level(holder.id), order, holder))
        return min(found, key=lambda f: f[:2])[2] if found else None

    def covered(
        self, agent: AgentNode, machine: str, offers: Offers
    ) -> tuple[list[str], list[AgentNode]]:
        """The units of ``machine`` offered to agents that ``agent`` serves, and those agents."""
        units, agents = set(), []
        for served in self.serves(agent, offers.state):
            own = {
                u
                for u in offers.entries
                if offers.machine_of(u) == machine and offers.by_entries(u, node_scope(served.id))
            }
            if own:
                units |= own
                agents.append(served)
        return sorted(units), agents

    # ------------------------------------------------------------------ granting

    def grant(self, req: BridgeRequest) -> BridgeMandate:
        """The user approved ``req``. Raises ``Refused`` when the agent has it already."""
        self.check()  # one that is over but not ended yet would still hold its place
        if self.held(req.requested_by, req.machine):
            raise Refused(f"it already manages the bridges of {req.machine_name}")
        agent = self.services.graph.get_agent(req.requested_by)
        mandate = BridgeMandate(
            id=new_id(),
            agent=agent.id,
            agent_name=agent.name,
            project=agent.project,
            machine=req.machine,
            machine_name=req.machine_name,
            scope=req.scope,
            scope_name=req.scope_name,
            reason=req.reason,
            request=req.id,
            approved_at=now_iso(),
        )
        self._save(mandate)
        self.bridge._changed()
        self._renew_instructions(mandate)
        return mandate

    def of_request(self, request_id: str) -> BridgeMandate | None:
        rows = self.store.query("SELECT data FROM bridge_mandates")
        found = [BridgeMandate.model_validate_json(r["data"]) for r in rows]
        return next((m for m in found if m.request == request_id), None)

    # ------------------------------------------------------------------ the agent's own access

    def soon(self) -> None:
        """Bring the agents' own access up to date in the background: connecting can take as
        long as building a container."""
        if not self._stored():
            return
        self._background(self._own_access())

    def _background(self, work: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def settled(self) -> None:
        """Wait for the work in the background (tests)."""
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _own_access(self) -> None:
        async with self._own_lock:
            for mandate in self.active():
                try:
                    await self._bring_up(mandate.id)
                except Exception:  # one machine must not keep the others waiting
                    log.exception("own access of mandate %s", mandate.id)

    def trim(self) -> None:
        """Close what the agents' own access no longer covers (offers, scopes and the option
        change). The caller has the gateway refuse the clients."""
        if not self._stored() or not self.bridge._configs():
            return  # without the gateway's units nothing can be judged
        offers = self.bridge.offers()
        for mandate in self.active(offers.state):
            agent = offers.state.nodes[mandate.agent]
            assert isinstance(agent, AgentNode)
            gone = set(mandate.own) - set(self._access(mandate, agent, offers))
            if gone:
                self._drop_own(mandate, gone)

    def _now(self, mandate_id: str) -> tuple[BridgeMandate, AgentNode, list[str]] | None:
        """The mandate, its agent and what its own access covers, all read now."""
        mandate = next((m for m in self.active() if m.id == mandate_id), None)
        if mandate is None:
            return None
        agent = self.services.graph.get_agent(mandate.agent)
        return mandate, agent, self._access(mandate, agent, self.bridge.offers())

    def _access(self, mandate: BridgeMandate, agent: AgentNode, offers: Offers) -> list[str]:
        if agent.runtime != "terok" or not has_use(agent, INSPECT):
            return []
        configs = self.bridge._configs()
        return [u for u in self.covered(agent, mandate.machine, offers)[0] if u in configs]

    async def _bring_up(self, mandate_id: str) -> None:
        """Open what the agent's own access covers, each unit once: one that failed, dropped or
        was closed is the agent's or the user's to open again."""
        now = self._now(mandate_id)
        if now is None or not now[2]:
            return
        for unit in now[2]:
            now = self._now(mandate_id)  # the last one took a while
            if now is None or unit not in now[2] or unit in now[0].own:
                continue
            mandate, agent, _ = now
            if unit in agent.bridge_targets:
                mandate.own[unit] = False  # opened by the user: it stays when the mandate ends
                self._save(mandate)
                continue
            error = ""
            # Said first: the host opens it to look, so a Slurm machine starts no job for it.
            mandate.own[unit] = True
            self._save(mandate)
            try:
                await self.bridge.open(agent.id, unit)
            except HTTPException as exc:
                error = detail_of(exc)
            now = self._now(mandate_id)
            if now is None or unit not in now[2]:  # over meanwhile
                if agent.id in self.services.graph.load().nodes:
                    await self.bridge.close(agent.id, unit)
                continue
            mandate = now[0]
            mandate.own[unit] = not error
            self._save(mandate)
            self._record(
                mandate,
                self._action("open", agent, unit, reason=OWN_REASON, own=True, error=error),
            )
        configs = self.bridge._configs()
        mandate = self.get(mandate_id)
        if mandate is not None and any(
            c.multijob
            for u, c in configs.items()
            if self.bridge.machine_of_unit(u) == mandate.machine
        ):
            # A unit offered to the agent itself meanwhile gives it the jobs of every task.
            await self.bridge._apply_job_limits(mandate.machine, configs)

    # ------------------------------------------------------------------ opening

    async def _allowed(self, holder_id: str, agent_id: str, unit: str) -> BridgeMandate:
        """Every rule for opening ``unit``, checked now; raises ``Refused``."""
        requests = self.bridge.requests
        holder, agent = requests._agent(holder_id), requests._agent(agent_id)
        if not has_use(holder, MANAGE):
            raise Refused(f"{holder.name} does not hold {MANAGE} (any more)")
        self.in_scope(holder, agent)
        configs = await requests._configs(refresh=True)
        requests._check_open(agent, unit, configs, entries_only=agent.id != holder.id)
        machine = self.bridge.machine_of_unit(unit)
        mandate = self.held(holder_id, machine)
        if mandate is None:
            raise Refused(
                f"the user has not approved that you manage the bridges of {machine}. Ask once "
                f"with `bridges.manage` (machine {machine}, and why); after that you open and "
                "close its offered bridges without asking"
            )
        return mandate

    async def open(
        self, holder: AgentNode, agent: AgentNode, unit: str, reason: str
    ) -> dict[str, Any]:
        """Open ``unit`` for ``agent`` at once. Raises ``Refused``; a failed connect as well."""
        await self._allowed(holder.id, agent.id, unit)
        task = self._background(self._open(holder, agent, unit, clean_reason(reason)))
        done, _ = await asyncio.wait({task}, timeout=OPEN_WAIT_S)
        if done:
            return task.result()
        task.add_done_callback(lambda t: self._late(t, holder, agent, unit))
        return {
            "result": "opening",
            "note": "The machine takes a while (a first connect builds the container). You get a "
            "[bridges] message with the outcome; do not repeat the command.",
        }

    def _late(self, task: asyncio.Task[Any], holder: AgentNode, agent: AgentNode, unit: str):
        if task.cancelled():
            return
        error = task.exception()
        if error is None:
            text = f"{unit} is open for {agent.name}. {task.result().get('note', '')}"
        else:
            text = f"opening {unit} for {agent.name} failed: {error}"
        self._tell(holder.id, text.strip())

    async def _open(
        self, holder: AgentNode, agent: AgentNode, unit: str, reason: str
    ) -> dict[str, Any]:
        lock = self._locks.setdefault((agent.id, unit), asyncio.Lock())
        async with lock:
            mandate = await self._allowed(holder.id, agent.id, unit)
            own = agent.id == holder.id
            if own and mandate.own.get(unit) and not self._only_looks(agent, unit):
                # Offered to the agent itself: from now on a bridge like any other agent's.
                mandate.own[unit] = False
                self._save(mandate)
            elif unit in self.services.graph.get_agent(agent.id).bridge_targets:
                return {"result": "already open"}
            try:
                status = await self.bridge.open(agent.id, unit)
            except HTTPException as exc:
                error = detail_of(exc)
                self._record(
                    mandate,
                    self._action("open", agent, unit, reason=reason, own=own, error=error),
                )
                raise Refused(f"{error} Nothing is retried") from None
            try:
                mandate = await self._allowed(holder.id, agent.id, unit)
            except Refused as exc:  # the connect took long and the world changed
                await self.bridge.close(agent.id, unit)
                raise Refused(f"it was closed again: {exc}") from None
            if own and self._only_looks(agent, unit):
                mandate.own[unit] = True
                self._save(mandate)
            self._record(mandate, self._action("open", agent, unit, reason=reason, own=own))
            self._answer(agent.id, unit, "opened")
        current = next((t for t in status.targets if t.name == unit), None)
        notes = []
        if current is not None and current.login:
            notes.append(
                "The machine asks for a second factor: the user was asked for it and the bridge "
                "works once they typed it."
            )
        if current is not None and current.needs_restart:
            notes.append(
                f"{agent.name}'s session started before this bridge was offered, so it needs one "
                "restart before it sees the server."
            )
        if not own:
            self.carry(
                holder,
                agent,
                " ".join([f"[bridges] {unit} is open for you. {holder.name}: “{reason}”", *notes]),
            )
        return {"result": "open", "note": " ".join(notes)}

    def _only_looks(self, agent: AgentNode, unit: str) -> bool:
        """Whether ``unit`` reaches the agent through its mandate alone."""
        return not self.bridge.offers().by_entries(unit, node_scope(agent.id))

    # ------------------------------------------------------------------ closing

    async def close(
        self, holder: AgentNode, agent: AgentNode, unit: str, reason: str, force: bool
    ) -> dict[str, Any]:
        """Close ``unit`` for another agent, or decline its waiting request. Raises ``Refused``
        when that needs a reason or would end running work."""
        reason = clean_reason(reason)
        if not reason:
            raise Refused("give a reason: the host sends it to the agent")
        mandate = self._may_close(holder.id, agent.id, unit)
        if unit not in self.services.graph.get_agent(agent.id).bridge_targets:
            if mandate is None or not self._waiting(agent.id, unit):
                return {"result": "not open"}
            self._answer(agent.id, unit, "declined")
            self._record(mandate, self._action("decline", agent, unit, reason=reason))
            self.carry(
                holder,
                agent,
                f"[bridges] Your request for {unit} was declined. {holder.name}: “{reason}”",
            )
            return {"result": "declined"}
        running = await self.use.running(agent.id, unit)
        if running and not force:
            raise Refused(
                f"{agent.name} has work running on {unit}, which closing would end: "
                f"{'; '.join(running)}. Agree on a hand-over with it, or pass `force` with the "
                "reason"
            )
        mandate = self._may_close(holder.id, agent.id, unit)  # the gateway's answer took a while
        try:
            await self.bridge.close(agent.id, unit)
        except HTTPException as exc:
            raise Refused(detail_of(exc)) from None
        if mandate is not None:
            self._record(
                mandate,
                self._action("close", agent, unit, reason=reason, forced=bool(running)),
            )
        ended = f" This ended: {'; '.join(running)}." if running else ""
        self.carry(
            holder,
            agent,
            f"[bridges] {unit} was closed for you.{ended} {holder.name}: “{reason}”",
        )
        return {"result": "closed", "ended": running}

    def _may_close(self, holder_id: str, agent_id: str, unit: str) -> BridgeMandate | None:
        """The mandate that covers it; without one the rule of every other operation
        (``check_target``) decides. Raises ``Refused``."""
        requests = self.bridge.requests
        holder, agent = requests._agent(holder_id), requests._agent(agent_id)
        if self.covers(holder, agent, unit):
            return self.held(holder.id, self.bridge.machine_of_unit(unit))
        requests._reach(holder, agent)
        return None

    # ------------------------------------------------------------------ requests of agents

    def ask(self, agent: AgentNode, unit: str, reason: str, duration: str) -> dict[str, Any]:
        """One message of ``agent`` to whoever manages the bridge. Raises ``Refused``."""
        offers = self.bridge.offers()
        if not offers.by_entries(unit, node_scope(agent.id)):
            raise Refused(f"{unit} is not offered to you; only the user offers bridges")
        if unit in agent.bridge_targets:
            raise Refused(f"{unit} is already open for you")
        manager = self.manager_of(agent, self.bridge.machine_of_unit(unit))
        if manager is None:
            raise Refused(
                f"no agent manages {unit} for you; ask the user to open it (`anet blocker`)"
            )
        row = self.store.query_one(
            "SELECT at, state FROM bridge_asks WHERE agent=? AND unit=?", [agent.id, unit]
        )
        if row is not None and row["state"] != "opened" and age_s(row["at"]) < ASK_AGAIN_S:
            raise Refused(
                f"you already asked for {unit} less than {ASK_AGAIN_S // 60} minutes ago. Wait "
                "for the answer and go on with other work"
            )
        waiting = [u for u in self.waiting_of(agent.id) if u != unit]
        if len(waiting) >= MAX_WAITING:
            raise Refused(f"your requests for {', '.join(waiting)} still wait; wait for those")
        reason, duration = clean_reason(reason), clean_reason(duration)[:200]
        running = self.services.sessions.is_running(manager.id)
        try:
            self.services.get("messaging").carry(
                agent.id,
                manager.id,
                f"[bridges] {agent.name} asks you to open {unit} for it. For how long: "
                f"{duration}. Why: “{reason}”",
            )
        except NotSent as exc:
            raise Refused(str(exc)) from None
        self.store.execute(
            "INSERT OR REPLACE INTO bridge_asks(agent, unit, state, at, reason, duration) "
            "VALUES(?,?,?,?,?,?)",
            [agent.id, unit, "waiting", now_iso(), reason, duration],
        )
        return {"result": "asked", "manager": manager.name, "running": running}

    def waiting(self) -> list[dict[str, str]]:
        """The requests nobody answered yet: agent, unit, at, reason, duration."""
        nodes = self.services.graph.load().nodes
        found = []
        for row in self.store.query(
            "SELECT agent, unit, at, reason, duration FROM bridge_asks WHERE state='waiting' "
            "ORDER BY at"
        ):
            agent = nodes.get(row["agent"])
            if (
                isinstance(agent, AgentNode)
                and row["unit"] not in agent.bridge_targets
                and age_s(row["at"]) < ASK_FORGOTTEN_S
            ):
                found.append({k: row[k] for k in ("agent", "unit", "at", "reason", "duration")})
        return found

    def waiting_of(self, agent_id: str) -> list[str]:
        return [w["unit"] for w in self.waiting() if w["agent"] == agent_id]

    def _waiting(self, agent_id: str, unit: str) -> bool:
        return unit in self.waiting_of(agent_id)

    def _answer(self, agent_id: str, unit: str, state: str) -> None:
        self.store.execute(
            "UPDATE bridge_asks SET state=? WHERE agent=? AND unit=?", [state, agent_id, unit]
        )

    def nothing_to_do(self, agent: AgentNode) -> bool:
        """For the wake timer: the agent's timer is set to skip empty rounds, and no agent it
        serves has a bridge open (but to look after a machine itself) or waits for one."""
        if not agent.options.wake_for_bridges or not has_use(agent, "bridges.spawn"):
            return False
        offers = self.bridge.offers()
        served = {a.id: a for a in self.serves(agent, offers.state)}
        return not any(
            not offers.by_mandate(unit, a.id) for a in served.values() for unit in a.bridge_targets
        ) and not any(w["agent"] in served for w in self.waiting())

    # ------------------------------------------------------------------ views

    def shown(self, everything: bool = False) -> list[BridgeMandate]:
        """The current mandates, then the last ended ones, with their newest actions."""
        ended = self._rows("state='ended' ORDER BY rowid DESC", [])
        offers, names = self.bridge.offers(), self.bridge.registry.names()
        found = []
        for mandate in [*self.active(), *(ended if everything else ended[:ENDED_SHOWN])]:
            mandate.machine_name = names.get(mandate.machine, mandate.machine_name)
            node = offers.state.nodes.get(mandate.agent)
            if isinstance(node, AgentNode):
                mandate.agent_name = node.name
                if mandate.state == "active":
                    mandate.access = self._access(mandate, node, offers)
                    mandate.needs_restart = self.bridge.unseen(node.id, mandate.access)
            rows = self.store.query(
                "SELECT data FROM bridge_actions WHERE mandate=? ORDER BY id DESC LIMIT ?",
                [mandate.id, SHOWN],
            )
            mandate.actions = [BridgeAction.model_validate_json(r["data"]) for r in rows]
            found.append(mandate)
        return found

    def scope_text(self, scope: str) -> str:
        offers = self.bridge.offers()
        try:
            ref = offers.ref(scope)
        except KeyError:
            return scope
        return "the dashboard" if scope == DASHBOARD else f"the {ref.kind} {ref.name}"

    # ------------------------------------------------------------------ messages

    def carry(self, sender: AgentNode, recipient: AgentNode, text: str) -> None:
        """A note in the name of the acting agent, whose words it holds: never the user's."""
        try:
            self.services.get("messaging").carry(sender.id, recipient.id, text)
        except Exception as exc:  # noqa: BLE001 - a note must never undo the act
            log.info("bridge note to %s not delivered: %s", recipient.id, exc)

    def _tell(self, agent_id: str, text: str) -> None:
        """One message of the host, about what the host did."""
        try:
            agent = self.services.graph.get_agent(agent_id)
            self.services.get("messaging").send(
                "user", agent_id, f"[bridges] {text}", project=agent.project
            )
        except Exception as exc:  # noqa: BLE001
            log.info("bridge note to %s not delivered: %s", agent_id, exc)

    def _renew_instructions(self, mandate: BridgeMandate) -> None:
        """Whom to ask changed for the agents below, and what the agent itself may do."""
        state = self.services.graph.load()
        agent = state.nodes.get(mandate.agent)
        if not isinstance(agent, AgentNode):
            return
        running: Callable[[str], bool] = self.services.sessions.is_running
        wanted = [a.id for a in [agent, *self.serves(agent, state)] if running(a.id)]
        if not wanted:
            return

        async def renew() -> None:
            for agent_id in wanted:
                try:
                    await self.services.sessions.reinstall_instructions(agent_id)
                except Exception as exc:  # noqa: BLE001 - they get them at their next start
                    log.info("instructions of %s: %s", agent_id, exc)

        self._background(renew())
