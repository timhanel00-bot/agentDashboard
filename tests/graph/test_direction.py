"""One-way channels (PLAN.md 11.9): who reaches whom, and rewiring keeps the direction."""

from agent_dashboard.domain.graph import (
    AgentNode,
    Channel,
    GroupNode,
    NodeEndpoint,
    PortEndpoint,
)
from agent_dashboard.graph.core import GraphState, apply_channel_options


def N(x):
    return NodeEndpoint(node=x)


def P(c):
    return PortEndpoint(port=c)


def make(*agents, groups=()):
    s = GraphState()
    for gid, parent in groups:
        s.add_node(GroupNode(id=gid, name=gid, parent=parent))
    for aid, parent in agents:
        s.add_node(AgentNode(id=aid, name=aid, parent=parent))
    return s


def one_way(s, cid):
    apply_channel_options(s, s.channels[cid], {"direction": "one_way"})


def test_two_way_reaches_every_member():
    s = make(("a", None), ("b", None), ("c", None))
    e = s.add_edge(None, N("a"), N("b"))
    s.add_edge(None, N("c"), N("b"), channel_id=e.channel)
    assert s.recipients_from(e.channel, "b") == {"a", "c"}
    assert s.recipients_from(e.channel, "a") == {"b", "c"}


def test_one_way_follows_a_to_b_and_never_through_an_agent():
    s = make(("a", None), ("b", None), ("c", None))
    e = s.add_edge(None, N("a"), N("b"))
    s.add_edge(None, N("b"), N("c"), channel_id=e.channel)
    one_way(s, e.channel)
    assert s.recipients_from(e.channel, "a") == {"b"}  # not c: b is no relay
    assert s.recipients_from(e.channel, "b") == {"c"}
    assert s.recipients_from(e.channel, "c") == set()


def test_edges_that_disagree_each_count():
    s = make(("a", None), ("b", None))
    e = s.add_edge(None, N("a"), N("b"))
    one_way(s, e.channel)
    # On a one-way channel the reverse edge is a different edge, so both directions exist.
    s.add_edge(None, N("b"), N("a"), channel_id=e.channel)
    assert len(s.edges) == 2
    assert s.recipients_from(e.channel, "a") == {"b"}
    assert s.recipients_from(e.channel, "b") == {"a"}


def test_flip_reverses_every_edge():
    s = make(("x", None), ("m1", "g"), ("m2", "g"), groups=[("g", None)])
    e = s.add_edge(None, N("x"), N("g"))
    s.add_edge("g", P(e.channel), N("m1"))
    s.add_edge("g", P(e.channel), N("m2"))
    one_way(s, e.channel)
    # Into a group whose port is wired to several members: all of them receive.
    assert s.recipients_from(e.channel, "x") == {"m1", "m2"}
    assert s.recipients_from(e.channel, "m1") == set()  # no edge leads out of the group
    s.flip(e.channel)
    assert s.recipients_from(e.channel, "x") == set()
    assert s.recipients_from(e.channel, "m1") == {"x"}  # not m2: flow leaves through the port


def test_mixed_inner_wiring():
    s = make(("x", None), ("m1", "g"), ("m2", "g"), groups=[("g", None)])
    e = s.add_edge(None, N("x"), N("g"))
    s.add_edge("g", P(e.channel), N("m1"))
    s.add_edge("g", N("m2"), P(e.channel))
    one_way(s, e.channel)
    # x -> g enters to m1; m2 -> port leaves the group and reaches g's outer end, which leads
    # to nothing (g is the target end outside), so m2 reaches nobody.
    assert s.recipients_from(e.channel, "x") == {"m1"}
    assert s.recipients_from(e.channel, "m2") == set()


def test_unwired_dynamic_group():
    s = make(("x", None), ("m1", "g"), ("m2", "g"), groups=[("g", None)])
    ch = s.connect("x", "g", kind="dynamic", opened_by="x")
    one_way(s, ch.id)
    assert s.recipients_from(ch.id, "x") == {"m1", "m2"}
    assert s.recipients_from(ch.id, "m1") == set()
    s.flip(ch.id)
    assert s.recipients_from(ch.id, "m1") == {"x"}


def test_connect_is_oriented_from_a_to_b_through_ports():
    s = make(("a", "g"), ("b", "h"), groups=[("g", None), ("h", None)])
    ch = s.connect("a", "b")
    one_way(s, ch.id)
    assert s.recipients_from(ch.id, "a") == {"b"}
    assert s.recipients_from(ch.id, "b") == set()


def test_moves_and_dissolve_keep_the_direction():
    s = make(("a", None), ("b", None), ("c", None))
    e = s.add_edge(None, N("a"), N("b"))
    one_way(s, e.channel)
    cid = e.channel
    g = s.stack("b", "c")  # b into a new group with c: a -> g, port -> b
    assert s.recipients_from(cid, "a") == {"b"} and s.recipients_from(cid, "b") == set()
    s.move("a", g)  # a joins b's group: the port disappears, a -> b inside
    assert s.recipients_from(cid, "a") == {"b"} and s.recipients_from(cid, "b") == set()
    s.move("a", None)  # back out: a -> g outside, port -> b inside
    assert s.recipients_from(cid, "a") == {"b"} and s.recipients_from(cid, "b") == set()
    s.move("b", None)  # g is left with c only and dissolves
    assert "g" not in s.nodes
    assert s.recipients_from(cid, "a") == {"b"} and s.recipients_from(cid, "b") == set()
    # And the source end moving into a group: b <- a becomes g' -> b outside, a -> port inside.
    g2 = s.stack("a", "c")
    assert s.recipients_from(cid, "a") == {"b"} and s.recipients_from(cid, "b") == set()
    s.dissolve(g2)
    assert s.recipients_from(cid, "a") == {"b"} and s.recipients_from(cid, "b") == set()


def test_paused_and_open_stay_in_step():
    old = Channel.model_validate({"id": "c", "name": "A", "open": False})
    assert old.options.paused and not old.open  # a stored closed channel migrates to paused
    fresh = Channel.model_validate({"id": "c", "name": "A"})
    assert fresh.options.model_dump() == {
        "direction": "both",
        "files": True,
        "max_file_mb": 20,
        "paused": False,
    }
    fresh.set_paused(True)
    assert not fresh.open
    # An open record: unknown options survive a round trip.
    kept = Channel.model_validate({"id": "c", "name": "A", "options": {"later": 3}})
    assert kept.model_dump()["options"]["later"] == 3
