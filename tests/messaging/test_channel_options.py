"""Channel options in the router (PLAN.md 11.9): direction, paused, files."""

import json

import pytest

from agent_dashboard.domain.graph import NodeEndpoint
from agent_dashboard.graph.core import apply_channel_options
from agent_dashboard.messaging.models import Refused


def set_options(net, channel, **options):
    net.s.graph.mutate(lambda s: apply_channel_options(s, s.channels[channel.id], options))


async def test_one_way_refuses_the_receiving_end_with_a_way_out(net):
    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    set_options(net, channel, direction="one_way")
    await net.start(a, b)
    message = net.router.send(a.id, "bob", "work item")
    assert message.recipients == [b.id]
    for target in ("alice", channel.name, channel.id):
        with pytest.raises(Refused) as exc:
            net.router.send(b.id, target, "back", to_all=True)
        text = str(exc.value)
        assert "one-way" in text and "anet send user" in text, text
    # A reply names the channel the message came on.
    with pytest.raises(Refused, match=f"reached you on one-way channel {channel.name}"):
        net.router.send(b.id, "alice", "thanks", reply_to=message.id)
    # The user is always reachable, and flipping turns the direction around.
    assert net.router.send(b.id, "user", "done").recipients == ["user"]
    net.s.graph.mutate(lambda s: s.flip(channel.id))
    assert net.router.send(b.id, "alice", "now I talk").recipients == [a.id]
    with pytest.raises(Refused, match="one-way"):
        net.router.send(a.id, "bob", "and I listen")


async def test_one_way_through_a_group_port(net):
    x = net.agent("x")
    g = net.group("team")
    m1, m2 = net.agent("m1", parent=g.id), net.agent("m2", parent=g.id)
    channel = net.edge(x.id, g.id)
    net.edge(("port", channel.id), m1.id, scope=g.id)
    net.edge(("port", channel.id), m2.id, scope=g.id)
    set_options(net, channel, direction="one_way")
    await net.start(x, m1, m2)
    assert sorted(net.router.send(x.id, channel.name, "to all", to_all=True).recipients) == sorted(
        [m1.id, m2.id]
    )
    assert net.router.send(x.id, "team", "to the group", to_all=True).recipients == sorted(
        [m1.id, m2.id]
    )
    with pytest.raises(Refused, match="one-way"):
        net.router.send(m1.id, "x", "up")
    # m1 and m2 share the channel but neither reaches the other (flow enters through the port).
    with pytest.raises(Refused):
        net.router.send(m1.id, "m2", "sideways")
    state = json.loads((net.mailbox(m1) / "state.json").read_text())
    peer_x = next(p for p in state["peers"] if p["name"] == "x")
    assert peer_x["send"] is False and peer_x["receive"] is True and peer_x["files"] is False
    assert state["channels"][0]["direction"] == "one_way"


async def test_paused_channel_delivers_nothing(net):
    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    set_options(net, channel, paused=True)
    assert not net.s.graph.load().channels[channel.id].open
    await net.start(a, b)
    with pytest.raises(Refused, match="paused by the user"):
        net.router.send(a.id, channel.name, "hi", to_all=True)
    with pytest.raises(Refused, match="paused by the user"):
        net.router.send(a.id, "bob", "hi")
    with pytest.raises(Refused, match="paused"):
        net.router.send("user", channel.name, "hi")
    set_options(net, channel, paused=False)
    assert net.router.send(a.id, "bob", "hi").recipients == [b.id]


async def test_coordinator_does_not_open_around_a_one_way_channel(net):
    boss = net.agent("boss", options={"coordinator": True})
    worker = net.agent("worker")
    other = net.agent("other")
    channel = net.edge(worker.id, boss.id)
    set_options(net, channel, direction="one_way")
    await net.start(boss, worker, other)
    with pytest.raises(Refused, match="one-way"):
        net.router.send(boss.id, "worker", "do this")
    # Without any channel in the way, the coordinator's reach still opens one (default options).
    message = net.router.send(boss.id, "other", "hello")
    opened = net.s.graph.load().channels[message.channel]
    assert opened.kind == "dynamic" and opened.options.direction == "both"


