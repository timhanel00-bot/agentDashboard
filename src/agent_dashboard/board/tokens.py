"""Estimates of the tokens an agent's model read, for the size and metrics of a task card.

Runtimes report ``usage`` events ``{used, size}``: the context in use, not what a call cost.
Every model call re-reads its context, so the sum of the context sizes over all calls is about
what the models read (``read``). The same reading arrives two or three times per call (measured
on live data), and consecutive calls differ, so a reading counts only when it differs from the
agent's previous one; the number of counted readings is about the number of model calls
(``calls``). What entered the context for the first time (``new``) is the first reading of each
session plus every growth between consecutive readings; a drop (a compaction) adds nothing. Two
calls with exactly the same context are counted once, cache hits are not told apart and output
tokens are left out: estimates of tokens read, never a bill.

Seeded from the ``transcript`` table once (one query), then kept current from ``session.event``
events.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_dashboard.store import Store


@dataclass
class TokenTally:
    read: int = 0
    calls: int = 0
    new: int = 0


class TokenEstimate:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._tallies: dict[str, TokenTally] = {}
        # The last counted reading per agent and the session it came from.
        self._last: dict[str, tuple[int, str | None]] = {}
        self._seeded = False

    def _count(self, agent_id: str, used: int, session: str | None) -> bool:
        last = self._last.get(agent_id)
        if last is not None and last[0] == used:
            return False
        tally = self._tallies.setdefault(agent_id, TokenTally())
        tally.read += used
        tally.calls += 1
        tally.new += used if last is None or last[1] != session else max(0, used - last[0])
        self._last[agent_id] = (used, session)
        return True

    def _seed(self) -> None:
        self._seeded = True
        for row in self.store.query(
            """
            SELECT agent, session_id, CAST(json_extract(data, '$.used') AS INTEGER) AS used
            FROM transcript WHERE kind = 'usage' AND json_extract(data, '$.used') IS NOT NULL
            ORDER BY seq
            """
        ):
            self._count(row["agent"], int(row["used"]), row["session_id"])

    def tally(self, agent_id: str) -> TokenTally:
        if not self._seeded:
            self._seed()
        return self._tallies.get(agent_id, TokenTally())

    def total(self, agent_id: str) -> int:
        """The estimate of tokens read."""
        return self.tally(agent_id).read

    def note(self, agent_id: str, data: dict[str, Any], session: str | None = None) -> bool:
        """Count one ``usage`` reading; True when it changed the agent's tally."""
        if not self._seeded:
            self._seed()  # includes this reading, which is already stored
            return True
        used = data.get("used")
        if not isinstance(used, int) or isinstance(used, bool):
            return False
        return self._count(agent_id, used, session)

    def forget(self, agent_id: str) -> None:
        self._tallies.pop(agent_id, None)
        self._last.pop(agent_id, None)
