"""Auto-compaction policy (PLAN.md R11, section 5; WP-F).

Rules:

* Runs only at a turn end (``after_turn``, called by the worker before it takes the next queue
  entry), never during a turn. A manual request during a turn is deferred to that turn's end.
* Never twice in a row without a turn between: after a compaction, auto-compaction waits for
  the next ``user_message`` (start of a turn) before it may fire again.
* A failed or hanging compaction is recorded and logged, and the queue carries on.
* Each compaction is recorded as transcript entries of kind ``compaction`` with one ``id``:
  ``scheduled`` (manual, deferred), ``started``, then ``done`` or ``failed``.

Context usage: the last ``usage`` event of the session, if one arrived since the last
compaction. Otherwise (a runtime that reports no usage, a usage report that is stale because it
predates the compaction, or after an app restart) usage is estimated from the size of the
transcript since the last successful compaction: characters / 4 tokens, against a context
window of 200 000 tokens. The estimate is marked ``estimated`` wherever it is shown.

Context cap: every agent, whether or not its own auto-compaction is enabled, is compacted at a
turn end once its reported context reaches ``Config.context_cap_tokens`` (200 000 by default).
Long contexts are re-read on every model call, so a large context costs tokens on each step.
The cap uses reported usage only: the transcript estimate can overshoot.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.events import Event
from agent_dashboard.services import Services
from agent_dashboard.store import new_id

log = logging.getLogger(__name__)

DEFAULT_CONTEXT_SIZE = 200_000
CHARS_PER_TOKEN = 4
COMPACT_TIMEOUT_S = 600.0
# Kinds whose stored size counts towards the estimate (the conversation the model sees).
COUNTED_KINDS = ("user_message", "agent_text", "agent_thought", "tool_call", "tool_update")


class ContextUsage(DomainModel):
    agent: str
    used: int
    size: int
    ratio: float
    estimated: bool
    enabled: bool
    threshold: float
    # Tokens at which the agent is compacted regardless of ``enabled`` (0: no cap).
    cap: int = 0
    last_compaction: dict[str, Any] | None = None
    scheduled: bool = False


class CompactionPolicy:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.timeout_s = COMPACT_TIMEOUT_S
        config = getattr(services, "config", None)
        self.cap_tokens = max(0, int(getattr(config, "context_cap_tokens", 0) or 0))
        # Latest usage reported since the last compaction, per agent.
        self._fresh_usage: dict[str, dict[str, Any]] = {}
        # Agents compacted since their last turn started.
        self._compacted_since_turn: set[str] = set()
        # Agent id -> marker id of a deferred manual request.
        self._deferred: dict[str, str] = {}
        services.bus.subscribe("session.event", self._on_event)

    # ------------------------------------------------------------------ inputs

    def _on_event(self, event: Event) -> None:
        entry = event.data or {}
        agent_id = entry.get("agent")
        if not agent_id:
            return
        kind = entry.get("kind")
        if kind == "usage":
            self._fresh_usage[agent_id] = entry.get("data") or {}
        elif kind == "user_message":
            self._compacted_since_turn.discard(agent_id)

    def _last_compaction(self, agent_id: str) -> dict[str, Any] | None:
        row = self.services.store.query_one(
            "SELECT seq, ts, data FROM transcript WHERE agent=? AND kind='compaction' "
            "AND json_extract(data, '$.status') IN ('done', 'failed') ORDER BY seq DESC LIMIT 1",
            [agent_id],
        )
        if row is None:
            return None
        return {"seq": row["seq"], "ts": row["ts"], **json.loads(row["data"])}

    def _estimate(self, agent_id: str) -> int:
        done = self.services.store.query_one(
            "SELECT MAX(seq) AS seq FROM transcript WHERE agent=? AND kind='compaction' "
            "AND json_extract(data, '$.status')='done'",
            [agent_id],
        )
        after = (done["seq"] if done else None) or 0
        marks = ",".join("?" for _ in COUNTED_KINDS)
        row = self.services.store.query_one(
            f"SELECT COALESCE(SUM(LENGTH(data)), 0) AS chars FROM transcript "
            f"WHERE agent=? AND seq>? AND kind IN ({marks})",
            [agent_id, after, *COUNTED_KINDS],
        )
        return int(row["chars"] if row else 0) // CHARS_PER_TOKEN

    def context(self, agent_id: str) -> ContextUsage:
        agent = self.services.graph.get_agent(agent_id)
        settings = agent.options.autocompact
        usage = self._fresh_usage.get(agent_id)
        if usage and isinstance(usage.get("used"), int | float) and usage.get("size"):
            used, size, estimated = int(usage["used"]), int(usage["size"]), False
        else:
            used, size, estimated = self._estimate(agent_id), DEFAULT_CONTEXT_SIZE, True
        return ContextUsage(
            agent=agent_id,
            used=used,
            size=size,
            ratio=used / size if size else 0.0,
            estimated=estimated,
            enabled=settings.enabled,
            threshold=settings.threshold,
            cap=self.cap_tokens,
            last_compaction=self._last_compaction(agent_id),
            scheduled=agent_id in self._deferred,
        )

    # ------------------------------------------------------------------ actions

    def _mark(self, agent_id: str, marker: str, **data: Any) -> None:
        sessions = self.services.sessions
        session = sessions.session(agent_id)
        sessions.record(
            agent_id,
            session.session_id if session else None,
            SessionEvent(kind="compaction", data={"id": marker, **data}),
        )

    async def compact(self, agent_id: str, trigger: str) -> None:
        """Compact now, or at the end of the running turn if one runs."""
        if self.services.sessions.turn_running(agent_id):
            if agent_id not in self._deferred:
                marker = new_id()
                self._deferred[agent_id] = marker
                self._mark(agent_id, marker, trigger=trigger, status="scheduled")
            return
        await self._run(agent_id, trigger, self._deferred.pop(agent_id, None))

    async def after_turn(self, agent_id: str) -> bool:
        """Called at every turn end, before the next queue entry is taken."""
        marker = self._deferred.pop(agent_id, None)
        if marker is not None:
            return await self._run(agent_id, "manual", marker)
        if agent_id in self._compacted_since_turn:
            return False
        context = self.context(agent_id)
        if not (self._over_threshold(context) or self._over_cap(context)):
            return False
        return await self._run(agent_id, "auto", None, context)

    async def _run(
        self,
        agent_id: str,
        trigger: str,
        marker: str | None,
        before: ContextUsage | None = None,
    ) -> bool:
        marker = marker or new_id()
        before = before or self.context(agent_id)
        summary = {"used": before.used, "size": before.size, "estimated": before.estimated}
        self._mark(agent_id, marker, trigger=trigger, status="started", before=summary)
        # Counted as compacted even on failure: a failing compaction is not retried every turn
        # end without a turn between.
        self._compacted_since_turn.add(agent_id)
        self._fresh_usage.pop(agent_id, None)
        try:
            await asyncio.wait_for(self.services.sessions.compact_now(agent_id), self.timeout_s)
        except Exception as exc:
            message = "timed out" if isinstance(exc, TimeoutError) else str(exc) or repr(exc)
            log.warning("compaction of %s failed: %s", agent_id, message)
            self._mark(
                agent_id, marker, trigger=trigger, status="failed", before=summary, error=message
            )
            return False
        # Let the reader publish a usage event the runtime may have emitted while compacting.
        for _ in range(5):
            await asyncio.sleep(0)
        after = self._fresh_usage.get(agent_id)
        self._mark(
            agent_id,
            marker,
            trigger=trigger,
            status="done",
            before=summary,
            after={"used": after.get("used"), "size": after.get("size")} if after else None,
        )
        return True

    @staticmethod
    def _over_threshold(context: ContextUsage) -> bool:
        return context.enabled and context.ratio >= context.threshold

    @staticmethod
    def _over_cap(context: ContextUsage) -> bool:
        return context.cap > 0 and not context.estimated and context.used >= context.cap

    def forget(self, agent_id: str) -> None:
        """Drop in-memory state of an agent whose session closed."""
        self._deferred.pop(agent_id, None)
        self._fresh_usage.pop(agent_id, None)
        self._compacted_since_turn.discard(agent_id)