async def test_dynamic_channel_set_one_way_is_enforced(net):
    boss = net.agent("boss", options={"coordinator": True})
    worker = net.agent("worker")
    await net.start(boss, worker)
    first = net.router.send(boss.id, "worker", "hello")
    channel = net.s.graph.load().channels[first.channel]
    net.s.graph.mutate(lambda s: s.flip(channel.id))
    set_options(net, channel, direction="one_way")
    with pytest.raises(Refused, match="one-way"):
        net.router.send(boss.id, "worker", "again")
    assert net.router.send(worker.id, "boss", "report").recipients == [boss.id]


def test_channel_api_options_and_flip(client):
    from agent_dashboard.testing import create_agent

    a, b = create_agent(client, name="a"), create_agent(client, name="b")
    edge = client.post("/api/edges", json={"a": {"node": a["id"]}, "b": {"node": b["id"]}}).json()
    cid = edge["channel"]
    r = client.patch(
        f"/api/channels/{cid}",
        json={"options": {"direction": "one_way", "files": False, "max_file_mb": 5}},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["options"] == {
        "direction": "one_way",
        "files": False,
        "max_file_mb": 5,
        "paused": False,
    }
    r = client.patch(f"/api/channels/{cid}", json={"options": {"paused": True}, "flip": True})
    body = r.json()
    assert body["options"]["paused"] and not body["open"] and body["options"]["files"] is False
    flipped = next(e for e in client.get("/api/network").json()["edges"] if e["channel"] == cid)
    assert flipped["a"] == {"node": b["id"]} and flipped["b"] == {"node": a["id"]}
    r = client.patch(f"/api/channels/{cid}", json={"open": True})
    assert r.json()["options"]["paused"] is False
    r = client.patch(f"/api/channels/{cid}", json={"options": {"direction": "sideways"}})
    assert r.status_code == 422
    r = client.patch(f"/api/channels/{cid}", json={"options": {"max_file_mb": 0}})
    assert r.status_code == 422


async def test_manager_configures_a_channel_in_scope(services, net):
    manager = net.agent("manager", options={"manager": True})
    a, b = net.agent("a"), net.agent("b")
    channel = net.edge(a.id, b.id)
    control = services.get("control")
    result = await control.handle(
        manager.id, "channels.configure", {"channel": channel.name, "direction": "one_way"}
    )
    assert result["options"]["direction"] == "one_way"
    plain = net.agent("plain")
    with pytest.raises(Exception, match="channels.manage"):
        await control.handle(plain.id, "channels.configure", {"channel": channel.name})
    g = net.group("g")
    inner = net.agent("inner", parent=g.id)
    sub = net.agent("sub", parent=g.id, options={"manager": True})
    with pytest.raises(Exception, match="outside your scope"):
        await control.handle(sub.id, "channels.configure", {"channel": channel.name, "flip": True})
    assert inner  # inside g; the outer channel a-b is beyond sub's scope


async def test_files_option_off_refuses_files(net, tmp_path):
    from agent_dashboard.messaging.attachments import OutboxFiles
    from agent_dashboard.messaging.mailbox import Mailbox

    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    set_options(net, channel, files=False)
    await net.start(a, b)
    box = Mailbox(net.mailbox(a))
    staged = net.mailbox(a) / "outbox" / "files" / "e1"
    staged.mkdir(parents=True)
    (staged / "x.txt").write_text("x")
    files = OutboxFiles(box=box, entry_id="e1", names=["x.txt"])
    with pytest.raises(Refused, match="does not allow files"):
        net.router.send(a.id, "bob", "see file", files=files)
    # Text is not restricted by the option.
    assert net.router.send(a.id, "bob", "text only").recipients == [b.id]


def test_edge_endpoints_are_unchanged_by_options(services):
    from agent_dashboard.testing import add_agent

    a, b = add_agent(services, "a"), add_agent(services, "b")
    edge = services.graph.mutate(
        lambda s: s.add_edge(None, NodeEndpoint(node=a.id), NodeEndpoint(node=b.id))
    )
    services.graph.mutate(
        lambda s: apply_channel_options(s, s.channels[edge.channel], {"direction": "one_way"})
    )
    stored = services.graph.load().edges[edge.id]
    assert stored.a == NodeEndpoint(node=a.id) and stored.b == NodeEndpoint(node=b.id)
