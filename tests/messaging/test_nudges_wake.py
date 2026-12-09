import asyncio
import json

import pytest

from agent_dashboard.messaging.models import Refused
from agent_dashboard.messaging.wake import WakeScheduler
from agent_dashboard.testing import await_until


def nudges(net, agent):
    return [p for p in net.prompts(agent) if p.startswith("[network]")]


async def test_messages_during_a_turn_batch_into_one_nudge_after_it(net):
    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    await net.start(a, b)
    net.s.sessions.enqueue(b.id, "sleep 0.3", "user")
    await await_until(lambda: net.prompts(b))
    for i in range(3):
        net.router.send(a.id, channel.name, f"m{i}", to_all=True)
    assert not any(e.source == "message" for e in net.s.sessions.queue(b.id))
    found = await await_until(lambda: nudges(net, b))
    await asyncio.sleep(0.1)
    assert len(nudges(net, b)) == 1
    assert "3 new message(s)" in found[0]
    assert all(f"m{i}" in found[0] for i in range(3))


async def test_queued_nudge_is_replaced_by_a_merged_one(net):
    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    await net.start(a, b)
    net.s.sessions.enqueue(b.id, "sleep 0.2", "user")
    net.s.sessions.enqueue(b.id, "sleep 0.3", "user")
    await await_until(lambda: net.prompts(b))
    net.router.send(a.id, channel.name, "first", to_all=True)
    # After the first turn the nudge waits behind the second user prompt.
    await await_until(lambda: any(e.source == "message" for e in net.s.sessions.queue(b.id)))
    net.router.send(a.id, channel.name, "second", to_all=True)
    queue = [e for e in net.s.sessions.queue(b.id) if e.source == "message"]
    assert len(queue) == 1 and "first" in queue[0].text and "second" in queue[0].text
    await await_until(lambda: nudges(net, b))
    await await_until(lambda: net.s.sessions.is_idle(b.id))
    assert len(nudges(net, b)) == 1


async def test_message_read_during_turn_gets_no_nudge(net):
    """What `anet wait` does: it reads the message mid-turn and acknowledges it."""
    a, b = net.agent("alice"), net.agent("bob")
    channel = net.edge(a.id, b.id)
    await net.start(a, b)
    net.s.sessions.enqueue(b.id, "sleep 0.3", "user")
    await await_until(lambda: net.prompts(b))
    message = net.router.send(a.id, channel.name, "answer for you", to_all=True)
    ack = {"version": 1, "id": "r1", "kind": "read", "args": {"ids": [message.id]}}
    (net.mailbox(b) / "outbox" / "ack.json").write_text(json.dumps(ack))
    await await_until(lambda: net.s.sessions.is_idle(b.id))
    await asyncio.sleep(0.05)
    assert nudges(net, b) == []
    assert net.router.get(message.id).delivery[b.id] == "read"


async def test_agents_cannot_message_a_stopped_agent_but_the_user_can(net):
    """An agent's message reaches running agents only; the user's waits for the start."""
    a, b = net.agent("alice"), net.agent("bob", state="stopped")
    net.edge(a.id, b.id)
    await net.start(a)
    with pytest.raises(Refused, match="not running.*not running: bob"):
        net.router.send(a.id, "bob", "later")
    message = net.router.send("user", "bob", "later")
    assert message.delivery[b.id] == "queued"
    await net.start(b)
    await await_until(lambda: nudges(net, b))
    assert net.router.get(message.id).delivery[b.id] == "delivered"


async def test_wake_timer_with_controllable_clock(net):
    now = [1000.0]
    wake = WakeScheduler(net.s, clock=lambda: now[0])
    a = net.agent("sleeper", options={"wake_interval_s": 60, "wake_prompt": "wake up"})
    off = net.agent("off")
    assert wake.tick() == []  # not running
    await net.start(a, off)
    assert wake.tick() == []  # starts counting now
    now[0] += 59
    assert wake.tick() == []
    now[0] += 2
    # Busy: no wake while a turn runs, and none stacks up.
    net.s.sessions.enqueue(a.id, "sleep 0.2", "user")
    await await_until(lambda: net.prompts(a))
    assert wake.tick() == []
    await await_until(lambda: net.s.sessions.is_idle(a.id))
    # The interval counts from the end of the last turn (real time), so move the clock on.
    now[0] = __import__("time").time() + 61
    assert wake.tick() == [a.id]
    assert wake.tick() == []  # already pending or running: never stacks
    await await_until(lambda: "wake up" in net.prompts(a))
    await await_until(lambda: net.s.sessions.is_idle(a.id))
    assert wake.tick() == []  # its own turn just ended
    assert net.prompts(off) == []
