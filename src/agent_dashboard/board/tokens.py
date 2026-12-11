"""An estimate of the tokens an agent's model read, for the size of a task card.

Runtimes report ``usage`` events ``{used, size}``: the context in use, not what a call cost.
Every model call re-reads its context, so the sum of the context sizes over all calls is about
what the models read. The same reading arrives two or three times per call (measured on live
data), and consecutive calls differ, so a reading counts only when it differs from the agent's
previous one. Two calls with exactly the same context are counted once, cache hits are not told
apart and output tokens are left out: this is an estimate of tokens read, never a bill.

Seeded from the ``transcript`` table once (one window query), then kept current from
``session.event`` events.
"""

from __future__ import annotations

from typing import Any

from agent_dashboard.store import Store


class TokenEstimate:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._totals: dict[str, int] = {}
        self._last: dict[str, int] = {}
        self._seeded = False

    def _seed(self) -> None:
        self._seeded = True
        for row in self.store.query(
            """
            SELECT agent, used, previous FROM (
                SELECT agent, seq, CAST(json_extract(data, '$.used') AS INTEGER) AS used,
                       LAG(CAST(json_extract(data, '$.used') AS INTEGER))
                           OVER (PARTITION BY agent ORDER BY seq) AS previous
                FROM transcript WHERE kind = 'usage'
            ) WHERE used IS NOT NULL ORDER BY seq
            """
        ):
            agent, used = row["agent"], int(row["used"])
            if row["previous"] is None or int(row["previous"]) != used:
                self._totals[agent] = self._totals.get(agent, 0) + used
            self._last[agent] = used

    def total(self, agent_id: str) -> int:
        if not self._seeded:
            self._seed()
        return self._totals.get(agent_id, 0)

    def note(self, agent_id: str, data: dict[str, Any]) -> bool:
        """Count one ``usage`` reading; True when it changed the agent's total."""
        if not self._seeded:
            self._seed()  # includes this reading, which is already stored
            return True
        used = data.get("used")
        if not isinstance(used, int) or isinstance(used, bool):
            return False
        if self._last.get(agent_id) == used:
            return False
        self._last[agent_id] = used
        self._totals[agent_id] = self._totals.get(agent_id, 0) + used
        return True

    def forget(self, agent_id: str) -> None:
        self._totals.pop(agent_id, None)
        self._last.pop(agent_id, None)
