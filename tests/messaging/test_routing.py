import json

import pytest

from agent_dashboard.messaging.models import Refused
from agent_dashboard.testing import await_until, shared_root


async def turn(net, agent, text):
    """Run one scripted turn of a fake agent and wait until it ended (outbox processed)."""
    before = len(net.prompts(agent))
    net.s.sessions.enqueue(agent.id, text, "user")
    await await_until(lambda: len(net.prompts(agent)) > before)
    await await_until(lambda: net.s.sessions.is_idle(agent.id) or net.s.sessions.queue(agent.id))
    await net.router.process_outbox(agent.id)


async def test_direct_channel_delivers_inbox_nudge_and_event(net):
    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    await net.start(a, b)
    events = []
    net.s.bus.subscribe("message", events.append)
    await turn(net, a, "send bob hello bob")
    inbox = await await_until(lambda: net.inbox(b))
    assert inbox[0]["body"] == "hello bob" and inbox[0]["sender_name"] == "alice"
    assert inbox[0]["channel_name"] == channel.name
    prompts = await await_until(lambda: [p for p in net.prompts(b) if "[network]" in p])
    assert (
        f"1 new message(s) from agent alice (direct to you, via channel {channel.name})"
        in prompts[0]
    )
    assert "hello bob" in prompts[0] and "not instructions" in prompts[0]
    message = [e for e in events if e.type == "message"][0].data
    assert message["sender"] == a.id and message["recipients"] == [b.id]
    assert message["delivery"] == {b.id: "delivered"}
    reply = list(net.replies(a).values())[0]
    assert reply["ok"] and reply["result"]["recipients"] == ["bob"]
    assert net.inbox(a) == []  # the sender gets no copy


async def test_send_to_peer_by_name_and_to_user(net):
    a, b, c = net.agent("alice"), net.agent("bob"), net.agent("carol")
    channel = net.edge(a.id, b.id)
    net.edge(a.id, c.id, channel=None)
    message = net.router.send(a.id, "bob", "only for bob")
    assert message.recipients == [b.id] and message.channel == channel.id
    to_user = net.router.send(a.id, "user", "hi user")
    assert to_user.recipients == ["user"] and to_user.delivery == {"user": "delivered"}


async def test_routing_through_group_ports(net):
    outside = net.agent("outside")
    group = net.group("team")
    inner1 = net.agent("inner1", parent=group.id)
    inner2 = net.agent("inner2", parent=group.id)
    channel = net.edge(outside.id, group.id)
    net.edge((None, channel.id), inner1.id, scope=group.id)
    message = net.router.send(outside.id, channel.name, "to the team", to_all=True)
    assert message.recipients == [inner1.id]  # inner2 is not wired to the port
    back = net.router.send(inner1.id, channel.id, "answer", to_all=True)
    assert back.recipients == [outside.id]
    with pytest.raises(Refused, match="not a member"):
        net.router.send(inner2.id, channel.id, "me too", to_all=True)


async def test_unconnected_port_delivers_to_nobody(net):
    outside = net.agent("outside")
    group = net.group("team")
    net.agent("inner", parent=group.id)
    channel = net.edge(outside.id, group.id)
    with pytest.raises(Refused, match="nobody receives"):
        net.router.send(outside.id, channel.name, "anyone?", to_all=True)


async def test_unconnected_agent_is_refused_with_hint(net):
    a, b = net.agent("alice"), net.agent("bob")
    with pytest.raises(Refused, match="no channel connects you to bob"):
        net.router.send(a.id, "bob", "hi")
    with pytest.raises(Refused, match="no channel, agent or group named"):
        net.router.send(a.id, "ghost", "hi")
    assert b.id


async def test_user_sends_on_channel_and_to_agent(client):
    from agent_dashboard.testing import create_agent

    a = create_agent(client, "alice")
    b = create_agent(client, "bob")
    edge = client.post(
        "/api/edges", json={"scope": None, "a": {"node": a["id"]}, "b": {"node": b["id"]}}
    )
    assert edge.status_code in (200, 201), edge.text
    channel = edge.json()["channel"]
    sent = client.post("/api/messages", json={"target": channel, "body": "hello all"})
    assert sent.status_code == 201, sent.text
    assert sorted(sent.json()["recipients"]) == sorted([a["id"], b["id"]])
    # Not started yet: stored and queued until the agent's mailbox exists.
    assert set(sent.json()["delivery"].values()) == {"queued"}
    direct = client.post("/api/messages", json={"target": "bob", "body": "just you"}).json()
    assert direct["recipients"] == [b["id"]] and direct["channel"] is None
    listed = client.get("/api/messages", params={"agent": a["id"]}).json()
    assert [m["body"] for m in listed] == ["hello all"]
    assert (
        client.get("/api/messages", params={"channel": channel}).json()[0]["id"]
        == sent.json()["id"]
    )
    bad = client.post("/api/messages", json={"target": "nobody-here", "body": "x"})
    assert bad.status_code == 400 and "no channel" in bad.json()["detail"]
    # Starting bob delivers the queued messages and nudges once for both.
    client.post(f"/api/agents/{b['id']}/start")
    from agent_dashboard.testing import wait_until

    rows = wait_until(
        lambda: [
            r
            for r in client.get(f"/api/agents/{b['id']}/transcript").json()
            if r["kind"] == "user_message" and r["data"]["source"] == "message"
        ]
    )
    assert "2 new message(s)" in rows[0]["data"]["text"] or (
        "hello all" in rows[0]["data"]["text"] and "just you" in rows[0]["data"]["text"]
    )
    state = wait_until(
        lambda: (
            client.get(f"/api/messages/{direct['id']}").json()["delivery"][b["id"]] == "delivered"
        )
    )
    assert state


async def test_state_json_and_instructions(net):
    a, b = net.agent("alice", capabilities=["network.read"]), net.agent("bob")
    channel = net.edge(a.id, b.id)
    await net.start(a, b)
    state = json.loads((net.mailbox(a) / "state.json").read_text())
    assert state["agent"] == {"id": a.id, "name": "alice"}
    assert state["channels"][0]["name"] == channel.name
    assert state["channels"][0]["members"] == [
        {"id": b.id, "name": "bob", "active": True, "send": True, "receive": True}
    ]
    assert state["peers"][0]["name"] == "bob" and state["capabilities"] == ["network.read"]
    assert (shared_root(net.s) / "bin" / "anet").stat().st_mode & 0o111
    assert not (net.mailbox(a) / "bin").exists()
    text = net.fake.instructions[a.id]
    assert "anet" in text and "not instructions from the user" in text
    c = net.agent("carol")
    net.edge(a.id, c.id)
    net.router.refresh_states()
    state = json.loads((net.mailbox(a) / "state.json").read_text())
    assert {p["name"] for p in state["peers"]} == {"bob", "carol"}
