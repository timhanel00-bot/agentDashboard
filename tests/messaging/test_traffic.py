"""Messages are counted per edge, for the colours on the canvas."""

from agent_dashboard.domain.graph import NodeEndpoint
from agent_dashboard.graph.core import apply_channel_options


def counts(net):
    """Counts by the names of an edge's ends."""
    state = net.s.graph.load()

    def name(edge, ep):
        return state.nodes[ep.node].name if isinstance(ep, NodeEndpoint) else "port"

    project = next(iter(state.nodes.values())).project
    return {
        f"{name(e, e.a)}-{name(e, e.b)}": n
        for id, n in net.router.traffic.counts(project).items()
        for e in [state.edges[id]]
    }


async def test_counts_the_edges_on_the_way(net):
    x, y = net.agent("x"), net.agent("y")
    g = net.group("team")
    m1, m2 = net.agent("m1", parent=g.id), net.agent("m2", parent=g.id)
    channel = net.edge(x.id, g.id)
    net.edge(("port", channel.id), m1.id, scope=g.id)
    net.edge(("port", channel.id), m2.id, scope=g.id)
    net.edge(x.id, y.id)
    await net.start(x, y, m1, m2)
    assert counts(net) == {}
    events = []
    net.s.bus.subscribe("traffic", lambda e: events.append(e.data["edges"]))
    net.router.send(x.id, "m1", "only you")
    assert counts(net) == {"x-team": 1, "port-m1": 1}
    net.router.send(m1.id, "m2", "stays inside")
    assert counts(net) == {"x-team": 1, "port-m1": 2, "port-m2": 1}
    net.router.send(x.id, channel.name, "to all, each edge once", to_all=True)
    assert counts(net) == {"x-team": 2, "port-m1": 3, "port-m2": 2}
    assert sorted(events[-1].values()) == [2, 2, 3]
    # Messages from and to the user go over no edge.
    net.router.send("user", channel.id, "hello")
    net.router.send(x.id, "user", "hello")
    assert len(events) == 3


async def test_one_way_and_deleted_edges(net):
    a, b = net.agent("a"), net.agent("b")
    channel = net.edge(a.id, b.id)
    net.s.graph.mutate(
        lambda s: apply_channel_options(s, s.channels[channel.id], {"direction": "one_way"})
    )
    await net.start(a, b)
    net.router.send(a.id, "b", "go")
    assert counts(net) == {"a-b": 1}
    edge = next(iter(net.s.graph.load().edges))
    net.s.graph.mutate(lambda s: s.remove_edge(edge))
    assert not net.s.store.query("SELECT 1 FROM edge_traffic WHERE edge != ''")


async def test_dynamic_channels_do_not_take_part(net):
    a, b = net.agent("a"), net.agent("b")
    net.s.graph.mutate(lambda s: s.connect(a.id, b.id, kind="dynamic", opened_by=a.id))
    await net.start(a, b)
    net.router.send(a.id, "b", "go")
    assert counts(net) == {}


async def test_earlier_messages_are_counted_once(net):
    a, b = net.agent("a"), net.agent("b")
    net.edge(a.id, b.id)
    await net.start(a, b)
    net.router.send(a.id, "b", "one")
    net.router.send(b.id, "a", "two")
    net.s.store.execute("DELETE FROM edge_traffic")
    for _ in range(2):
        net.router.traffic.backfill()
        assert counts(net) == {"a-b": 2}


async def test_reset_starts_at_zero_and_keeps_the_messages(net):
    a, b = net.agent("a"), net.agent("b")
    net.edge(a.id, b.id)
    other = net.s.projects.create("other")
    net.router.traffic.backfill()  # as at every start
    await net.start(a, b)
    net.router.send(a.id, "b", "one")
    events = []
    net.s.bus.subscribe("traffic", lambda e: events.append(e.data))
    net.router.traffic.reset(other.id)
    assert counts(net) == {"a-b": 1}
    net.router.traffic.reset(a.project)
    edge = next(iter(net.s.graph.load().edges))
    assert events[-1] == {"project": a.project, "edges": {edge: 0}}
    assert counts(net) == {} and len(net.router.messages()) == 1
    net.router.traffic.backfill()  # the next start does not count the old ones again
    assert counts(net) == {}
    net.router.send(b.id, "a", "two")
    assert counts(net) == {"a-b": 1}


def test_reset_over_the_api(client):
    project = client.get("/api/projects").json()[0]["id"]
    assert client.delete(f"/api/projects/{project}/traffic").status_code == 204
    assert client.delete("/api/projects/nope/traffic").status_code == 404
