"""Pure graph algorithms on an in-memory ``GraphState`` (no I/O, no events).

Semantics (PLAN.md section 3):

* An edge lives in a ``scope`` (a group id, or None for the top level). A ``{node}`` endpoint is a
  direct child of the scope; a ``{port: C}`` endpoint is the scope group's port for channel C, and
  then the edge's channel must be C.
* Group G has a port for channel C exactly when an edge in G's parent scope attaches C to G.
* A channel is one identity across all scopes: every edge carrying channel C belongs to it. The
  agents of C are therefore the agent endpoints of C's edges (inner edges behind a port carry the
  same channel id). A group endpoint adds agents only through its inner port edges, except on a
  dynamic channel (opened by a coordinator or manager) without inner wiring, where it addresses
  every agent inside.
* Projects (PLAN.md 11.3): every node and channel belongs to one project. A group holds nodes
  of its own project only, an edge joins nodes of its channel's project, and the scope of a
  node never leaves its project. The one exception is a cross-project channel (a dynamic
  channel with ``peer_project``) opened by a level 0 agent with ``options.cross_project``: its
  ends may lie in either of its two projects.
* Direction (PLAN.md 11.9): on a one-way channel every edge delivers from its ``a`` end to its
  ``b`` end only. What a sender reaches follows edges from ``a`` to ``b``, entering a group
  through its port and leaving it through the port of the outer edge, never passing through an
  agent (``recipients_from``). Rewiring (moves, dissolving, ``connect``) keeps each flow's
  orientation, and on a one-way channel ``a -> b`` and ``b -> a`` are two different edges.
* Every mutation ends with ``cleanup()``: edges whose endpoints became invalid (a port that no
  longer exists, a node that left the scope or was deleted) are removed until nothing changes,
  then channels without edges are removed.
"""

from __future__ import annotations

import copy
import re
import string
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from agent_dashboard.domain.graph import (
    AgentNode,
    AnyNode,
    Channel,
    ChannelKind,
    ChannelOptions,
    Edge,
    Endpoint,
    ForeignNode,
    GroupNode,
    Network,
    NodeEndpoint,
    Port,
    PortEndpoint,
    Position,
)
from agent_dashboard.store import new_id


class GraphError(Exception):
    """Invalid graph operation; the API maps it to HTTP 400."""


class NotFound(GraphError):
    """Unknown id; the API maps it to HTTP 404."""


def ep_key(ep: Endpoint) -> tuple[str, str]:
    return ("node", ep.node) if isinstance(ep, NodeEndpoint) else ("port", ep.port)


