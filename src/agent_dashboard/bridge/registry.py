"""Where each bridge is offered (PLAN.md 7.2): the dashboard, projects, groups and tasks.

A scope is ``dashboard``, ``project:<id>`` or ``node:<id>`` (a group or a task). A bridge is
offered to a task when the nearest of its scopes that has an entry says so: the task itself, its
groups from the innermost outwards, the project, the dashboard. An entry exists only where it
changes what the scope would inherit anyway, so a project and a group inside it never both offer
the same bridge, and every "no" entry excludes a scope from an offer above it.

Offered means: the task sees the bridge and the user may open it there. Opening is always a
step of its own, for every task (``BridgeService.open``); nothing here opens a connection.

An agent that manages a machine's bridges (a mandate, ``mandates.py``) is offered, on top of
that, every unit of the machine that is offered to an agent it serves. This is derived from the
entries each time and never stored as one.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from agent_dashboard.bridge.models import ScopeOffer, ScopeRef, ScopeState
from agent_dashboard.domain.graph import AgentNode, AnyNode
from agent_dashboard.graph.core import GraphState
from agent_dashboard.store import Store

DASHBOARD = "dashboard"
_MIGRATED = "bridge-registry"
_JOB_LIMITS = "bridge-job-limits"
_KIND_LIMITS = "bridge-job-kind-limits"


def project_scope(project_id: str) -> str:
    return f"project:{project_id}"


def node_scope(node_id: str) -> str:
    return f"node:{node_id}"


class UnknownScope(LookupError):
    pass


@dataclass(frozen=True)
class Managed:
    """A machine whose bridges an agent manages, with the agents it serves there."""

    machine: str
    serves: tuple[str, ...]


@dataclass
class Offers:
    """The entries, with the graph they apply to: what is offered where."""

    state: GraphState
    projects: dict[str, str]  # id -> name
    entries: dict[str, dict[str, bool]] = field(default_factory=dict)  # bridge -> scope -> offered
    managed: dict[str, list[Managed]] = field(default_factory=dict)  # agent -> its machines
    # agent -> units the host opened for it to look after the machine
    looks: dict[str, set[str]] = field(default_factory=dict)
    machine_of: Callable[[str], str] = field(default=lambda unit: unit)

    def chain(self, scope: str) -> list[str]:
        """``scope`` and the scopes it inherits from, nearest first."""
        kind, _, key = scope.partition(":")
        if scope == DASHBOARD:
            return [DASHBOARD]
        if kind == "project" and key in self.projects:
            return [scope, DASHBOARD]
        if kind == "node" and key in self.state.nodes:
            groups = [node_scope(g) for g in self.state.ancestors(key)]
            return [scope, *groups, project_scope(self.state.nodes[key].project), DASHBOARD]
        raise UnknownScope(f"unknown scope {scope}")

    def origin(self, bridge: str, chain: list[str]) -> str | None:
        """The nearest scope of ``chain`` with an entry."""
        entries = self.entries.get(bridge, {})
        return next((s for s in chain if s in entries), None)

    def by_entries(self, bridge: str, scope: str) -> bool:
        """Whether the user offers ``bridge`` there."""
        origin = self.origin(bridge, self.chain(scope))
        return origin is not None and self.entries[bridge][origin]

    def by_mandate(self, bridge: str, agent_id: str) -> bool:
        """Whether the agent's access is there to look after the machine: it is not offered to
        the agent itself, or the host opened it for that."""
        if agent_id not in self.managed or not self._managed(bridge, agent_id):
            return False
        return bridge in self.looks.get(agent_id, ()) or not self.by_entries(
            bridge, node_scope(agent_id)
        )

    def _managed(self, bridge: str, agent_id: str) -> bool:
        machine = self.machine_of(bridge)
        return any(
            self.by_entries(bridge, node_scope(served))
            for m in self.managed.get(agent_id, ())
            if m.machine == machine
            for served in m.serves
        )

    def offered(self, bridge: str, scope: str) -> bool:
        if self.by_entries(bridge, scope):
            return True
        kind, _, key = scope.partition(":")
        return kind == "node" and key in self.managed and self._managed(bridge, key)

    def to_agent(self, agent_id: str) -> list[str]:
        return sorted(b for b in self.entries if self.offered(b, node_scope(agent_id)))

    def set(self, bridge: str, scope: str, offered: bool) -> None:
        self.chain(scope)  # raises for an unknown one
        self.entries.setdefault(bridge, {})[scope] = offered
        self.tidy()

    def tidy(self) -> None:
        """Drop entries of scopes that are gone and those that say what they inherit."""
        for entries in self.entries.values():
            for scope in list(entries):
                try:
                    self.chain(scope)
                except UnknownScope:
                    del entries[scope]
        for bridge, entries in list(self.entries.items()):
            # From the outside in: each entry is compared with what is left above it.
            for scope in sorted(entries, key=lambda s: len(self.chain(s))):
                above = self.origin(bridge, self.chain(scope)[1:])
                if entries[scope] == (above is not None and entries[above]):
                    del entries[scope]
            if not entries:
                del self.entries[bridge]

    def lost(self, after: Offers) -> list[tuple[AgentNode, str]]:
        """Open bridges that ``after`` no longer offers to their task."""
        return [
            (node, bridge)
            for node in sorted(after.state.nodes.values(), key=lambda n: n.name)
            if isinstance(node, AgentNode)
            for bridge in node.bridge_targets
            if not after.offered(bridge, node_scope(node.id))
            and node.id in self.state.nodes
            and self.offered(bridge, node_scope(node.id))
        ]

    def ref(self, scope: str) -> ScopeRef:
        kind, _, key = scope.partition(":")
        if scope == DASHBOARD:
            return ScopeRef(scope=scope, kind="dashboard", name="Dashboard")
        if kind == "project":
            return ScopeRef(scope=scope, kind="project", name=self.projects[key])
        node = self.state.nodes[key]
        return ScopeRef(
            scope=scope,
            kind="task" if isinstance(node, AgentNode) else "group",
            name=node.name,
            project=self.projects.get(node.project, ""),
        )

    def lines(self) -> list[str]:
        """Every scope, parents before their children (groups before tasks, then by name)."""
        lines = [DASHBOARD]

        def add(nodes: list[AnyNode]) -> None:
            for node in sorted(nodes, key=lambda n: (isinstance(n, AgentNode), n.name)):
                lines.append(node_scope(node.id))
                add(self.state.children(node.id))

        for project in self.projects:
            lines.append(project_scope(project))
            add(self.state.children(None, project))
        return lines

    def tree(self, bridge: str) -> list[ScopeState]:
        """Every scope with whether ``bridge`` is offered there, parents before their children."""
        return [
            ScopeState(
                scope=self.ref(s), level=len(self.chain(s)) - 1, offered=self.by_entries(bridge, s)
            )
            for s in self.lines()
        ]

    def offers_of(self, bridge: str) -> list[ScopeOffer]:
        """Where ``bridge`` is offered, each with the scopes excluded from it, highest first."""
        entries = self.entries.get(bridge, {})
        order = sorted(
            entries, key=lambda s: (len(self.chain(s)), self.ref(s).project, self.ref(s).name)
        )
        found = {s: ScopeOffer(scope=self.ref(s)) for s in order if entries[s]}
        for scope in order:
            if not entries[scope]:
                above = self.origin(bridge, self.chain(scope)[1:])
                if above in found:
                    found[above].excluded.append(self.ref(scope))
        return list(found.values())


class BridgeRegistry:
    """The stored offers and display names."""

    def __init__(self, store: Store) -> None:
        self.store = store

    def offers(self, state: GraphState, projects: dict[str, str]) -> Offers:
        offers = Offers(state, projects)
        for row in self.store.query("SELECT bridge, scope, offered FROM bridge_offers"):
            offers.entries.setdefault(row["bridge"], {})[row["scope"]] = bool(row["offered"])
        offers.tidy()
        return offers

    def save(self, offers: Offers) -> None:
        with self.store.tx():
            self.store.execute("DELETE FROM bridge_offers")
            self.store.executemany(
                "INSERT INTO bridge_offers(bridge, scope, offered) VALUES(?,?,?)",
                [
                    [bridge, scope, int(offered)]
                    for bridge, entries in offers.entries.items()
                    for scope, offered in entries.items()
                ],
            )

    def names(self) -> dict[str, str]:
        rows = self.store.query("SELECT bridge, name FROM bridge_names")
        return {row["bridge"]: row["name"] for row in rows}

    def rename(self, bridge: str, name: str) -> None:
        self.store.execute(
            "INSERT OR REPLACE INTO bridge_names(bridge, name) VALUES(?,?)", [bridge, name]
        )

    def job_limits(self) -> dict[str, int]:
        """Private jobs a task may hold on each unit of a machine, by machine (default 1)."""
        row = self.store.query_one("SELECT data FROM settings WHERE key=?", [_JOB_LIMITS])
        return dict(json.loads(row["data"])) if row else {}

    def set_job_limit(self, machine: str, limit: int) -> None:
        limits = {**self.job_limits(), machine: limit}
        self.store.execute(
            "INSERT OR REPLACE INTO settings(key, data) VALUES(?, ?)",
            [_JOB_LIMITS, json.dumps(limits)],
        )

    def kind_limits(self) -> dict[str, dict[str, int]]:
        """Private jobs a task may hold of one job kind, by machine and kind (unset: the
        machine's limit)."""
        row = self.store.query_one("SELECT data FROM settings WHERE key=?", [_KIND_LIMITS])
        return dict(json.loads(row["data"])) if row else {}

    def set_kind_limits(self, machine: str, limits: dict[str, int]) -> None:
        every = {**self.kind_limits(), machine: limits}
        self.store.execute(
            "INSERT OR REPLACE INTO settings(key, data) VALUES(?, ?)",
            [_KIND_LIMITS, json.dumps({m: v for m, v in every.items() if v})],
        )

    def forget(self, bridge: str) -> None:
        with self.store.tx():
            self.store.execute("DELETE FROM bridge_names WHERE bridge=?", [bridge])
            self.store.execute("DELETE FROM bridge_offers WHERE bridge=?", [bridge])
            self.store.execute("DELETE FROM bridge_made WHERE unit=?", [bridge])

    def mark_made(self, unit: str, request: str, for_agent: str) -> None:
        """``unit`` was made by an approved request for ``for_agent``: agents in reach of that
        agent may ask to remove it again. Forgotten with the unit."""
        self.store.execute(
            "INSERT OR REPLACE INTO bridge_made(unit, request, for_agent) VALUES(?,?,?)",
            [unit, request, for_agent],
        )

    def made_for(self, unit: str) -> str | None:
        """The agent a request made ``unit`` for; None for a unit the user made."""
        row = self.store.query_one("SELECT for_agent FROM bridge_made WHERE unit=?", [unit])
        return row["for_agent"] if row else None

    def migrate(self, state: GraphState, projects: dict[str, str]) -> None:
        """Once: what was ticked for new agents becomes an offer of the dashboard or project,
        what was ticked on an agent stays open there and gets an offer of its own. Nobody gets
        access they did not have."""
        if self.store.query_one("SELECT 1 FROM settings WHERE key=?", [_MIGRATED]):
            return
        offers = self.offers(state, projects)
        row = self.store.query_one("SELECT data FROM settings WHERE key='general'")
        general = (json.loads(row["data"]).get("bridge_targets") or []) if row else []
        for bridge in general:
            offers.entries.setdefault(bridge, {})[DASHBOARD] = True
        for row in self.store.query("SELECT id, data FROM projects"):
            data = json.loads(row["data"])
            own = (data.get("settings") or {}).get("bridge_targets")
            if own is None:
                # Older still: an empty list meant "nothing chosen" there.
                own = data.get("bridge_targets") or None
            if own is not None:
                for bridge in {*own, *general}:
                    scope = project_scope(row["id"])
                    offers.entries.setdefault(bridge, {})[scope] = bridge in own
        for node in state.nodes.values():
            if isinstance(node, AgentNode):
                for bridge in node.bridge_targets:
                    offers.entries.setdefault(bridge, {})[node_scope(node.id)] = True
        offers.tidy()
        with self.store.tx():
            self.save(offers)
            self.store.execute(
                "INSERT INTO settings(key, data) VALUES(?, ?)", [_MIGRATED, '{"migrated": true}']
            )
