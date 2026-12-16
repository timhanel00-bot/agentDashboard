"""What the dashboard knows about the use of open bridges (PLAN.md 7.2, ``bridges.usage``).

Two sources, both there anyway: the gateway's list of a client's sessions (with how long each has
been idle) and Slurm jobs, and the tool calls in the agents' transcripts, whose titles name the
``compute-…`` server. From a call only its time and the unit are kept. What neither shows is
*unknown* and reported as that: a runtime may name its calls in another way, and what a command
started in the background leaves no trace here.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agent_dashboard.bridge.gateway import GatewayError
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import Event, now_iso
from agent_dashboard.graph.core import NotFound

if TYPE_CHECKING:
    from agent_dashboard.bridge.service import BridgeService
    from agent_dashboard.services import Services

UNKNOWN = "unknown"
NOTE = (
    "last_use is the last call or session activity the dashboard saw; unknown means that it saw "
    "none, not that the bridge was never used. Work that a command started in the background "
    "does not count as use and is not shown: ask the agent. GPUs, CPUs and memory are shared by "
    "all units of a machine."
)
# How the runtimes title a call to an MCP server: Claude Code "mcp__<server>__<tool>", Codex
# "Tool: <server>/<tool>".
_CALL = re.compile(r"^(?:mcp__(?P<claude>.+?)__|Tool: (?P<codex>[^/\s]+)/)")


def called_server(title: str) -> str:
    """The MCP server a tool call goes to, if its title says so."""
    found = _CALL.match(title)
    return (found["claude"] or found["codex"] or "") if found else ""


class BridgeUse:
    def __init__(self, services: Services, bridge: BridgeService) -> None:
        self.services = services
        self.bridge = bridge
        self.store = services.store
        # Calls that have not ended: (transcript, call id) -> (agent, unit).
        self._calls: dict[tuple[str, str], tuple[str, str]] = {}

    # ------------------------------------------------------------------ what is seen

    def opened(self, agent_id: str, unit: str) -> None:
        self.store.execute(
            "INSERT OR REPLACE INTO bridge_use(agent, unit, opened_at, last_call) "
            "VALUES(?,?,?,NULL)",
            [agent_id, unit, now_iso()],
        )

    def closed(self, agent_id: str, unit: str) -> None:
        self.store.execute("DELETE FROM bridge_use WHERE agent=? AND unit=?", [agent_id, unit])
        self._calls = {k: v for k, v in self._calls.items() if v != (agent_id, unit)}

    def forget(self, agent_id: str) -> None:
        self.store.execute("DELETE FROM bridge_use WHERE agent=?", [agent_id])
        self.store.execute("DELETE FROM bridge_asks WHERE agent=?", [agent_id])
        self._calls = {k: v for k, v in self._calls.items() if v[0] != agent_id}

    def on_event(self, event: Event) -> None:
        """``session.event``: a call to a compute server began or ended."""
        data = event.data if isinstance(event.data, dict) else {}
        kind, source = data.get("kind"), str(data.get("agent") or "")
        if kind == "turn_end":
            self._calls = {k: v for k, v in self._calls.items() if k[0] != source}
            return
        if kind not in ("tool_call", "tool_update"):
            return
        body = data.get("data") or {}
        key = (source, str(body.get("id") or ""))
        ended = body.get("status") in ("completed", "failed")
        if kind == "tool_update":
            call = self._calls.get(key)
            if call is not None and ended:
                del self._calls[key]
                self._used(*call)
            return
        server = called_server(str(body.get("title") or ""))
        if not server.startswith("compute-"):
            return
        call = self._open_unit(source, server)
        if call is not None:
            self._used(*call)
            if not ended:
                self._calls[key] = call

    def _open_unit(self, source: str, server: str) -> tuple[str, str] | None:
        """The agent of a transcript (a subagent's belongs to its agent) and its open unit."""
        from agent_dashboard.bridge.service import server_name  # noqa: PLC0415 - imports this

        nodes = self.services.graph.load().nodes
        agent = nodes.get(source)
        if agent is None:
            try:
                agent = nodes.get(self.services.get("subagents").get(source).agent)
            except (LookupError, NotFound):
                return None
        if not isinstance(agent, AgentNode):
            return None
        unit = next((u for u in agent.bridge_targets if server_name(u) == server), None)
        return (agent.id, unit) if unit else None

    def _used(self, agent_id: str, unit: str) -> None:
        self.store.execute(
            "INSERT INTO bridge_use(agent, unit, last_call) VALUES(?,?,?) "
            "ON CONFLICT(agent, unit) DO UPDATE SET last_call=excluded.last_call",
            [agent_id, unit, now_iso()],
        )

    def calls_running(self, agent_id: str, unit: str) -> int:
        return sum(1 for call in self._calls.values() if call == (agent_id, unit))

    # ------------------------------------------------------------------ what runs

    async def _sessions(self, agent_id: str, unit: str) -> list[dict[str, Any]]:
        """The live sessions of the agent's client. Raises ``GatewayError``."""
        record = self.bridge.store.get(agent_id, unit)
        if record is None:
            return []
        client = (await self.bridge.gateway.clients()).get(record.client_id) or {}
        return [s for s in client.get("sessions") or [] if not s.get("closed")]

    async def _jobs(self, unit: str) -> list[dict[str, Any]]:
        """The Slurm jobs of ``unit`` that did not end. Raises ``GatewayError``."""
        return [
            j
            for j in await self.bridge.gateway.jobs(unit)
            if j.get("state") not in ("terminal", "stopping")
        ]

    def _owned(self, jobs: list[dict[str, Any]], agent_id: str, unit: str) -> list[dict[str, Any]]:
        record = self.bridge.store.get(agent_id, unit)
        return [j for j in jobs if record is not None and j.get("owner") == record.client_id]

    async def running(self, agent_id: str, unit: str) -> list[str]:
        """What closing ``unit`` for the agent would end, in words."""
        found = []
        calls = self.calls_running(agent_id, unit)
        if calls:
            found.append("a call is running" if calls == 1 else f"{calls} calls are running")
        try:
            for s in await self._sessions(agent_id, unit):
                found.append(f"a live session (idle for {_ago(s.get('idle'))})")
            for j in self._owned(await self._jobs(unit), agent_id, unit):
                found.append(f"Slurm job {_job_name(j)} ({_job_state(j)})")
        except GatewayError as exc:
            found.append(f"unknown work: the gateway does not say what runs ({exc.message})")
        return found

    # ------------------------------------------------------------------ the report

    async def report(
        self, units: list[str], served: dict[str, AgentNode], holder: AgentNode
    ) -> list[dict[str, Any]]:
        """One entry per unit: state, limits, who has it open and who waits. Only agents in
        ``served`` (and ``holder``) are named; of the others, the number."""
        bridges = {b.id: b for b in await self.bridge.bridges()}
        waiting = self.bridge.mandates.waiting()
        offers = self.bridge.offers()
        rows = {
            (r["agent"], r["unit"]): r
            for r in self.store.query("SELECT agent, unit, opened_at, last_call FROM bridge_use")
        }
        result = []
        for unit in units:
            b = bridges.get(unit)
            if b is None:
                continue
            machine = b.parent or b.id
            try:
                jobs = await self._jobs(unit) if b.jobs else []
            except GatewayError:
                jobs = None  # type: ignore[assignment]
            names = {**served, holder.id: holder}
            entry: dict[str, Any] = {
                "id": unit,
                "name": b.name,
                "state": b.route or UNKNOWN,
                "gpus": b.gpus,
                "limits": {"cpus": b.cpus, "memory": b.memory},
                "shares_host_with": sorted(
                    o.id for o in bridges.values() if (o.parent or o.id) == machine and o.id != unit
                ),
                "open": [
                    await self._open_entry(
                        names[t.agent], unit, jobs, rows.get((t.agent, unit)), offers
                    )
                    for t in b.open
                    if t.agent in names
                ],
                "open_for_agents_outside_your_reach": sum(
                    1 for t in b.open if t.agent not in names
                ),
                "waiting": [
                    {
                        "agent": served[w["agent"]].name,
                        "asked_at": w["at"],
                        "for": w["duration"],
                        "reason": w["reason"],
                    }
                    for w in waiting
                    if w["unit"] == unit and w["agent"] in served
                ],
            }
            if b.jobs:
                entry["slurm"] = (
                    UNKNOWN
                    if jobs is None
                    else {
                        "shared_job": next(
                            (_job(j) for j in jobs if j.get("kind") == "shared"), None
                        ),
                        "private_jobs_of_all": sum(1 for j in jobs if j.get("kind") != "shared"),
                    }
                )
            result.append(entry)
        return result

    async def _open_entry(
        self,
        agent: AgentNode,
        unit: str,
        jobs: list[dict[str, Any]] | None,
        row: Any,
        offers: Any,
    ) -> dict[str, Any]:
        used = [_seconds(row["last_call"])] if row is not None and row["last_call"] else []
        calls = self.calls_running(agent.id, unit)
        if calls:
            used.append(time.time())
        sessions: Any = []
        try:
            for s in await self._sessions(agent.id, unit):
                idle = s.get("idle")
                if isinstance(idle, int | float):
                    used.append(time.time() - idle)
                sessions.append({"idle": _ago(idle)})
        except GatewayError:
            sessions = UNKNOWN
        return {
            "agent": agent.name,
            "since": row["opened_at"] if row is not None and row["opened_at"] else UNKNOWN,
            "last_use": f"{_ago(time.time() - max(used))} ago" if used else UNKNOWN,
            "calls_running": calls,
            "sessions": sessions,
            "jobs": UNKNOWN
            if jobs is None
            else [_job(j) for j in self._owned(jobs, agent.id, unit)],
            "own_access": offers.by_mandate(unit, agent.id),
        }


def _seconds(iso: str) -> float:
    return datetime.fromisoformat(iso).astimezone(UTC).timestamp()


def _ago(seconds: Any) -> str:
    if not isinstance(seconds, int | float):
        return UNKNOWN
    seconds = max(0, int(seconds))
    if seconds < 120:
        return f"{seconds} s"
    if seconds < 7200:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h"


def _job_name(job: dict[str, Any]) -> str:
    return str(job.get("slurm_job_id") or job.get("job_id") or "")


def _job_state(job: dict[str, Any]) -> str:
    return str(job.get("scheduler_state") or job.get("state") or UNKNOWN).lower()


def _job(job: dict[str, Any]) -> dict[str, Any]:
    created = job.get("created_at")
    return {
        "id": _job_name(job),
        "state": _job_state(job),
        "submitted": f"{_ago(time.time() - created)} ago"
        if isinstance(created, int | float)
        else UNKNOWN,
    }
