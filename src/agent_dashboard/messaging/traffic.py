"""How many messages went over each edge, for the colours on the canvas.

A message counts once on every edge of its route from the sender to its recipients. Dynamic
channels do not take part, and neither do messages without a channel or from the user: they
travel over no edge. Every count is published as ``traffic`` ``{project, edges: {id: count}}``.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from agent_dashboard.domain.messages import Message
from agent_dashboard.events import Event
from agent_dashboard.graph.core import GraphState

# Row that says that the messages from before this table existed are counted.
_BACKFILLED = ""


class EdgeTraffic:
    def __init__(self, services: Any) -> None:
        self.store = services.store
        self.bus = services.bus
        self.graph = services.graph

    def attach(self) -> None:
        self.bus.subscribe("edge.deleted", self._on_edge_deleted)

    def _on_edge_deleted(self, event: Event) -> None:
        self.store.execute("DELETE FROM edge_traffic WHERE edge=?", [event.data["id"]])

    def counts(self, project: str) -> dict[str, int]:
        rows = self.store.query(
            "SELECT t.edge, t.messages FROM edge_traffic t JOIN edges e ON e.id=t.edge "
            "JOIN channels c ON c.id=e.channel WHERE json_extract(c.data, '$.project')=?",
            [project],
        )
        return {row["edge"]: row["messages"] for row in rows}

    def reset(self, project: str) -> None:
        """Start counting from zero again. The messages themselves stay."""
        counts = self.counts(project)
        self.store.executemany("DELETE FROM edge_traffic WHERE edge=?", [[e] for e in counts])
        self.bus.publish("traffic", {"project": project, "edges": dict.fromkeys(counts, 0)})

    def count(self, state: GraphState, message: Message) -> None:
        edges = state.edges_between(message.channel, message.sender, message.recipients)
        if not edges:
            return
        self._add(Counter(edges))
        marks = ",".join("?" * len(edges))
        rows = self.store.query(
            f"SELECT edge, messages FROM edge_traffic WHERE edge IN ({marks})",  # noqa: S608
            sorted(edges),
        )
        self.bus.publish(
            "traffic",
            {"project": message.project, "edges": {r["edge"]: r["messages"] for r in rows}},
        )

    def backfill(self) -> None:
        """Count the messages sent before the dashboard counted them, once, on today's edges."""
        if self.store.query_one("SELECT 1 FROM edge_traffic WHERE edge=?", [_BACKFILLED]):
            return
        state = self.graph.load()
        total: Counter[str] = Counter()
        with self.store.tx():
            for row in self.store.query("SELECT data FROM messages WHERE channel IS NOT NULL"):
                data = json.loads(row["data"])
                total.update(
                    state.edges_between(data["channel"], data["sender"], data["recipients"])
                )
            self._add(total)
            self.store.execute("INSERT INTO edge_traffic VALUES(?, 0)", [_BACKFILLED])

    def _add(self, counts: Counter[str]) -> None:
        self.store.executemany(
            "INSERT INTO edge_traffic(edge, messages) VALUES(?,?) ON CONFLICT(edge) DO UPDATE "
            "SET messages=messages+excluded.messages",
            [[edge, n] for edge, n in counts.items()],
        )
