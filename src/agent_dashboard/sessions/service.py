"""SessionService: one live session per running agent (PLAN.md section 5).

Per running agent there is a ``_Run`` with a prompt queue, a worker task that feeds the queue
into ``session.prompt`` one turn at a time, and a reader task that persists every session event
to the ``transcript`` table and publishes it as ``session.event`` (data: ``TranscriptEntry``).
Queue changes publish ``session.queue`` ``{agent, queue}``.

Extension points (append to the lists from your package's ``register(services)``):

* ``instruction_providers``: ``fn(agent) -> str | None`` (may be async). Sections appended to the
  agent's role instructions on every start (network instructions, skill index, ...).
* ``on_started`` / ``on_stopped``: ``async fn(agent)`` after a session opened / after a stop.
* ``on_turn_end``: ``async fn(agent_id)`` after each turn, before the next queue entry.
* ``on_turn_result``: ``async fn(agent_id, error)`` after that, "" for a turn without an error.
* ``on_permission_request``: ``async fn(agent_id, request)``; WP-F decides policy and UX.
* ``on_session_died``: ``async fn(agent_id, message)`` when the agent process ended by itself
  (``AgentSession.alive`` turned false). The agent is then in ``error``, its queue is kept
  (including the entry whose turn the death interrupted) and nothing more is taken from it
  until the agent is restarted; a restart carries the kept queue over to the new session.
* ``compaction`` (WP-F, a single object, not a list): when set, ``compact`` and
  ``maybe_autocompact`` delegate to its ``compact(agent_id, trigger)`` / ``after_turn(agent_id)``.
* ``subagents`` (WP-H, a single object): when set, ``subagent_*`` session events go to its
  ``handle(agent_id, session_id, event)`` instead of the agent's transcript, and
  ``parent_detached(agent_id)`` is called when the agent's session ends (PLAN.md 11.4).

Answered permission requests are recorded as ``permission_response`` ``{id, choice}``; requests
still pending when their turn ends are recorded the same way with ``choice: null``.

Derived state: ``waiting`` while a permission request is pending, ``working`` during a turn,
otherwise the last ``anet status`` report if it was ``working``/``waiting``/``blocked`` (cleared
when the next turn starts), otherwise ``idle``.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.graph import LIVE_STATES, AgentNode, AgentState
from agent_dashboard.domain.sessions import (
    PromptSource,
    QueueEntry,
    SessionEvent,
    TranscriptEntry,
)
from agent_dashboard.events import EventBus, now_iso
from agent_dashboard.graph.service import GraphService
from agent_dashboard.runtime import (
    AgentSession,
    RuntimeFailure,
    RuntimeRegistry,
    RuntimeStatus,
    UnknownRuntime,
)
from agent_dashboard.runtime.base import missing_options
from agent_dashboard.store import Store, dumps, new_id

log = logging.getLogger(__name__)

InstructionProvider = Callable[[AgentNode], "str | None | Awaitable[str | None]"]
AgentHook = Callable[[AgentNode], Awaitable[None]]
TurnEndHook = Callable[[str], Awaitable[None]]
DiedHook = Callable[[str, str], Awaitable[None]]
PermissionHook = Callable[[str, dict[str, Any]], Awaitable[None]]


# Prompts that may run a slash command of the agent's CLI: the user's own (chat, task briefs)
# and the wake prompt the user wrote.
COMMAND_SOURCES = {"user", "wake"}


def cli_text(entry: QueueEntry) -> str:
    """What the CLI is sent for ``entry``. A message or system note that starts with ``/``
    gets its source in front, so it never runs a command of the CLI."""
    if entry.source in COMMAND_SOURCES or not entry.text.lstrip().startswith("/"):
        return entry.text
    return f"[{entry.source}] {entry.text}"


class Compaction(Protocol):
    """Compaction policy (WP-F, ``sessions/chat``)."""

    async def compact(self, agent_id: str, trigger: str) -> None: ...

    async def after_turn(self, agent_id: str) -> bool: ...


REPORTABLE = {"working", "waiting", "blocked"}


class SubagentSink(Protocol):
    """Subagent tracking (WP-H, ``sessions/subagents``)."""

    def handle(self, agent_id: str, session_id: str | None, event: SessionEvent) -> None: ...

    def parent_detached(self, agent_id: str) -> None: ...


class SessionError(Exception):
    """Operation not possible in the agent's current state; the API maps it to HTTP 409."""


