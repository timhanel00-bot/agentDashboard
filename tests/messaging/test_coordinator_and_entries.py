import json
import os


def write_raw(net, agent, name, data: bytes):
    outbox = net.mailbox(agent) / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    (outbox / name).write_bytes(data)


def entry(kind, entry_id="e1", **fields):
    base = {"version": 1, "id": entry_id, "kind": kind, "body": "", "args": {}}
    base.update(fields)
    return json.dumps(base).encode()


async def test_coordinator_open_send_close(net):
    boss = net.agent("boss", options={"coordinator": True})
    group = net.group("team")
    deep = net.agent("deep", parent=group.id)
    await net.start(boss, deep)
    events = []
    net.s.bus.subscribe("channel", events.append)
    write_raw(net, boss, "1.json", entry("open", "o1", to="deep"))
    await net.router.process_outbox(boss.id)
    reply = net.replies(boss)["o1"]
    assert reply["ok"], reply
    assert reply["result"]["members"] == ["deep"]
    channel = net.s.graph.load().channels[reply["result"]["channel"]]
    assert channel.kind == "dynamic" and channel.opened_by == boss.id
    assert any(e.type == "channel.created" for e in events)
    msg = net.router.send(boss.id, channel.name, "work on X", to_all=True)
    assert msg.recipients == [deep.id]
    assert net.router.send(deep.id, channel.name, "done", to_all=True).recipients == [boss.id]
    state = json.loads((net.mailbox(boss) / "state.json").read_text())
    assert any(c["name"] == channel.name for c in state["channels"])
    assert {n["name"] for n in state["scope"]} == {"team", "deep"}
    # Only the opener closes it.
    write_raw(net, deep, "2.json", entry("close", "c0", channel=channel.name))
    await net.router.process_outbox(deep.id)
    assert "opened by another agent" in net.replies(deep)["c0"]["error"]["message"]
    write_raw(net, boss, "2.json", entry("close", "c1", channel=channel.name))
    await net.router.process_outbox(boss.id)
    assert net.replies(boss)["c1"]["ok"]
    assert channel.id not in net.s.graph.load().channels


async def test_coordinator_send_to_node_opens_channel_and_group_addresses_all(net):
    boss = net.agent("boss", options={"coordinator": True})
    group = net.group("team")
    one = net.agent("one", parent=group.id)
    two = net.agent("two", parent=group.id)
    msg = net.router.send(boss.id, "team", "hello team", to_all=True)
    assert sorted(msg.recipients) == sorted([one.id, two.id])
    assert net.s.graph.load().channels[msg.channel].kind == "dynamic"


async def test_coordinator_scope_refused(net):
    outer = net.agent("outer")
    group = net.group("team")
    inner = net.agent("inner", parent=group.id, options={"coordinator": True})
    plain = net.agent("plain")
    await net.start(inner, plain)
    write_raw(net, inner, "1.json", entry("open", "o1", to="outer"))
    await net.router.process_outbox(inner.id)
    error = net.replies(inner)["o1"]["error"]
    assert error["kind"] == "refused" and "outside your scope" in error["message"]
    write_raw(net, plain, "1.json", entry("open", "o2", to="outer"))
    await net.router.process_outbox(plain.id)
    assert "for coordinators and managers" in net.replies(plain)["o2"]["error"]["message"]
    assert not net.s.graph.load().channels
    assert outer.id


