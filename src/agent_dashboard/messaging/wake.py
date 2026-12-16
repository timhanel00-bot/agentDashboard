"""Wake timer (PLAN.md 4.5).

``tick()`` enqueues ``options.wake_prompt`` (source ``wake``) for every running agent whose
``wake_interval_s`` has elapsed since its last turn ended (or since the timer first saw it
running), and only while the agent is idle: a wake never interrupts a turn. Since an idle agent
has an empty queue, wakes never stack. A check in ``services.extras["wake_skip"]``
(``fn(agent) -> bool``) that says there is nothing to do skips the wake until the next interval.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_WAKE_PROMPT = (
    "[wake] Your wake timer fired. Check your inbox (`anet inbox --unread`) and your ongoing "
    "work, do what is due, then end your turn."
)


def _parse(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class WakeScheduler:
    def __init__(self, services: Any, clock: Callable[[], float] = time.time) -> None:
        self.services = services
        self.clock = clock
        # agent -> clock time the scheduler last counted from (first seen running or last wake)
        self._since: dict[str, float] = {}

    def tick(self) -> list[str]:
        """Enqueue due wakes; returns the agent ids woken."""
        sessions = self.services.sessions
        now = self.clock()
        woken: list[str] = []
        agents = self.services.graph.agents()
        # Forget deleted agents.
        for gone in set(self._since) - {a.id for a in agents}:
            del self._since[gone]
        for agent in agents:
            interval = agent.options.wake_interval_s
            if interval <= 0 or not sessions.is_running(agent.id):
                self._since.pop(agent.id, None)
                continue
            since = self._since.setdefault(agent.id, now)
            last_end = _parse(sessions.last_turn_end(agent.id))
            if last_end is not None:
                since = max(since, last_end)
            if now - since < interval or not sessions.is_idle(agent.id):
                continue
            if any(e.source == "wake" for e in sessions.queue(agent.id)):
                continue
            if any(skip(agent) for skip in self.services.extras.get("wake_skip", ())):
                self._since[agent.id] = now
                continue
            try:
                sessions.enqueue(agent.id, agent.options.wake_prompt or DEFAULT_WAKE_PROMPT, "wake")
            except Exception as exc:
                log.info("wake of %s failed: %s", agent.id, exc)
                continue
            self._since[agent.id] = now
            woken.append(agent.id)
        return woken
