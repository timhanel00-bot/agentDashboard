"""Token economy in messaging: digests for mid- and top-level agents, the length note."""

import asyncio

from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.messaging.models import OutboxEntry
from agent_dashboard.testing import await_until


def nudges(net, agent):
    return [p for p in net.prompts(agent) if p.startswith("[network]")]


async def test_coordinator_gets_lower_rank_updates_as_a_digest(net):
    worker = net.agent("alice", preset="worker")
    lead = net.agent("lead", options=AgentOptions(coordinator=True))
    channel = net.edge(worker.id, lead.id)
    await net.start(worker, lead)
    net.router.send(worker.id, channel.name, "update 1", to_all=True)
    await await_until(lambda: nudges(net, lead))
    await await_until(lambda: net.s.sessions.is_idle(lead.id))
    # Within the digest interval further worker updates wait.
    net.router.send(worker.id, channel.name, "update 2", to_all=True)
    net.router.send(worker.id, channel.name, "update 3", to_all=True)
    await asyncio.sleep(0.1)
    net.router.flush_digests()
    assert len(nudges(net, lead)) == 1
    # Once the interval passed, one digest carries both.
    net.router.digest_interval_s = 0.0
    assert net.router.flush_digests() == [lead.id]
    found = await await_until(lambda: nudges(net, lead)[1:])
    assert "2 new message(s)" in found[0] and "update 2" in found[0] and "update 3" in found[0]


async def test_user_and_higher_ranks_reach_a_coordinator_at_once(net):
    worker = net.agent("alice", preset="worker")
    boss = net.agent("boss", preset="orchestrator", options=AgentOptions(manager=True))
    lead = net.agent("lead", options=AgentOptions(coordinator=True))
    net.edge(worker.id, lead.id)
    up = net.edge(boss.id, lead.id)
    await net.start(worker, boss, lead)
    net.router.send(worker.id, "lead", "update 1")
    await await_until(lambda: nudges(net, lead))
    await await_until(lambda: net.s.sessions.is_idle(lead.id))
    net.router.send(worker.id, "lead", "update 2")
    net.router.send(boss.id, up.name, "priority change", to_all=True)
    found = await await_until(lambda: nudges(net, lead)[1:])
    assert "update 2" in found[0] and "priority change" in found[0]
    await await_until(lambda: net.s.sessions.is_idle(lead.id))
    net.router.send(worker.id, "lead", "update 3")
    net.router.send("user", "lead", "status?")
    found = await await_until(lambda: nudges(net, lead)[2:])
    assert "update 3" in found[0] and "status?" in found[0]


async def test_workers_are_not_batched(net):
    a, b = net.agent("alice", preset="worker"), net.agent("bob", preset="worker")
    channel = net.edge(a.id, b.id)
    await net.start(a, b)
    for text in ("one", "two"):
        net.router.send(a.id, channel.name, text, to_all=True)
        await await_until(lambda text=text: any(text in p for p in nudges(net, b)))
        await await_until(lambda: net.s.sessions.is_idle(b.id))
    assert len(nudges(net, b)) == 2


async def test_long_message_to_an_agent_gets_a_note(net):
    a, b = net.agent("alice"), net.agent("bob")
    net.edge(a.id, b.id)
    await net.start(a, b)

    def send(body, to):
        entry = OutboxEntry(version=1, id="e1", kind="message", to=to, body=body)
        return net.router.handle_entry(net.s.graph.get_agent(a.id), entry)

    assert "note" not in send("short", "bob")
    assert "1500 characters" in send("x" * 1500, "bob")["note"]
    assert "note" not in send("x" * 1500, "user")
