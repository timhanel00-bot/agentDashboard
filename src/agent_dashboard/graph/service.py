"""Persistence and events around the pure graph algorithms in ``core``.

Every change goes through ``mutate(fn)``: load the graph, let ``fn`` change a ``GraphState``,
clean up, write the difference in one transaction, then publish ``node.*``, ``channel.*`` and
``edge.*`` events (``created`` / ``updated`` / ``deleted``; data is the object, or ``{id}`` for
deletions). Agent state changes additionally publish ``agent.state`` ``{agent, state}``.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, TypeAdapter

from agent_dashboard.domain.graph import AgentNode, AnyNode, Channel, Edge, Network, Node
from agent_dashboard.events import EventBus
from agent_dashboard.graph.core import GraphError, GraphState, NotFound
from agent_dashboard.store import Store, dumps

T = TypeVar("T")
_node_adapter: TypeAdapter[AnyNode] = TypeAdapter(Node)


class GraphService:
    def __init__(self, store: Store, bus: EventBus) -> None:
        self.store = store
        self.bus = bus
        self._lock = threading.RLock()
        # Project of nodes created without one (set by the projects service: the first).
        self.default_project: Callable[[], str] = lambda: ""

    # ------------------------------------------------------------------ reading

    def load(self) -> GraphState:
        state = GraphState()
        for row in self.store.query("SELECT data FROM nodes"):
            node = _node_adapter.validate_python(json.loads(row["data"]))
            state.nodes[node.id] = node
        for row in self.store.query("SELECT data FROM channels"):
            channel = Channel.model_validate_json(row["data"])
            state.channels[channel.id] = channel
        for row in self.store.query("SELECT data FROM edges"):
            edge = Edge.model_validate_json(row["data"])
            state.edges[edge.id] = edge
        return state

    def network(
        self, project: str | None = None, project_names: dict[str, str] | None = None
    ) -> Network:
        return self.load().network(project, project_names)

    def load_project(self, project: str) -> GraphState:
        """The part of the graph that belongs to one project (read only)."""
        return self.load().view(project)

    def get_node(self, node_id: str) -> AnyNode:
        row = self.store.query_one("SELECT data FROM nodes WHERE id=?", [node_id])
        if row is None:
            raise NotFound(f"unknown node {node_id}")
        return _node_adapter.validate_python(json.loads(row["data"]))

    def get_agent(self, agent_id: str) -> AgentNode:
        node = self.get_node(agent_id)
        if not isinstance(node, AgentNode):
            raise GraphError(f"{agent_id} is not an agent")
        return node

    def agents(self) -> list[AgentNode]:
        rows = self.store.query("SELECT data FROM nodes WHERE kind='agent'")
        return [AgentNode.model_validate_json(r["data"]) for r in rows]

    def resolve_members(self, channel_id: str) -> set[str]:
        """Agent ids on a channel (PLAN.md section 3, Membership). Messaging calls this."""
        return self.load().resolve_members(channel_id)

    def scope(self, agent_id: str) -> set[str]:
        """The node's scope (PLAN.md 11.6): siblings and everything inside sibling groups."""
        return self.load().scope(agent_id)

    # ------------------------------------------------------------------ writing

    def mutate(self, fn: Callable[[GraphState], T]) -> T:
        with self._lock:
            events: list[tuple[str, Any]] = []
            with self.store.tx():
                state = self.load()
                before = state.copy()
                result = fn(state)
                state.assign_projects(self.default_project())
                state.cleanup()
                events = self._persist(before, state)
        for event_type, data in events:
            self.bus.publish(event_type, data)
        return result

    def update_agent(self, agent_id: str, **fields: Any) -> AgentNode:
        """Set fields on an agent (state, runtime_ref, session_id, options, ...)."""

        def apply(state: GraphState) -> AgentNode:
            agent = state.agent(agent_id)
            for key, value in fields.items():
                if key in ("id", "kind", "parent", "project"):
                    raise GraphError(f"cannot set {key} here")
                setattr(agent, key, value)
            return AgentNode.model_validate(agent.model_dump())

        return self.mutate(apply)

    def set_agent_state(self, agent_id: str, state: str) -> None:
        if self.get_agent(agent_id).state != state:
            self.update_agent(agent_id, state=state)

    def _persist(self, before: GraphState, after: GraphState) -> list[tuple[str, Any]]:
        events: list[tuple[str, Any]] = []
        tables: list[tuple[str, str, dict[str, BaseModel], dict[str, BaseModel]]] = [
            ("node", "nodes", before.nodes, after.nodes),  # type: ignore[list-item]
            ("channel", "channels", before.channels, after.channels),  # type: ignore[list-item]
            ("edge", "edges", before.edges, after.edges),  # type: ignore[list-item]
        ]
        deletions: list[tuple[str, Any]] = []
        for prefix, table, old, new in tables:
            for obj_id, obj in new.items():
                data = obj.model_dump(mode="json")
                previous = old.get(obj_id)
                if previous is not None and previous.model_dump(mode="json") == data:
                    continue
                self._write(table, obj)
                events.append((f"{prefix}.{'updated' if previous else 'created'}", data))
                if prefix == "node" and isinstance(obj, AgentNode):
                    if previous is None or previous.state != obj.state:  # type: ignore[attr-defined]
                        events.append(("agent.state", {"agent": obj.id, "state": obj.state}))
            for obj_id in old.keys() - new.keys():
                self.store.execute(f"DELETE FROM {table} WHERE id=?", [obj_id])
                deletions.append((f"{prefix}.deleted", {"id": obj_id}))
        # Deletions last, edges before channels before nodes.
        return events + list(reversed(deletions))

    def _write(self, table: str, obj: BaseModel) -> None:
        data = dumps(obj.model_dump(mode="json"))
        if table == "nodes":
            self.store.execute(
                "INSERT INTO nodes(id, kind, parent, data) VALUES(?,?,?,?) ON CONFLICT(id) DO "
                "UPDATE SET kind=excluded.kind, parent=excluded.parent, data=excluded.data",
                [obj.id, obj.kind, obj.parent, data],  # type: ignore[attr-defined]
            )
        elif table == "channels":
            self.store.execute(
                "INSERT INTO channels(id, data) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET "
                "data=excluded.data",
                [obj.id, data],  # type: ignore[attr-defined]
            )
        else:
            self.store.execute(
                "INSERT INTO edges(id, channel, scope, data) VALUES(?,?,?,?) ON CONFLICT(id) DO "
                "UPDATE SET channel=excluded.channel, scope=excluded.scope, data=excluded.data",
                [obj.id, obj.channel, obj.scope, data],  # type: ignore[attr-defined]
            )