class AgentStatus(DomainModel):
    agent: str
    state: AgentState
    runtime: RuntimeStatus | None = None
    session_id: str | None = None
    turn_running: bool = False
    current: QueueEntry | None = None
    queue: list[QueueEntry] = []
    last_turn_end: str | None = None
    usage: dict[str, Any] | None = None
    pending_permissions: list[dict[str, Any]] = []
    reported: dict[str, str] | None = None


class _Run:
    def __init__(self, agent_id: str, session: AgentSession) -> None:
        self.agent_id = agent_id
        self.session = session
        self.queue: list[QueueEntry] = []
        self.has_work = asyncio.Event()
        self.turn_running = False
        self.settling = False
        self.current: QueueEntry | None = None
        self.turn_done: asyncio.Future[None] | None = None
        self.pending_permissions: dict[str, dict[str, Any]] = {}
        self.compacting = asyncio.Lock()
        self.reported: dict[str, str] | None = None
        self.last_turn_end: str | None = None
        self.usage: dict[str, Any] | None = None
        self.worker: asyncio.Task | None = None
        self.reader: asyncio.Task | None = None
        self.monitor: asyncio.Task | None = None
        # Set when the agent process ended by itself; the queue is kept, nothing is taken.
        self.dead = False


class SessionService:
    def __init__(
        self, store: Store, bus: EventBus, graph: GraphService, runtimes: RuntimeRegistry
    ) -> None:
        self.store = store
        self.bus = bus
        self.graph = graph
        self.runtimes = runtimes
        self.instruction_providers: list[InstructionProvider] = []
        # After the runtime started, before the session opens; a failure fails the start.
        self.before_session: list[AgentHook] = []
        self.on_started: list[AgentHook] = []
        self.on_stopped: list[AgentHook] = []
        self.on_turn_end: list[TurnEndHook] = []
        self.on_permission_request: list[PermissionHook] = []
        self.on_session_died: list[DiedHook] = []
        # ``async fn(agent_id, message)`` after a turn: the error it ended with, "" without one.
        self.on_turn_result: list[DiedHook] = []
        # ``async fn(agent_id, message)`` after a start failed (the agent is in ``error``).
        self.on_start_failed: list[DiedHook] = []
        # ``fn(entry)`` after a prompt was queued (the fan-out policy reads the user's prompts).
        self.on_enqueue: list[Callable[[QueueEntry], None]] = []
        self.compaction: Compaction | None = None
        self.subagents: SubagentSink | None = None
        self._runs: dict[str, _Run] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Queues of agents whose process died, kept for the next start.
        self._kept: dict[str, list[QueueEntry]] = {}
        # Projects whose agents must not start now, with the reason (a restore replaces them).
        self.held_projects: dict[str, str] = {}
        # The projects service (set by ``build_services``): binds a project to its runtime
        # (terok: provisions its terok project) before the first agent there starts.
        self.projects: Any = None

    # ------------------------------------------------------------------ lifecycle

    def _lock(self, agent_id: str) -> asyncio.Lock:
        return self._locks.setdefault(agent_id, asyncio.Lock())

    def is_running(self, agent_id: str) -> bool:
        return agent_id in self._runs

    def session(self, agent_id: str) -> AgentSession | None:
        run = self._runs.get(agent_id)
        return run.session if run else None

    async def build_instructions(self, agent: AgentNode) -> str:
        sections = [agent.role_instructions.strip()]
        for provider in self.instruction_providers:
            try:
                result = provider(agent)
                if inspect.isawaitable(result):
                    result = await result
            except Exception:
                log.exception("instruction provider failed for %s", agent.id)
                continue
            if result:
                sections.append(result.strip())
        return "\n\n".join(s for s in sections if s) + "\n"

    async def reinstall_instructions(self, agent_id: str) -> None:
        """Rebuild and install instructions for a running agent (e.g. after a skill change)."""
        agent = self.graph.get_agent(agent_id)
        runtime = self.runtimes.get(agent.runtime)
        await runtime.install_instructions(agent, await self.build_instructions(agent))

    async def start_agent(self, agent_id: str) -> AgentNode:
        async with self._lock(agent_id):
            agent = self.graph.get_agent(agent_id)
            if agent_id in self._runs:
                return agent
            if agent.project in self.held_projects:
                raise SessionError(self.held_projects[agent.project])
            try:
                runtime = self.runtimes.get(agent.runtime)
            except UnknownRuntime:
                raise SessionError(f"runtime {agent.runtime!r} is not registered") from None
            missing = missing_options(runtime.describe(), agent.runtime_options)
            if missing:
                names = ", ".join(title for _, title in missing)
                raise SessionError(
                    f"choose the {names} for this agent first: in the inspector, Settings tab, "
                    f"under Runtime ({agent.runtime})"
                )
            self.graph.set_agent_state(agent_id, "starting")
            try:
                if not agent.runtime_ref and self.projects is not None and agent.project:

                    def progress(line: str, agent_id: str = agent_id) -> None:
                        self.bus.publish(
                            "runtime.progress",
                            {"agent": agent_id, "runtime": agent.runtime, "text": line},
                        )

                    await self.projects.ensure_bound(agent.project, agent.runtime, progress)
                if not agent.runtime_ref:
                    agent = self.graph.update_agent(
                        agent_id, runtime_ref=await runtime.create(agent)
                    )
                await runtime.start(agent)
                await runtime.install_instructions(agent, await self.build_instructions(agent))
                for prepare in list(self.before_session):
                    await prepare(agent)
                session = await runtime.open_session(agent, resume=self._resume_id(agent))
            except Exception as exc:
                log.exception("starting %s failed", agent_id)
                message = f"start failed: {exc}"
                self.graph.update_agent(agent_id, state="error", error=message)
                self.record(agent_id, None, SessionEvent(kind="error", data={"message": str(exc)}))
                for hook in list(self.on_start_failed):
                    try:
                        await hook(agent_id, message)
                    except Exception:
                        log.exception("start-failed hook %r failed", hook)
                raise SessionError(message) from exc
            if self.graph.get_agent(agent_id).error:
                self.graph.update_agent(agent_id, error=None)
            return await self._attach(agent, session)

    @staticmethod
    def _resume_id(agent: AgentNode) -> str | None:
        return agent.session_id if agent.session_cli in (None, agent.agent_cli) else None

    async def _attach(self, launched: AgentNode, session: AgentSession) -> AgentNode:
        agent_id = launched.id
        self.graph.update_agent(
            agent_id, session_id=session.session_id, session_cli=launched.agent_cli
        )
        run = _Run(agent_id, session)
        run.queue = self._kept.pop(agent_id, [])
        if run.queue:
            run.has_work.set()
            self._publish_queue(agent_id, run.queue)
        self._runs[agent_id] = run
        run.reader = asyncio.create_task(self._read(run), name=f"session-reader-{agent_id}")
        run.worker = asyncio.create_task(self._work(run), name=f"session-worker-{agent_id}")
        run.monitor = asyncio.create_task(self._watch(run), name=f"session-monitor-{agent_id}")
        self._refresh_state(agent_id)
        agent = self.graph.get_agent(agent_id)
        await self._run_hooks(self.on_started, agent)
        return agent

    async def switch_provider(self, agent_id: str) -> AgentNode:
        async with self._lock(agent_id):
            agent = self.graph.get_agent(agent_id)
            run = self._runs.get(agent_id)
            if run is None or run.dead or not self.is_idle(agent_id) or run.compacting.locked():
                raise SessionError(
                    "Switch providers when the running agent is idle and its queue is empty."
                )
            if agent.session_cli == agent.agent_cli:
                return agent
            runtime = self.runtimes.get(agent.runtime)
            try:
                session = await runtime.open_session(agent, resume=None)
            except RuntimeFailure as exc:
                raise SessionError(f"Could not start {agent.agent_cli}: {exc}") from exc
            current = self.graph.get_agent(agent_id)
            if (
                self._runs.get(agent_id) is not run
                or run.dead
                or not self.is_idle(agent_id)
                or run.compacting.locked()
                or (current.agent_cli, current.model, current.effort)
                != (agent.agent_cli, agent.model, agent.effort)
            ):
                await session.close()
                raise SessionError(
                    "The agent changed while opening the provider. Try switching again."
                )
            await self._detach(agent_id)
            await self._run_hooks(self.on_stopped, current)
            return await self._attach(agent, session)

    async def _detach(self, agent_id: str) -> _Run | None:
        run = self._runs.pop(agent_id, None)
        if run is None:
            return None
        if run.monitor:
            run.monitor.cancel()
        if run.worker:
            run.worker.cancel()
        if run.dead:
            # Keep what the dead session never processed for the next start.
            self._kept[agent_id] = list(run.queue)
        try:
            await run.session.close()
        except Exception:
            log.exception("closing session of %s failed", agent_id)
        if run.reader:
            try:
                await asyncio.wait_for(run.reader, timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                run.reader.cancel()
        if self.subagents is not None:
            try:
                self.subagents.parent_detached(agent_id)
            except Exception:
                log.exception("ending the subagents of %s failed", agent_id)
        if run.worker:
            await asyncio.gather(run.worker, return_exceptions=True)
        return run

    async def stop_agent(self, agent_id: str) -> AgentNode:
        async with self._lock(agent_id):
            agent = self.graph.get_agent(agent_id)
            await self._detach(agent_id)
            try:
                await self.runtimes.get(agent.runtime).stop(agent)
            except UnknownRuntime:
                pass
            self.graph.set_agent_state(agent_id, "stopped")
            self._publish_queue(agent_id, self._kept.get(agent_id, []))
            await self._run_hooks(self.on_stopped, self.graph.get_agent(agent_id))
            return self.graph.get_agent(agent_id)

    async def restart_agent(self, agent_id: str) -> AgentNode:
        await self.stop_agent(agent_id)
        return await self.start_agent(agent_id)

    async def dispose_agent(self, agent_id: str) -> None:
        """Stop and delete the runtime side of an agent (its container and everything in it),
        then its transcript, subagents and attention items; called before the node is deleted.

        A runtime delete that leaves something behind raises ``RuntimeFailure``: the caller
        keeps the node, so deleting it again retries instead of leaving an orphan forever."""
        agent = self.graph.get_agent(agent_id)
        await self._detach(agent_id)
        self._kept.pop(agent_id, None)
        try:
            runtime = self.runtimes.get(agent.runtime)
        except UnknownRuntime:
            runtime = None
        if runtime is not None and agent.runtime_ref:
            try:
                await runtime.stop(agent)
            except Exception:  # noqa: BLE001 - delete below removes it anyway
                log.warning("stopping %s before its delete failed", agent_id, exc_info=True)
            try:
                await runtime.delete(agent)
            except RuntimeFailure:
                raise
            except Exception as exc:
                log.exception("runtime cleanup of %s failed", agent_id)
                raise RuntimeFailure(
                    f"Deleting the container of {agent.name} failed: {exc}. Delete it again to "
                    "retry."
                ) from exc
        self.purge_records(agent_id)

    def purge_records(self, agent_id: str) -> None:
        """Remove what the database keeps only for this agent."""
        with self.store.tx():
            subs = self.store.query("SELECT id FROM subagents WHERE agent=?", [agent_id])
            for node_id in [agent_id, *(r["id"] for r in subs)]:
                self.store.execute("DELETE FROM transcript WHERE agent=?", [node_id])
            self.store.execute("DELETE FROM subagents WHERE agent=?", [agent_id])
            self.store.execute("DELETE FROM attention WHERE agent=?", [agent_id])
            self.store.execute("DELETE FROM outbox_seen WHERE agent=?", [agent_id])

    async def resume_all(self) -> None:
        """After an app restart: re-attach agents whose runtime runs, mark the rest stopped."""
        for agent in self.graph.agents():
            if agent.state not in LIVE_STATES or agent.id in self._runs:
                continue
            try:
                runtime = self.runtimes.get(agent.runtime)
                status = await runtime.status(agent)
                if status.state == "running":
                    session = await runtime.open_session(agent, resume=self._resume_id(agent))
                    await self._attach(agent, session)
                    continue
            except Exception:
                log.exception("resuming %s failed", agent.id)
            self.graph.set_agent_state(agent.id, "stopped")

    async def shutdown(self) -> None:
        """Close sessions without stopping runtimes; agents keep running for the next start."""
        for agent_id in list(self._runs):
            await self._detach(agent_id)

    # ------------------------------------------------------------------ prompts

    def enqueue(
        self, agent_id: str, text: str, source: PromptSource = "user", *, front: bool = False
    ) -> QueueEntry:
        """Queue a prompt. The user's go before agents' and system prompts; ``front`` puts it
        before everything (a command, ``command``)."""
        run = self._runs.get(agent_id)
        if run is None:
            self.graph.get_agent(agent_id)  # 404 for unknown agents
            raise SessionError("agent is not running")
        if source == "user":
            agent = self.graph.get_agent(agent_id)
            if agent.session_cli != agent.agent_cli:
                raise SessionError(
                    "Apply the pending provider switch in agent settings before sending chat."
                )
        entry = QueueEntry(
            id=new_id(), agent=agent_id, text=text, source=source, created_at=now_iso()
        )
        if front:
            run.queue.insert(0, entry)
        elif source == "user":
            index = next((i for i, e in enumerate(run.queue) if e.source != "user"), len(run.queue))
            run.queue.insert(index, entry)
        else:
            run.queue.append(entry)
        run.has_work.set()
        self._publish_queue(agent_id, run.queue)
        for hook in list(self.on_enqueue):
            try:
                hook(entry)
            except Exception:
                log.exception("enqueue hook failed for %s", agent_id)
        return entry

    def queue(self, agent_id: str) -> list[QueueEntry]:
        run = self._runs.get(agent_id)
        return list(run.queue) if run else list(self._kept.get(agent_id, []))

    def remove_queued(self, agent_id: str, entry_id: str) -> bool:
        run = self._runs.get(agent_id)
        if run is None:
            return False
        before = len(run.queue)
        run.queue = [e for e in run.queue if e.id != entry_id]
        self._publish_queue(agent_id, run.queue)
        return len(run.queue) != before

    def is_idle(self, agent_id: str) -> bool:
        run = self._runs.get(agent_id)
        return bool(
            run
            and not run.turn_running
            and not run.settling
            and not run.queue
            and not run.pending_permissions
        )

    def last_turn_end(self, agent_id: str) -> str | None:
        run = self._runs.get(agent_id)
        return run.last_turn_end if run else None

    async def cancel(self, agent_id: str) -> None:
        run = self._require(agent_id)
        await run.session.cancel()

    async def command(self, agent_id: str, text: str, source: PromptSource = "user") -> QueueEntry:
        """Stop what the agent does and make ``text`` its next prompt: queued first, then the
        running turn is cancelled (the rest of the queue waits behind it)."""
        entry = self.enqueue(agent_id, text, source, front=True)
        run = self._runs.get(agent_id)
        if run is not None and run.turn_running:
            try:
                await run.session.cancel()
            except Exception:  # noqa: BLE001 - the command still runs once the turn ends
                log.exception("cancelling the turn of %s for a command failed", agent_id)
        return entry

    async def respond_permission(self, agent_id: str, request_id: str, choice: str) -> None:
        run = self._require(agent_id)
        if request_id not in run.pending_permissions:
            raise SessionError(f"no pending permission request {request_id}")
        await run.session.respond_permission(request_id, choice)
        run.pending_permissions.pop(request_id, None)
        self.record(
            agent_id,
            run.session.session_id,
            SessionEvent(kind="permission_response", data={"id": request_id, "choice": choice}),
        )
        self._refresh_state(agent_id)

    async def compact(self, agent_id: str) -> None:
        """Compact the session (manual), through the WP-F policy when one is installed."""
        if self.compaction is not None:
            self._require(agent_id)
            await self.compaction.compact(agent_id, "manual")
            return
        await self.compact_now(agent_id)

    async def compact_now(self, agent_id: str) -> None:
        """Run ``session.compact()`` right away. Refused during a turn."""
        run = self._require(agent_id)
        async with run.compacting:
            if run.turn_running:
                raise SessionError("cannot compact during a turn")
            try:
                await run.session.compact()
            finally:
                # A runtime without native compaction seeds a new session (PLAN.md 9.6): the
                # stored id must follow, or the next start resumes the old, full session.
                self._store_session_id(agent_id, run.session.session_id)

    def _store_session_id(self, agent_id: str, session_id: str | None) -> None:
        if not session_id or agent_id not in self.graph.load().nodes:
            return
        if self.graph.get_agent(agent_id).session_id != session_id:
            self.graph.update_agent(agent_id, session_id=session_id)

    async def maybe_autocompact(self, agent_id: str) -> bool:
        """WP-F HOOK: auto-compaction (PLAN.md R11, section 5).

        Called at every turn end, before the next queue entry is taken. Compare
        ``self.usage(agent_id)`` with the agent's ``options.autocompact`` and call
        ``self.compact(agent_id)`` when the threshold is passed. Returns True when it compacted.
        The core leaves this off; WP-F installs ``self.compaction``.
        """
        if self.compaction is None:
            return False
        return await self.compaction.after_turn(agent_id)

    def turn_running(self, agent_id: str) -> bool:
        run = self._runs.get(agent_id)
        return bool(run and run.turn_running)

    def pending_permissions(self, agent_id: str) -> list[dict[str, Any]]:
        run = self._runs.get(agent_id)
        return list(run.pending_permissions.values()) if run else []

    def usage(self, agent_id: str) -> dict[str, Any] | None:
        run = self._runs.get(agent_id)
        return run.usage if run else None

    def report_status(self, agent_id: str, status: str, text: str = "") -> None:
        """Record an ``anet status`` report (called by messaging, WP-C)."""
        run = self._runs.get(agent_id)
        if run is None:
            return
        run.reported = None if status == "idle" else {"status": status, "text": text}
        self._refresh_state(agent_id)

    def _require(self, agent_id: str) -> _Run:
        run = self._runs.get(agent_id)
        if run is None:
            self.graph.get_agent(agent_id)
            raise SessionError("agent is not running")
        return run

    async def status(self, agent_id: str) -> AgentStatus:
        agent = self.graph.get_agent(agent_id)
        runtime_status: RuntimeStatus | None = None
        try:
            runtime_status = await self.runtimes.get(agent.runtime).status(agent)
        except UnknownRuntime:
            runtime_status = RuntimeStatus(state="unknown", detail="runtime not registered")
        except Exception as exc:
            runtime_status = RuntimeStatus(state="error", detail=str(exc))
        run = self._runs.get(agent_id)
        if run is None:
            return AgentStatus(
                agent=agent_id,
                state=agent.state,
                runtime=runtime_status,
                session_id=agent.session_id,
            )
        return AgentStatus(
            agent=agent_id,
            state=agent.state,
            runtime=runtime_status,
            session_id=run.session.session_id,
            turn_running=run.turn_running,
            current=run.current,
            queue=list(run.queue),
            last_turn_end=run.last_turn_end,
            usage=run.usage,
            pending_permissions=list(run.pending_permissions.values()),
            reported=run.reported,
        )

    # ------------------------------------------------------------------ transcript

    def record(self, agent_id: str, session_id: str | None, event: SessionEvent) -> TranscriptEntry:
        """Persist one event and publish it as ``session.event``."""
        ts = now_iso()
        cursor = self.store.execute(
            "INSERT INTO transcript(agent, session_id, ts, kind, data) VALUES(?,?,?,?,?)",
            [agent_id, session_id, ts, event.kind, dumps(event.data)],
        )
        entry = TranscriptEntry(
            seq=cursor.lastrowid or 0,
            agent=agent_id,
            session_id=session_id,
            ts=ts,
            kind=event.kind,
            data=event.data,
        )
        self.bus.publish("session.event", entry)
        return entry

    def transcript(self, agent_id: str, after: int = 0, limit: int = 500) -> list[TranscriptEntry]:
        rows = self.store.query(
            "SELECT * FROM transcript WHERE agent=? AND seq>? ORDER BY seq LIMIT ?",
            [agent_id, after, limit],
        )
        return [
            TranscriptEntry(
                seq=r["seq"],
                agent=r["agent"],
                session_id=r["session_id"],
                ts=r["ts"],
                kind=r["kind"],
                data=json.loads(r["data"]),
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ internals

    def _publish_queue(self, agent_id: str, queue: list[QueueEntry]) -> None:
        self.bus.publish(
            "session.queue",
            {"agent": agent_id, "queue": [e.model_dump(mode="json") for e in queue]},
        )

    def _derive_state(self, run: _Run) -> str:
        if run.dead:
            return "error"
        if run.pending_permissions:
            return "waiting"
        if run.turn_running:
            return "working"
        if run.reported and run.reported["status"] in REPORTABLE:
            return run.reported["status"]
        return "idle"

    def _refresh_state(self, agent_id: str) -> None:
        run = self._runs.get(agent_id)
        if run is not None:
            try:
                self.graph.set_agent_state(agent_id, self._derive_state(run))
            except Exception:
                log.exception("updating state of %s failed", agent_id)

    async def _run_hooks(self, hooks: list, *args: Any) -> None:
        for hook in list(hooks):
            try:
                await hook(*args)
            except Exception:
                log.exception("session hook %r failed", hook)

    async def _read(self, run: _Run) -> None:
        try:
            async for event in run.session.events():
                if event.kind.startswith("subagent_") and self.subagents is not None:
                    # Not the agent's own activity: the subagent service keeps it apart.
                    try:
                        self.subagents.handle(run.agent_id, run.session.session_id, event)
                    except Exception:
                        log.exception("subagent event of %s failed", run.agent_id)
                    continue
                if event.kind == "permission_request":
                    run.pending_permissions[str(event.data.get("id"))] = event.data
                elif event.kind == "permission_response":
                    run.pending_permissions.pop(str(event.data.get("id")), None)
                elif event.kind == "usage":
                    run.usage = event.data
                self.record(run.agent_id, run.session.session_id, event)
                if event.kind == "permission_request":
                    self._refresh_state(run.agent_id)
                    for hook in list(self.on_permission_request):
                        asyncio.create_task(hook(run.agent_id, event.data))
                elif event.kind == "permission_response":
                    self._refresh_state(run.agent_id)
                if event.kind == "turn_end" and run.turn_done and not run.turn_done.done():
                    run.turn_done.set_result(None)
        except Exception:
            log.exception("session reader of %s failed", run.agent_id)
        finally:
            if run.turn_done and not run.turn_done.done():
                run.turn_done.set_result(None)

    async def _watch(self, run: _Run) -> None:
        """Notice an agent process that ends by itself, also while the agent is idle."""
        await run.session.wait_exit()
        await self._died(run, "the agent process exited")

    async def _died(self, run: _Run, reason: str) -> None:
        if run.dead:
            return
        run.dead = True
        log.warning("agent %s died: %s", run.agent_id, reason)
        message = f"{reason}; its queue is kept. Restart the agent to continue."
        if run.agent_id in self.graph.load().nodes:
            self.graph.update_agent(run.agent_id, error=message)
        self.record(
            run.agent_id,
            run.session.session_id,
            SessionEvent(kind="error", data={"message": message}),
        )
        self._refresh_state(run.agent_id)
        for hook in list(self.on_session_died):
            try:
                await hook(run.agent_id, message)
            except Exception:
                log.exception("session-died hook %r failed", hook)

    async def _work(self, run: _Run) -> None:
        while True:
            await run.has_work.wait()
            if run.dead:
                return
            async with run.compacting:  # a running compaction finishes before the next turn
                if not run.queue:
                    run.has_work.clear()
                    continue
                entry = run.queue.pop(0)
                run.turn_running = True
            self._publish_queue(run.agent_id, run.queue)
            run.current = entry
            run.reported = None
            run.turn_done = asyncio.get_running_loop().create_future()
            self._refresh_state(run.agent_id)
            run.session.emit(
                SessionEvent(
                    kind="user_message",
                    data={"text": entry.text, "source": entry.source, "entry": entry.id},
                )
            )
            failure = ""
            try:
                stop_reason = await run.session.prompt(cli_text(entry))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("turn of %s failed: %s", run.agent_id, exc)
                run.session.emit(SessionEvent(kind="error", data={"message": str(exc)}))
                stop_reason, failure = "error", str(exc) or "the turn failed"
            died = not run.session.alive
            run.session.emit(SessionEvent(kind="turn_end", data={"stop_reason": stop_reason}))
            await run.turn_done
            if died:
                # The entry was never answered: back to the front of the kept queue.
                run.queue.insert(0, entry)
                run.turn_running = False
                run.current = None
                self._publish_queue(run.agent_id, run.queue)
                await self._died(run, f"the agent process exited during a turn ({stop_reason})")
                return
            for request_id in list(run.pending_permissions):
                # The turn ended (cancelled, failed) while the request waited: it is void now.
                run.pending_permissions.pop(request_id)
                self.record(
                    run.agent_id,
                    run.session.session_id,
                    SessionEvent(
                        kind="permission_response", data={"id": request_id, "choice": None}
                    ),
                )
            run.turn_running = False
            run.current = None
            run.last_turn_end = now_iso()
            run.settling = True  # not idle until auto-compaction and turn-end hooks are done
            try:
                try:
                    await self.maybe_autocompact(run.agent_id)
                except Exception:
                    log.exception("auto-compaction of %s failed", run.agent_id)
                await self._run_hooks(self.on_turn_end, run.agent_id)
                await self._run_hooks(self.on_turn_result, run.agent_id, failure)
            finally:
                run.settling = False
            self._refresh_state(run.agent_id)
