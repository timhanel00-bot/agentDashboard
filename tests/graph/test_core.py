import pytest

from agent_dashboard.domain.graph import AgentNode, GroupNode, NodeEndpoint, PortEndpoint
from agent_dashboard.graph.core import GraphError, GraphState, channel_name, ep_key


def N(node_id):
    return NodeEndpoint(node=node_id)


def P(channel_id):
    return PortEndpoint(port=channel_id)


def make(*agents, groups=()):
    state = GraphState()
    for gid, parent in groups:
        state.add_node(GroupNode(id=gid, name=gid, parent=parent))
    for spec in agents:
        aid, parent = spec if isinstance(spec, tuple) else (spec, None)
        state.add_node(AgentNode(id=aid, name=aid, parent=parent))
    return state


def edge_set(state):
    """Edges as comparable tuples (scope, channel, {endpoint keys})."""
    return {
        (e.scope, e.channel, frozenset({ep_key(e.a), ep_key(e.b)})) for e in state.edges.values()
    }


def test_channel_names():
    assert [channel_name(i) for i in (0, 1, 25, 26, 27)] == ["A", "B", "Z", "AA", "AB"]


def test_add_edge_creates_named_channel_and_members():
    s = make("x", "y", "z")
    e1 = s.add_edge(None, N("x"), N("y"))
    e2 = s.add_edge(None, N("y"), N("z"))
    assert s.channels[e1.channel].name == "A"
    assert s.channels[e2.channel].name == "B"
    assert s.resolve_members(e1.channel) == {"x", "y"}
    s.add_edge(None, N("x"), N("z"), channel_id=e1.channel)
    assert s.resolve_members(e1.channel) == {"x", "y", "z"}
    assert sorted(s.channels_of("z")) == sorted([e1.channel, e2.channel])


def test_add_edge_validation():
    s = make("x", ("y", "g"), groups=[("g", None)])
    with pytest.raises(GraphError):
        s.add_edge(None, N("x"), N("x"))
    with pytest.raises(GraphError):
        s.add_edge(None, N("x"), N("y"))  # y is not a child of the top level
    with pytest.raises(GraphError):
        s.add_edge("g", P("nochannel"), N("y"))  # port does not exist
    assert s.channels == {}  # the failed attempts leave no stray channel


def test_ports_and_membership_through_groups():
    s = make("x", ("a", "g"), ("b", "g"), ("c", "h"), groups=[("g", None), ("h", "g")])
    edge = s.add_edge(None, N("x"), N("g"))
    cid = edge.channel
    assert [p.channel for p in s.ports("g")] == [cid]
    assert s.ports("g")[0].connected is False
    assert s.resolve_members(cid) == {"x"}  # unconnected port delivers to nobody
    s.add_edge("g", P(cid), N("a"))
    s.add_edge("g", P(cid), N("h"))
    assert s.ports("g")[0].connected is True
    assert s.ports("h")[0].connected is False
    assert s.resolve_members(cid) == {"x", "a"}
    s.add_edge("h", P(cid), N("c"))
    assert s.resolve_members(cid) == {"x", "a", "c"}


def test_removing_outer_edge_cascades_to_port_edges():
    s = make("x", ("a", "g"), ("b", "g"), groups=[("g", None)])
    cid = s.add_edge(None, N("x"), N("g")).channel
    inner = s.add_edge("g", P(cid), N("a"))
    outer = next(e for e in s.edges.values() if e.scope is None)
    s.remove_edge(outer.id)
    assert inner.id not in s.edges
    assert cid not in s.channels


def test_dynamic_channel_to_group_addresses_all_agents():
    s = make("x", ("a", "g"), ("b", "h"), groups=[("g", None), ("h", "g")])
    ch = s.new_channel(kind="dynamic", opened_by="x")
    s.add_edge(None, N("x"), N("g"), channel_id=ch.id)
    assert s.resolve_members(ch.id) == {"x", "a", "b"}


def test_levels_and_scope():
    s = make("x", "y", ("a", "g"), ("b", "h"), ("c", "g"), groups=[("g", None), ("h", "g")])
    assert s.levels() == {"g": 0, "h": 1, "x": 0, "y": 0, "a": 1, "b": 2, "c": 1}
    assert s.scope("x") == {"y", "g", "a", "h", "b", "c"}
    assert s.scope("a") == {"c", "h", "b"}
    assert s.scope("b") == set()
    assert s.in_scope("x", "b") and not s.in_scope("a", "x")


def test_connect_routes_through_ports():
    s = make("x", ("a", "g"), ("b", "h"), groups=[("g", None), ("h", "g")])
    ch = s.connect("x", "b", kind="dynamic", opened_by="x")
    assert edge_set(s) == {
        (None, ch.id, frozenset({("node", "x"), ("node", "g")})),
        ("g", ch.id, frozenset({("port", ch.id), ("node", "h")})),
        ("h", ch.id, frozenset({("port", ch.id), ("node", "b")})),
    }
    assert s.resolve_members(ch.id) == {"x", "b"}
    with pytest.raises(GraphError):
        s.connect("g", "b")