def channel_name(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA, ..."""
    letters = string.ascii_uppercase
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = letters[rem] + name
    return name


# Member grid inside a group view: a card is 224-264 px wide and about 110 px tall (more with an
# open fold-out), so slots leave room between cards.
SLOT_W, SLOT_H = 290, 170


def slot_position(index: int) -> Position:
    """Default position of the index-th member inside a group (relative to the group)."""
    return Position(x=30 + (index % 3) * SLOT_W, y=60 + (index // 3) * SLOT_H)


def free_name(name: str, taken: set[str]) -> str:
    """``name`` if free, else its base with the first free number (``Worker`` -> ``Worker 2``,
    ``Worker 2`` -> ``Worker 3``)."""
    if name not in taken:
        return name
    base = re.sub(r" \d+$", "", name) or name
    number = 2
    while f"{base} {number}" in taken:
        number += 1
    return f"{base} {number}"


# What a pasted copy of an agent takes over (PLAN.md 11.12); session, state and the runtime's
# task reference are never copied.
COPIED_AGENT_FIELDS = (
    "preset",
    "role_instructions",
    "runtime",
    "runtime_options",
    "agent_cli",
    "model",
    "thinking",
    "effort",
    "model_inherited",
    "thinking_inherited",
    "unrestricted",
    "options",
    "capabilities",
    "skills",
)


@dataclass
class GraphState:
    nodes: dict[str, AnyNode] = field(default_factory=dict)
    channels: dict[str, Channel] = field(default_factory=dict)
    edges: dict[str, Edge] = field(default_factory=dict)

    def copy(self) -> GraphState:
        return GraphState(
            nodes={k: v.model_copy(deep=True) for k, v in self.nodes.items()},
            channels={k: v.model_copy(deep=True) for k, v in self.channels.items()},
            edges={k: v.model_copy(deep=True) for k, v in self.edges.items()},
        )

    # ------------------------------------------------------------------ queries

    def node(self, node_id: str) -> AnyNode:
        try:
            return self.nodes[node_id]
        except KeyError:
            raise NotFound(f"unknown node {node_id}") from None

    def agent(self, node_id: str) -> AgentNode:
        node = self.node(node_id)
        if not isinstance(node, AgentNode):
            raise GraphError(f"{node_id} is not an agent")
        return node

    def group(self, node_id: str) -> GroupNode:
        node = self.node(node_id)
        if not isinstance(node, GroupNode):
            raise GraphError(f"{node_id} is not a group")
        return node

    def channel(self, channel_id: str) -> Channel:
        try:
            return self.channels[channel_id]
        except KeyError:
            raise NotFound(f"unknown channel {channel_id}") from None

    def children(self, scope: str | None, project: str | None = None) -> list[AnyNode]:
        """Direct children of a group, or the top-level nodes (of ``project`` when given)."""
        return [
            n
            for n in self.nodes.values()
            if n.parent == scope and (project is None or n.project == project)
        ]

    def project_of(self, node_id: str) -> str:
        return self.node(node_id).project

    def view(self, project: str) -> GraphState:
        """The part of the graph that belongs to ``project`` (shared objects, read only):
        its nodes, its channels and channels reaching into it, and their edges."""
        channels = {
            k: c for k, c in self.channels.items() if project in (c.project, c.peer_project)
        }
        return GraphState(
            nodes={k: n for k, n in self.nodes.items() if n.project == project},
            channels=channels,
            edges={k: e for k, e in self.edges.items() if e.channel in channels},
        )

    def channel_projects(self, channel: Channel) -> set[str]:
        return {channel.project} | ({channel.peer_project} if channel.peer_project else set())

    def ancestors(self, node_id: str) -> list[str]:
        """Enclosing groups, nearest first."""
        result, parent = [], self.node(node_id).parent
        while parent is not None:
            result.append(parent)
            parent = self.node(parent).parent
        return result

    def level(self, node_id: str) -> int:
        return len(self.ancestors(node_id))

    def levels(self) -> dict[str, int]:
        return {node_id: self.level(node_id) for node_id in self.nodes}

    def descendants(self, node_id: str) -> list[str]:
        result: list[str] = []
        stack = [node_id]
        while stack:
            current = stack.pop()
            for child in self.children(current):
                result.append(child.id)
                stack.append(child.id)
        return result

    def descendant_agents(self, node_id: str) -> list[str]:
        return [n for n in self.descendants(node_id) if isinstance(self.nodes[n], AgentNode)]

    def edges_in(self, scope: str | None) -> list[Edge]:
        return [e for e in self.edges.values() if e.scope == scope]

    def edges_of_channel(self, channel_id: str) -> list[Edge]:
        return [e for e in self.edges.values() if e.channel == channel_id]

    def has_port(self, group_id: str, channel_id: str) -> bool:
        group = self.nodes.get(group_id)
        if not isinstance(group, GroupNode):
            return False
        target = ("node", group_id)
        return any(
            e.channel == channel_id and target in (ep_key(e.a), ep_key(e.b))
            for e in self.edges_in(group.parent)
        )

    def ports(self, group_id: str) -> list[Port]:
        """Derived ports of a group with their inner connection state."""
        group = self.group(group_id)
        target = ("node", group_id)
        channel_ids: list[str] = []
        for e in self.edges_in(group.parent):
            if target in (ep_key(e.a), ep_key(e.b)) and e.channel not in channel_ids:
                channel_ids.append(e.channel)
        result = []
        for cid in channel_ids:
            connected = any(
                ("port", cid) in (ep_key(e.a), ep_key(e.b)) for e in self.edges_in(group_id)
            )
            result.append(
                Port(
                    group=group_id,
                    channel=cid,
                    channel_name=self.channel(cid).name,
                    connected=connected,
                )
            )
        return result

    def resolve_members(self, channel_id: str) -> set[str]:
        """Agent ids that receive messages on a channel (see module docstring)."""
        channel = self.channel(channel_id)
        members: set[str] = set()
        for edge in self.edges_of_channel(channel_id):
            for ep in (edge.a, edge.b):
                if not isinstance(ep, NodeEndpoint):
                    continue
                node = self.nodes.get(ep.node)
                if isinstance(node, AgentNode):
                    members.add(node.id)
                elif isinstance(node, GroupNode) and channel.kind == "dynamic":
                    inner_wired = any(
                        ("port", channel_id) in (ep_key(e.a), ep_key(e.b))
                        for e in self.edges_in(node.id)
                    )
                    if not inner_wired:
                        members.update(self.descendant_agents(node.id))
        return members

    def _unwired_group(self, channel: Channel, node: AnyNode | None) -> bool:
        """A group end of a dynamic channel without inner wiring addresses all agents in it."""
        return (
            isinstance(node, GroupNode)
            and channel.kind == "dynamic"
            and not any(
                ("port", channel.id) in (ep_key(e.a), ep_key(e.b)) for e in self.edges_in(node.id)
            )
        )

    def recipients_from(self, channel_id: str, sender: str) -> set[str]:
        """Agents that receive what ``sender`` sends on the channel (the sender excluded).

        Two-way: every member. One-way: the agents reached from the sender's ends by following
        edges from ``a`` to ``b`` (PLAN.md 11.9). Arriving at a group end continues inside from
        its port (and, on an unwired dynamic group, reaches every agent in it); arriving at a
        port continues outside from the group's outer end. Flow never passes through an agent.
        """
        channel = self.channel(channel_id)
        members = self.resolve_members(channel_id)
        if not channel.one_way:
            return members - {sender}
        if sender not in members:
            return set()
        edges = self.edges_of_channel(channel_id)
        result: set[str] = set()
        seen: set[tuple[str | None, tuple[str, str]]] = set()
        todo: list[tuple[str | None, tuple[str, str]]] = []
        if sender in self.nodes:
            todo.append((self.nodes[sender].parent, ("node", sender)))
            for group_id in self.ancestors(sender):
                if self._unwired_group(channel, self.nodes[group_id]):
                    todo.append((self.nodes[group_id].parent, ("node", group_id)))
        while todo:
            scope, at = todo.pop()
            if (scope, at) in seen:
                continue
            seen.add((scope, at))
            for edge in edges:
                if edge.scope != scope or ep_key(edge.a) != at:
                    continue
                target = edge.b
                if isinstance(target, PortEndpoint):
                    if scope is not None and scope in self.nodes:
                        todo.append((self.nodes[scope].parent, ("node", scope)))
                    continue
                node = self.nodes.get(target.node)
                if isinstance(node, AgentNode):
                    result.add(node.id)
                elif isinstance(node, GroupNode):
                    todo.append((node.id, ("port", channel_id)))
                    if self._unwired_group(channel, node):
                        result.update(self.descendant_agents(node.id))
        result.discard(sender)
        return result

    def edges_between(
        self, channel_id: str | None, sender: str, recipients: Iterable[str]
    ) -> set[str]:
        """The edges a message takes on a drawn channel: the shortest way to each recipient.
        Empty for dynamic channels. A two-way channel is one line for all its members, so the
        way may pass a member; on a one-way channel it follows the arrows."""
        channel = self.channels.get(channel_id or "")
        start = self.nodes.get(sender)
        if channel is None or channel.kind != "static" or start is None:
            return set()
        Place = tuple[str | None, tuple[str, str]]

        def places(edge: Edge, ep: Endpoint) -> list[Place]:
            """Where an end is: a group's outside and its port inside are the same place."""
            at: list[Place] = [(edge.scope, ep_key(ep))]
            if isinstance(ep, PortEndpoint) and edge.scope in self.nodes:
                at.append((self.nodes[edge.scope].parent, ("node", edge.scope)))
            elif isinstance(ep, NodeEndpoint) and isinstance(self.nodes.get(ep.node), GroupNode):
                at.append((ep.node, ("port", channel.id)))
            return at

        steps: dict[Place, list[tuple[str, list[Place]]]] = {}
        for edge in self.edges_of_channel(channel.id):
            a, b = places(edge, edge.a), places(edge, edge.b)
            for source, target in ((a, b),) if channel.one_way else ((a, b), (b, a)):
                steps.setdefault(source[0], []).append((edge.id, target))

        first: Place = (start.parent, ("node", sender))
        came: dict[Place, tuple[Place, str] | None] = {first: None}
        todo = [first]
        for here in todo:  # grows while it runs: breadth first
            for edge_id, target in steps.get(here, []):
                if target[0] not in came:
                    for place in target:
                        came[place] = (here, edge_id)
                        todo.append(place)
        used: set[str] = set()
        for recipient in recipients:
            node = self.nodes.get(recipient)
            step = came.get((node.parent, ("node", recipient))) if node else None
            while step is not None:
                used.add(step[1])
                step = came[step[0]]
        return used

    def flip(self, channel_id: str) -> Channel:
        """Reverse every edge of a channel (the direction of a one-way channel)."""
        channel = self.channel(channel_id)
        for edge in self.edges_of_channel(channel_id):
            edge.a, edge.b = edge.b, edge.a
        return channel

    def channels_of(self, agent_id: str) -> list[str]:
        """Channel ids the agent is a member of."""
        return [cid for cid in self.channels if agent_id in self.resolve_members(cid)]

    def scope(self, agent_id: str) -> set[str]:
        """The scope of a node (PLAN.md 11.6): what a coordinator may message and a manager
        may manage.

        Its siblings, and everything inside sibling groups at any depth. Never itself.
        """
        agent = self.node(agent_id)
        result: set[str] = set()
        for sibling in self.children(agent.parent, agent.project):
            if sibling.id == agent_id:
                continue
            result.add(sibling.id)
            result.update(self.descendants(sibling.id))
        return result

    def in_scope(self, agent_id: str, target_id: str) -> bool:
        return target_id in self.scope(agent_id)

    def cross_reach(self, agent_id: str) -> set[str]:
        """Nodes of other projects a level 0 agent with ``options.cross_project`` may open a
        channel to (PLAN.md 11.3): everything there, as for a level 0 coordinator of that
        project. Empty for everyone else."""
        agent = self.node(agent_id)
        if not isinstance(agent, AgentNode) or not agent.options.cross_project:
            return set()
        if agent.parent is not None:
            return set()
        return {n.id for n in self.nodes.values() if n.project != agent.project}

    def network(
        self, project: str | None = None, project_names: dict[str, str] | None = None
    ) -> Network:
        """The network of one project (all nodes when ``project`` is None)."""
        if project is None:
            part = self
        else:
            part = self.view(project)
        ports = [
            p for n in part.nodes.values() if isinstance(n, GroupNode) for p in self.ports(n.id)
        ]
        foreign: dict[str, ForeignNode] = {}
        if project is not None:
            for edge in part.edges.values():
                for ep in (edge.a, edge.b):
                    node = self.nodes.get(ep.node) if isinstance(ep, NodeEndpoint) else None
                    if node is not None and node.project != project:
                        foreign[node.id] = ForeignNode(
                            id=node.id,
                            name=node.name,
                            kind=node.kind,
                            project=node.project,
                            project_name=(project_names or {}).get(node.project, node.project),
                        )
        return Network(
            project=project or "",
            nodes=list(part.nodes.values()),
            channels=list(part.channels.values()),
            edges=list(part.edges.values()),
            ports=ports,
            levels={node_id: self.level(node_id) for node_id in part.nodes},
            foreign=list(foreign.values()),
        )

    # ------------------------------------------------------------------ validity

    def endpoint_valid(self, scope: str | None, channel_id: str, ep: Endpoint) -> bool:
        if isinstance(ep, NodeEndpoint):
            node = self.nodes.get(ep.node)
            if node is None or node.parent != scope:
                return False
            channel = self.channels.get(channel_id)
            return channel is None or node.project in self.channel_projects(channel)
        return scope is not None and ep.port == channel_id and self.has_port(scope, channel_id)

    def edge_valid(self, edge: Edge) -> bool:
        if edge.scope is not None and not isinstance(self.nodes.get(edge.scope), GroupNode):
            return False
        if edge.channel not in self.channels:
            return False
        if edge.scope is not None:
            channel = self.channels[edge.channel]
            if self.nodes[edge.scope].project not in self.channel_projects(channel):
                return False
        if ep_key(edge.a) == ep_key(edge.b):
            return False
        if isinstance(edge.a, PortEndpoint) and isinstance(edge.b, PortEndpoint):
            return False
        return self.endpoint_valid(edge.scope, edge.channel, edge.a) and self.endpoint_valid(
            edge.scope, edge.channel, edge.b
        )

    def cleanup(self) -> None:
        changed = True
        while changed:
            changed = False
            for edge in list(self.edges.values()):
                if not self.edge_valid(edge):
                    del self.edges[edge.id]
                    changed = True
        used = {e.channel for e in self.edges.values()}
        for cid in list(self.channels):
            if cid not in used:
                del self.channels[cid]

    # ------------------------------------------------------------------ edges and channels

    def new_channel(
        self,
        kind: ChannelKind = "static",
        name: str | None = None,
        opened_by: str | None = None,
        project: str = "",
        peer_project: str | None = None,
    ) -> Channel:
        if name is None:
            taken = {c.name for c in self.channels.values() if c.project == project}
            index = 0
            while channel_name(index) in taken:
                index += 1
            name = channel_name(index)
        channel = Channel(
            id=new_id(),
            name=name,
            kind=kind,
            opened_by=opened_by,
            project=project,
            peer_project=peer_project,
        )
        self.channels[channel.id] = channel
        return channel

    def _edge_project(self, scope: str | None, a: Endpoint, b: Endpoint) -> str:
        """The single project of a user-drawn edge; channels never cross projects there."""
        projects = {self.node(scope).project} if scope is not None else set()
        for ep in (a, b):
            if isinstance(ep, NodeEndpoint):
                projects.add(self.node(ep.node).project)
        if len(projects) > 1:
            raise GraphError("a channel cannot join nodes of different projects")
        return next(iter(projects), "")

    def find_edge(
        self, scope: str | None, channel_id: str, a: Endpoint, b: Endpoint
    ) -> Edge | None:
        """The edge joining ``a`` and ``b``; on a one-way channel only in that direction."""
        channel = self.channels.get(channel_id)
        ordered = channel is not None and channel.one_way
        for edge in self.edges_in(scope):
            if edge.channel != channel_id:
                continue
            if ordered:
                if (ep_key(edge.a), ep_key(edge.b)) == (ep_key(a), ep_key(b)):
                    return edge
            elif {ep_key(edge.a), ep_key(edge.b)} == {ep_key(a), ep_key(b)}:
                return edge
        return None

    def _put_edge(self, scope: str | None, a: Endpoint, b: Endpoint, channel_id: str) -> Edge:
        """Insert without validation (``cleanup`` validates later); deduplicates."""
        existing = self.find_edge(scope, channel_id, a, b)
        if existing:
            return existing
        edge = Edge(id=new_id(), channel=channel_id, scope=scope, a=a, b=b)
        self.edges[edge.id] = edge
        return edge

    def add_edge(
        self,
        scope: str | None,
        a: Endpoint,
        b: Endpoint,
        channel_id: str | None = None,
        name: str | None = None,
        kind: ChannelKind = "static",
    ) -> Edge:
        """User-level edge creation with validation.

        Without ``channel_id`` a port endpoint decides the channel; otherwise a new channel is
        created (named ``name`` or the next free letter).
        """
        if scope is not None:
            self.group(scope)
        ports = [ep.port for ep in (a, b) if isinstance(ep, PortEndpoint)]
        if len(ports) == 2:
            raise GraphError("an edge cannot join two ports")
        if ports:
            if channel_id is not None and channel_id != ports[0]:
                raise GraphError("a port edge must carry the port's channel")
            channel_id = ports[0]
        project = self._edge_project(scope, a, b)
        if channel_id is None:
            channel_id = self.new_channel(kind=kind, name=name, project=project).id
        else:
            channel = self.channel(channel_id)
            if channel.project != project and channel.peer_project != project:
                raise GraphError("a channel cannot join nodes of different projects")
        edge = Edge(id="pending", channel=channel_id, scope=scope, a=a, b=b)
        if not self.edge_valid(edge):
            self.cleanup()
            raise GraphError(
                "invalid edge: endpoints must be direct children of the scope or an existing "
                "port of the scope group, and distinct"
            )
        return self._put_edge(scope, a, b, channel_id)

    def channel_toward(self, a: str, b: str) -> str | None:
        """A drawn channel that already joins the sides of ``a`` and ``b`` (an edge between
        their outermost groups below the common scope, e.g. into a group's port), so
        ``connect(a, b, channel_id=...)`` only extends it down to ``b`` instead of making a
        new channel. Paused and one-way channels are not reused."""
        if a == b or self.node(a).project != self.node(b).project:
            return None
        chain_a = [a, *self.ancestors(a)]
        chain_b = [b, *self.ancestors(b)]
        if a in chain_b or b in chain_a:
            return None
        scopes_b = [self.node(x).parent for x in chain_b]
        top_a = next(x for x in chain_a if self.node(x).parent in scopes_b)
        scope = self.node(top_a).parent
        top_b = next(x for x in chain_b if self.node(x).parent == scope)
        ends = {top_a, top_b}
        for edge in self.edges_in(scope):
            channel = self.channels.get(edge.channel)
            if channel is None or channel.kind != "static" or channel.one_way:
                continue
            if channel.options.paused:
                continue
            if {getattr(edge.a, "node", None), getattr(edge.b, "node", None)} == ends:
                if top_a == a or a in self.resolve_members(channel.id):
                    return channel.id
        return None

    def merge_channels(self, keep_id: str, drop_id: str) -> Channel:
        """Join two drawn channels into ``keep_id``: every edge of ``drop_id`` (and every port of
        it) moves over, duplicates go, ``drop_id`` is removed. Used when the user joins two ports
        of one group; each group the two channels crossed then has a single port."""
        if keep_id == drop_id:
            raise GraphError("that is the same channel")
        keep, drop = self.channel(keep_id), self.channel(drop_id)
        for channel in (keep, drop):
            if channel.kind != "static":
                raise GraphError(
                    f"channel {channel.name} is a dynamic channel; only drawn channels merge"
                )
            if channel.one_way:
                raise GraphError(
                    f"channel {channel.name} is one-way; make it two-way before merging"
                )
        if (keep.project, keep.peer_project) != (drop.project, drop.peer_project):
            raise GraphError("channels of different projects cannot be merged")

        def moved(ep: Endpoint) -> Endpoint:
            return PortEndpoint(port=keep_id) if getattr(ep, "port", None) == drop_id else ep

        for edge in [e for e in self.edges.values() if e.channel == drop_id]:
            del self.edges[edge.id]
            a, b = moved(edge.a), moved(edge.b)
            if ep_key(a) != ep_key(b):  # the port-to-port join itself vanishes
                self._put_edge(edge.scope, a, b, keep_id)
        self.channels.pop(drop_id, None)
        self.cleanup()
        return keep.model_copy(deep=True)

    def remove_edge(self, edge_id: str) -> None:
        if edge_id not in self.edges:
            raise NotFound(f"unknown edge {edge_id}")
        del self.edges[edge_id]
        self.cleanup()

    def connect(
        self,
        a: str,
        b: str,
        channel_id: str | None = None,
        kind: ChannelKind = "static",
        opened_by: str | None = None,
        cross_project: bool = False,
    ) -> Channel:
        """Join two nodes anywhere in the graph with one channel, routing through ports.

        Adds one edge in the lowest scope containing both, plus a port edge in every group
        between that scope and each endpoint. Coordinators and managers use this for dynamic
        channels. Nodes of two projects are joined only with ``cross_project`` (a dynamic
        channel that belongs to ``a``'s project and reaches into ``b``'s).
        """
        if a == b:
            raise GraphError("cannot connect a node to itself")
        project_a, project_b = self.node(a).project, self.node(b).project
        peer: str | None = None
        if project_a != project_b:
            if not cross_project or kind != "dynamic":
                raise GraphError("a channel cannot join nodes of different projects")
            if self.node(a).parent is not None or not isinstance(self.node(a), AgentNode):
                raise GraphError("only a level 0 agent opens a channel into another project")
            peer = project_b
        chain_a = [a, *self.ancestors(a)]
        chain_b = [b, *self.ancestors(b)]
        if a in chain_b or b in chain_a:
            raise GraphError("cannot connect a group to a node inside it")
        scopes_b = [self.node(x).parent for x in chain_b]
        top_a = next(x for x in chain_a if self.node(x).parent in scopes_b)
        scope = self.node(top_a).parent
        top_b = next(x for x in chain_b if self.node(x).parent == scope)
        channel = (
            self.channel(channel_id)
            if channel_id
            else self.new_channel(
                kind=kind, opened_by=opened_by, project=project_a, peer_project=peer
            )
        )
        self._put_edge(scope, NodeEndpoint(node=top_a), NodeEndpoint(node=top_b), channel.id)
        # Oriented from ``a`` to ``b`` (PLAN.md 11.9): ``a`` leaves its groups through their
        # ports, ``b`` is entered through them.
        for chain, top, outward in ((chain_a, top_a, True), (chain_b, top_b, False)):
            below = chain[: chain.index(top)]
            for node_id in reversed(below):
                parent = self.node(node_id).parent
                port, inner = PortEndpoint(port=channel.id), NodeEndpoint(node=node_id)
                if outward:
                    self._put_edge(parent, inner, port, channel.id)
                else:
                    self._put_edge(parent, port, inner, channel.id)
        self.cleanup()
        return channel

    # ------------------------------------------------------------------ nodes

    def add_node(self, node: AnyNode) -> AnyNode:
        if node.id in self.nodes:
            raise GraphError(f"duplicate node id {node.id}")
        if node.parent is not None:
            parent = self.group(node.parent)
            if not node.project:
                node.project = parent.project
            elif parent.project != node.project:
                raise GraphError("a group holds nodes of its own project only")
        if isinstance(node, AgentNode):
            node.preset_applied = True
        self.nodes[node.id] = node
        return node

    def remove_node(self, node_id: str) -> list[str]:
        """Remove a node and, for a group, everything inside. Returns the removed ids."""
        self.node(node_id)
        removed = [node_id, *self.descendants(node_id)]
        for nid in removed:
            del self.nodes[nid]
        self.cleanup()
        return removed

    def _other(self, edge: Edge, node_id: str) -> Endpoint:
        return edge.b if ep_key(edge.a) == ("node", node_id) else edge.a

    def _edges_at(self, scope: str | None, node_id: str) -> list[Edge]:
        key = ("node", node_id)
        return [e for e in self.edges_in(scope) if key in (ep_key(e.a), ep_key(e.b))]

    def _move_into_sibling(self, node_id: str, group_id: str) -> None:
        node, group = self.node(node_id), self.group(group_id)
        assert node.parent == group.parent
        scope = node.parent
        into_group_channels: list[str] = []
        into_group_from: dict[str, bool] = {}
        for edge in self._edges_at(scope, node_id):
            other = self._other(edge, node_id)
            node_is_a = ep_key(edge.a) == ("node", node_id)
            del self.edges[edge.id]
            if ep_key(other) == ("node", group_id):
                into_group_channels.append(edge.channel)
                into_group_from[edge.channel] = node_is_a
            else:
                # The group and the port take the node's end, so the flow keeps its direction.
                group_ep, node_ep = NodeEndpoint(node=group_id), NodeEndpoint(node=node_id)
                port = PortEndpoint(port=edge.channel)
                if node_is_a:
                    self._put_edge(scope, group_ep, other, edge.channel)
                    self._put_edge(group_id, node_ep, port, edge.channel)
                else:
                    self._put_edge(scope, other, group_ep, edge.channel)
                    self._put_edge(group_id, port, node_ep, edge.channel)
        node.position = self.free_slot(group_id)
        node.parent = group_id
        for cid in into_group_channels:
            node_ep, port = NodeEndpoint(node=node_id), PortEndpoint(port=cid)
            if self.has_port(group_id, cid):
                if into_group_from[cid]:
                    self._put_edge(group_id, node_ep, port, cid)
                else:
                    self._put_edge(group_id, port, node_ep, cid)
                continue
            # The port disappears with this edge: the moved node takes over the outside role
            # (the port's end of each inner edge, so the flow keeps its direction).
            for inner in [
                e for e in self.edges_in(group_id) if ("port", cid) in (ep_key(e.a), ep_key(e.b))
            ]:
                port_is_a = isinstance(inner.a, PortEndpoint)
                other = inner.b if port_is_a else inner.a
                del self.edges[inner.id]
                if ep_key(other) != ("node", node_id):
                    if port_is_a:
                        self._put_edge(group_id, node_ep, other, cid)
                    else:
                        self._put_edge(group_id, other, node_ep, cid)

    def free_slot(self, group_id: str) -> Position:
        """The first member slot of a group that no member's card covers."""
        taken = [c.position for c in self.children(group_id)]
        index = 0
        while True:
            slot = slot_position(index)
            if all(
                abs(p.x - slot.x) >= SLOT_W - 40 or abs(p.y - slot.y) >= SLOT_H - 40 for p in taken
            ):
                return slot
            index += 1

    def _move_out_one(self, node_id: str) -> None:
        node = self.node(node_id)
        group = self.group(node.parent)  # type: ignore[arg-type]
        outer = group.parent
        for edge in self._edges_at(group.id, node_id):
            other = self._other(edge, node_id)
            node_is_a = ep_key(edge.a) == ("node", node_id)
            del self.edges[edge.id]
            # The node keeps its end outside, the port takes it inside: the flow keeps its
            # direction.
            node_ep, group_ep = NodeEndpoint(node=node_id), NodeEndpoint(node=group.id)
            port = PortEndpoint(port=edge.channel)
            if node_is_a:
                self._put_edge(outer, node_ep, group_ep, edge.channel)
            else:
                self._put_edge(outer, group_ep, node_ep, edge.channel)
            if isinstance(other, NodeEndpoint):
                if node_is_a:
                    self._put_edge(group.id, port, other, edge.channel)
                else:
                    self._put_edge(group.id, other, port, edge.channel)
        node.position = Position(
            x=group.position.x + node.position.x, y=group.position.y + node.position.y + 200
        )
        node.parent = outer

    def dissolve(self, group_id: str) -> None:
        """Remove a group, moving its members up and rewiring its ports so no channel is lost."""
        group = self.group(group_id)
        outer = group.parent
        for port in self.ports(group_id):
            cid = port.channel
            one_way = self.channel(cid).one_way
            outer_edges = [e for e in self._edges_at(outer, group_id) if e.channel == cid]
            inner_edges = [
                e for e in self.edges_in(group_id) if ("port", cid) in (ep_key(e.a), ep_key(e.b))
            ]
            # (end, flows into the group) for the outer ends; (end, flows out) for inner ends.
            outs = [
                (self._other(e, group_id), ep_key(e.b) == ("node", group_id)) for e in outer_edges
            ]
            ins = [
                (e.b, False) if isinstance(e.a, PortEndpoint) else (e.a, True) for e in inner_edges
            ]
            for e in outer_edges + inner_edges:
                del self.edges[e.id]
            pairs: list[tuple[Endpoint, Endpoint]] = []
            if not one_way:
                if ins:
                    pairs = [(o, i) for o, _ in outs for i, _ in ins]
                else:
                    pairs = [(outs[0][0], o) for o, _ in outs[1:]]
            else:
                # Keep every flow that went through the port, in its direction.
                if ins:
                    pairs = [(o, i) for o, into in outs if into for i, out in ins if not out]
                    pairs += [(i, o) for i, out in ins if out for o, into in outs if not into]
                else:
                    pairs = [(s, t) for s, into in outs if into for t, back in outs if not back]
            for x, y in pairs:
                self._put_edge(outer, x, y, cid)
        for child in self.children(group_id):
            child.parent = outer
            child.position = Position(
                x=group.position.x + child.position.x, y=group.position.y + child.position.y
            )
        for edge in self.edges_in(group_id):
            edge.scope = outer
        del self.nodes[group_id]
        self.cleanup()

    def move(self, node_id: str, new_parent: str | None, position: Position | None = None) -> None:
        """Move a node into or out of groups (any distance), rewriting edges at each boundary.

        A group left with at most one member afterwards dissolves.
        """
        node = self.node(node_id)
        if new_parent is not None:
            if self.group(new_parent).project != node.project:
                raise GraphError("a node cannot move into a group of another project")
            if new_parent == node_id or new_parent in self.descendants(node_id):
                raise GraphError("cannot move a group into itself")
        old_parent = node.parent
        if old_parent != new_parent:
            target_chain: list[str | None] = (
                [new_parent, *self.ancestors(new_parent), None] if new_parent else [None]
            )
            # Up to the lowest common scope...
            while node.parent not in target_chain:
                self._move_out_one(node_id)
            # ...then down into each group on the way to the target.
            down = target_chain[: target_chain.index(node.parent)]
            for group_id in reversed(down):
                self._move_into_sibling(node_id, group_id)  # type: ignore[arg-type]
        if position is not None:
            node.position = position
        if old_parent is not None and old_parent != new_parent and old_parent in self.nodes:
            if len(self.children(old_parent)) <= 1:
                self.dissolve(old_parent)
        self.cleanup()

    def stack(self, node_id: str, target_id: str, group_name: str = "Group") -> str:
        """Drop ``node_id`` onto ``target_id`` (stacking rule). Returns the group id."""
        if node_id == target_id:
            raise GraphError("cannot stack a node onto itself")
        target = self.node(target_id)
        if target.project != self.node(node_id).project:
            raise GraphError("nodes of different projects cannot be stacked")
        if target_id in self.descendants(node_id):
            raise GraphError("cannot stack a group onto its own member")
        if isinstance(target, GroupNode):
            self.move(node_id, target_id)
            return target_id
        group = GroupNode(
            id=new_id(),
            name=group_name,
            project=target.project,
            parent=target.parent,
            position=target.position.model_copy(),
        )
        self.add_node(group)
        self._move_into_sibling(target_id, group.id)
        self.move(node_id, group.id)
        return group.id

    # ------------------------------------------------------------------ copy and paste

    def top_nodes(self, ids: Iterable[str]) -> list[str]:
        """The given nodes without those inside another given group (order kept, no repeats)."""
        wanted = list(dict.fromkeys(ids))
        for node_id in wanted:
            self.node(node_id)
        chosen = set(wanted)
        return [n for n in wanted if not chosen.intersection(self.ancestors(n))]

    def copy_nodes(
        self,
        roots: list[str],
        parent: str | None,
        project: str,
        positions: dict[str, Position],
        agent_fields: Callable[[AgentNode], dict[str, Any]] | None = None,
        copies: dict[str, str] | None = None,
    ) -> list[str]:
        """Paste copies of ``roots`` (PLAN.md 11.12) into ``parent`` of ``project``, each root
        at ``positions[root]``. Groups come with everything inside; channels are copied when
        both ends of an edge lie in the copy (a group's port only with its outer edge). Agents
        start fresh, with the configuration of the original (``agent_fields`` may override
        it). Root names get a number free at the target level. Returns the new root ids; ``copies``
        gets every pair of old and new id."""
        if parent is not None and self.group(parent).project != project:
            raise GraphError("a group holds nodes of its own project only")
        inside: list[str] = []
        for root in roots:
            inside += [root, *self.descendants(root)]
        mapping = {old: new_id() for old in inside}
        if copies is not None:
            copies.update(mapping)
        root_set = set(roots)
        taken = {n.name for n in self.children(parent, project)}
        # ``descendants`` lists parents before their children, so a new parent exists first.
        for old in inside:
            src = self.nodes[old]
            is_root = old in root_set
            name = free_name(src.name, taken) if is_root else src.name
            if is_root:
                taken.add(name)
            common: dict[str, Any] = {
                "id": mapping[old],
                "name": name,
                "project": project,
                "parent": parent if is_root else mapping[src.parent],  # type: ignore[index]
                "position": positions[old] if is_root else src.position.model_copy(),
            }
            if isinstance(src, AgentNode):
                fields = copy.deepcopy({k: getattr(src, k) for k in COPIED_AGENT_FIELDS})
                if agent_fields is not None:
                    fields.update(agent_fields(src))
                node: AnyNode = AgentNode(**common, **fields)
            else:
                node = GroupNode(
                    **common,
                    skills=list(src.skills),
                    agent_cli=src.agent_cli,
                    model=src.model,
                    thinking=src.thinking,
                )
            self.add_node(node)

        # Edges inside copied groups, and edges at a level between two copied roots.
        groups = {n for n in inside if isinstance(self.nodes[n], GroupNode)}

        def between_roots(edge: Edge) -> bool:
            ends = [edge.a, edge.b]
            return all(isinstance(ep, NodeEndpoint) and ep.node in root_set for ep in ends)

        channel_map: dict[str, Channel] = {}
        for edge in list(self.edges.values()):
            if edge.scope not in groups and not between_roots(edge):
                continue
            original = self.channels.get(edge.channel)
            if original is None or original.peer_project:
                continue  # cross-project channels stay with their projects
            channel = channel_map.get(edge.channel)
            if channel is None:
                channel = Channel(
                    id=new_id(),
                    name=original.name,
                    kind=original.kind,
                    opened_by=mapping.get(original.opened_by or ""),
                    project=project,
                    options=original.options.model_copy(deep=True),
                )
                channel_map[edge.channel] = channel
                self.channels[channel.id] = channel

            def end(ep: Endpoint, cid: str = channel.id) -> Endpoint:
                if isinstance(ep, NodeEndpoint):
                    return NodeEndpoint(node=mapping[ep.node])
                return PortEndpoint(port=cid)

            scope = mapping[edge.scope] if edge.scope in groups else parent  # type: ignore[index]
            self._put_edge(scope, end(edge.a), end(edge.b), channel.id)
        self.cleanup()
        # The copied channels that survived get a name free in the project.
        for channel in channel_map.values():
            if channel.id not in self.channels:
                continue
            others = {
                c.name
                for c in self.channels.values()
                if c.project == project and c.id != channel.id
            }
            if channel.name in others:
                if re.fullmatch(r"[A-Z]+", channel.name):
                    index = 0
                    while channel_name(index) in others:
                        index += 1
                    channel.name = channel_name(index)
                else:
                    channel.name = free_name(channel.name, others)
        return [mapping[r] for r in roots]

    def assign_projects(self, default: str) -> None:
        """Give nodes and channels without a project one: a node its parent's (else
        ``default``), a channel the project of its first node end (else ``default``)."""
        for node in sorted(self.nodes.values(), key=lambda n: len(self.ancestors(n.id))):
            if not node.project:
                parent = self.nodes.get(node.parent) if node.parent else None
                node.project = parent.project if parent and parent.project else default
        for channel in self.channels.values():
            if channel.project:
                continue
            project = default
            for edge in self.edges_of_channel(channel.id):
                ends = [edge.a, edge.b]
                nodes = [self.nodes.get(ep.node) for ep in ends if isinstance(ep, NodeEndpoint)]
                found = [n.project for n in nodes if n is not None and n.project]
                if edge.scope in self.nodes and self.nodes[edge.scope].project:
                    found.append(self.nodes[edge.scope].project)
                if found:
                    project = found[0]
                    break
            channel.project = project


def apply_channel_options(state: GraphState, channel: Channel, changes: dict) -> Channel:
    """Set channel options (PLAN.md 11.9); ``changes`` holds only the options to change."""
    changes = dict(changes)
    paused = changes.pop("paused", None)
    merged = {**channel.options.model_dump(), **changes, "paused": channel.options.paused}
    channel.options = ChannelOptions.model_validate(merged)
    if paused is not None:
        channel.set_paused(bool(paused))
    return channel


def iter_agents(state: GraphState) -> Iterable[AgentNode]:
    return (n for n in state.nodes.values() if isinstance(n, AgentNode))