async def test_hostile_outbox_entries(net, tmp_path):
    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    await net.start(a, b)
    rejected = []
    net.s.bus.subscribe("messaging.rejected", rejected.append)
    outbox = net.mailbox(a) / "outbox"
    secret = tmp_path / "secret.json"
    secret.write_bytes(entry("message", "s1", channel=channel.name, body="stolen"))
    os.symlink(secret, outbox / "link.json")
    (outbox / "big.json").write_bytes(b"{" + b" " * (300 * 1024) + b"}")
    (outbox / "bad.json").write_bytes(b"{not json")
    (outbox / "we ird;rm -rf.json").write_bytes(entry("message", "w1", channel=channel.name))
    (outbox / "dir.json").mkdir()
    os.mkfifo(outbox / "fifo.json")
    # Claims to be bob: the sender comes from the mailbox, so it is alice. Messages are direct
    # (to one agent); the channel only carries them.
    write_raw(net, a, "spoof.json", entry("message", "p1", to="bob", body="x", sender=b.id))
    write_raw(net, a, "wrongtype.json", entry("message", "t1", channel=channel.name, body=5))
    await net.router.process_outbox(a.id)
    msgs = net.router.messages()
    assert [(m.sender, m.body) for m in msgs] == [(a.id, "x")]
    reasons = {e.data["file"]: e.data["reason"] for e in rejected}
    assert reasons["link.json"] == "symlink"
    assert "larger than" in reasons["big.json"]
    assert reasons["bad.json"] == "invalid JSON"
    assert reasons["we ird;rm -rf.json"] == "invalid file name"
    assert reasons["dir.json"] == "not a regular file"
    assert reasons["fifo.json"] == "not a regular file"
    assert "body" in reasons["wrongtype.json"]
    assert "t1" in net.replies(a)  # a parseable id gets a readable reply
    assert secret.exists()  # the symlink target is untouched
    left = sorted(p.name for p in outbox.iterdir())
    assert left == ["rejected"]
    # Replay of an accepted id.
    write_raw(net, a, "again.json", entry("message", "p1", to="bob", body="x"))
    await net.router.process_outbox(a.id)
    assert len(net.router.messages()) == 1
    assert "replayed" in rejected[-1].data["reason"]


async def test_symlinked_outbox_dir_is_not_followed(net, tmp_path):
    a = net.agent("alice")
    await net.start(a)
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.json").write_text("{}")
    outbox = net.mailbox(a) / "outbox"
    for p in outbox.iterdir():
        p.unlink()
    outbox.rmdir()
    os.symlink(victim, outbox)
    await net.router.process_outbox(a.id)
    assert (victim / "keep.json").exists()
    assert outbox.is_dir() and not outbox.is_symlink()
    # Inbox symlink: delivery goes into a fresh real directory, not through the link.
    inbox = net.mailbox(a) / "inbox"
    inbox.rmdir()
    os.symlink(victim, inbox)
    net.router.send("user", "alice", "hi")
    assert sorted(p.name for p in victim.iterdir()) == ["keep.json"]
    assert len(list((net.mailbox(a) / "inbox").glob("*.json"))) == 1


async def test_status_blocker_and_control_without_service(net):
    a = net.agent("alice")
    await net.start(a)
    write_raw(
        net, a, "1.json", entry("status", "s1", body="deep in tests", args={"status": "blocked"})
    )
    write_raw(net, a, "2.json", entry("blocker", "b1", body="need the API token"))
    write_raw(net, a, "3.json", entry("status", "s2", args={"status": "sleeping"}))
    write_raw(net, a, "4.json", entry("control", "c1", args={"operation": "network.read"}))
    await net.router.process_outbox(a.id)
    await net.router.drain()
    replies = net.replies(a)
    assert replies["s1"]["ok"] and net.s.graph.get_agent(a.id).state == "blocked"
    items = net.s.get("attention").list()
    assert [(i.agent, i.kind, i.summary) for i in items] == [
        (a.id, "blocker", "need the API token")
    ]
    assert replies["b1"]["result"]["attention"] == items[0].id
    assert not replies["s2"]["ok"]
    if "control" not in net.s.extras:
        assert replies["c1"]["error"]["kind"] == "unavailable"


async def test_control_service_result_and_errors(net):
    a = net.agent("alice")
    await net.start(a)

    class Denied(Exception):
        pass

    Denied.__name__ = "ControlDenied"

    class FakeControl:
        async def handle(self, agent_id, operation, args):
            if operation == "skills.write":
                raise Denied("missing capability skills.write")
            return {"agent": agent_id, "op": operation, "args": args}

    net.s.extras["control"] = FakeControl()
    write_raw(
        net,
        a,
        "1.json",
        entry("control", "c1", args={"operation": "network.read", "args": {"x": 1}}),
    )
    write_raw(net, a, "2.json", entry("control", "c2", args={"operation": "skills.write"}))
    write_raw(net, a, "3.json", entry("control", "c3", args={"operation": "rm -rf /"}))
    await net.router.process_outbox(a.id)
    await net.router.drain()
    replies = net.replies(a)
    assert replies["c1"]["result"] == {"agent": a.id, "op": "network.read", "args": {"x": 1}}
    assert replies["c2"]["error"] == {
        "kind": "denied",
        "message": "missing capability skills.write",
    }
    assert replies["c3"]["error"]["kind"] == "invalid"