def test_stack_two_agents_rewrites_edges():
    s = make("x", "y", "z")
    cid = s.add_edge(None, N("x"), N("z")).channel  # x -- z
    gid = s.stack("x", "y")
    assert s.nodes[gid].parent is None
    assert s.nodes["x"].parent == gid and s.nodes["y"].parent == gid
    # x -- z became z -- G (outer) plus port -- x (inner)
    assert edge_set(s) == {
        (None, cid, frozenset({("node", "z"), ("node", gid)})),
        (gid, cid, frozenset({("port", cid), ("node", "x")})),
    }
    assert s.resolve_members(cid) == {"x", "z"}


def test_edge_between_new_members_stays_inside():
    s = make("x", "y")
    cid = s.add_edge(None, N("x"), N("y")).channel
    gid = s.stack("x", "y")
    # y moved first: x -- G outer + port -- y; then x moves in through its edge to G.
    assert s.resolve_members(cid) == {"x", "y"}
    assert all(e.scope == gid for e in s.edges.values())
    assert s.ports(gid) == []


def test_drop_onto_group_moves_into_group():
    s = make("x", "y", "z")
    gid = s.stack("x", "y")
    cid = s.add_edge(None, N("z"), N(gid)).channel
    s.add_edge(gid, P(cid), N("x"))
    assert s.stack("z", gid) == gid
    assert s.nodes["z"].parent == gid
    # z took over the outside role of the vanished port: z -- x inside.
    assert edge_set(s) == {(gid, cid, frozenset({("node", "z"), ("node", "x")}))}
    assert s.resolve_members(cid) == {"x", "z"}


def test_move_out_dissolves_group_and_keeps_channels():
    s = make("x", "y", "z")
    cid = s.add_edge(None, N("x"), N("z")).channel
    gid = s.stack("x", "y")
    inner = s.add_edge(gid, N("x"), N("y")).channel
    s.move("y", None)  # group left with one member dissolves
    assert gid not in s.nodes
    assert s.nodes["x"].parent is None and s.nodes["y"].parent is None
    assert s.resolve_members(cid) == {"x", "z"}
    assert s.resolve_members(inner) == {"x", "y"}
    assert all(e.scope is None for e in s.edges.values())


def test_move_out_through_port_keeps_membership():
    s = make("z", ("a", "g"), ("b", "g"), ("c", "g"), groups=[("g", None)])
    cid = s.add_edge(None, N("z"), N("g")).channel
    s.add_edge("g", P(cid), N("a"))
    s.add_edge("g", P(cid), N("b"))
    s.move("a", None)
    assert s.nodes["a"].parent is None
    assert s.resolve_members(cid) == {"z", "a", "b"}


def test_move_across_levels_and_into_nested_group():
    s = make(
        ("a", "g"),
        ("b", "g"),
        ("c", "g"),
        ("d", "h"),
        ("e", "h"),
        groups=[("g", None), ("h", None)],
    )
    cid = s.add_edge("g", N("a"), N("b")).channel
    s.move("a", "h")
    assert s.nodes["a"].parent == "h"
    assert s.resolve_members(cid) == {"a", "b"}
    # Route: g <- port -- b ; top: g -- h ; h: port -- a
    assert edge_set(s) == {
        ("g", cid, frozenset({("port", cid), ("node", "b")})),
        (None, cid, frozenset({("node", "g"), ("node", "h")})),
        ("h", cid, frozenset({("port", cid), ("node", "a")})),
    }


def test_move_group_into_itself_is_refused():
    s = make(("a", "g"), ("b", "h"), groups=[("g", None), ("h", "g")])
    with pytest.raises(GraphError):
        s.move("g", "h")
    with pytest.raises(GraphError):
        s.stack("g", "a")


def test_remove_node_removes_subtree_and_edges():
    s = make("x", ("a", "g"), ("b", "g"), groups=[("g", None)])
    cid = s.add_edge(None, N("x"), N("g")).channel
    s.add_edge("g", P(cid), N("a"))
    removed = s.remove_node("g")
    assert set(removed) == {"g", "a", "b"}
    assert s.edges == {} and s.channels == {}


def test_dissolve_without_inner_wiring_joins_outer_endpoints():
    s = make("x", "z", ("a", "g"), ("b", "g"), groups=[("g", None)])
    cid = s.add_edge(None, N("x"), N("g")).channel
    s.add_edge(None, N("z"), N("g"), channel_id=cid)
    s.dissolve("g")
    assert edge_set(s) == {(None, cid, frozenset({("node", "x"), ("node", "z")}))}
