"""Finding 8: when the agent process dies, the agent goes to ``error``, the queue (with the entry
that was running) is kept, nothing more is taken from it, and the user gets an attention item.
A restart resumes and works through the kept queue."""

from __future__ import annotations

import asyncio

from agent_dashboard.testing import add_agent, await_until


async def test_process_death_sets_error_keeps_queue_and_raises_attention(services):
    sessions = services.sessions
    agent = add_agent(services, "worker")
    await sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake")
    sessions.enqueue(agent.id, "die", "user")
    sessions.enqueue(agent.id, "second task", "message")
    sessions.enqueue(agent.id, "third task", "message")
    await await_until(lambda: services.graph.get_agent(agent.id).state == "error")
    await asyncio.sleep(0.1)
    # Nothing after the death was taken (and consumed) from the queue.
    assert [e.text for e in sessions.queue(agent.id)] == ["die", "second task", "third task"]
    assert fake.sessions[agent.id].prompts == ["die"]
    assert services.graph.get_agent(agent.id).state == "error"
    items = services.get("attention").list(open_only=True)
    assert [i.kind for i in items if i.agent == agent.id] == ["error"]
    # A later enqueue is kept too, not consumed.
    sessions.enqueue(agent.id, "fourth", "user")
    await asyncio.sleep(0.05)
    assert len(sessions.queue(agent.id)) == 4

    # Restart: the kept queue is processed by the new session. The "die" entry would kill the
    # fake again, so drop it first, as a user would drop a prompt that crashes the agent.
    die = next(e for e in sessions.queue(agent.id) if e.text == "die")
    sessions.remove_queued(agent.id, die.id)
    await sessions.restart_agent(agent.id)
    await await_until(lambda: not sessions.queue(agent.id) and sessions.is_idle(agent.id))
    prompts = fake.sessions[agent.id].prompts
    assert prompts == ["fourth", "second task", "third task"]
    assert services.graph.get_agent(agent.id).state == "idle"


async def test_death_while_idle_is_detected(services):
    sessions = services.sessions
    agent = add_agent(services, "worker")
    await sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake")
    fake.sessions[agent.id].simulate_exit()
    await await_until(lambda: services.graph.get_agent(agent.id).state == "error")
    sessions.enqueue(agent.id, "hello", "user")
    await asyncio.sleep(0.05)
    assert [e.text for e in sessions.queue(agent.id)] == ["hello"]


async def test_ordinary_turn_failure_is_not_death(services):
    sessions = services.sessions
    agent = add_agent(services, "worker")
    await sessions.start_agent(agent.id)
    sessions.enqueue(agent.id, "fail boom", "user")
    sessions.enqueue(agent.id, "next", "user")
    await await_until(lambda: not sessions.queue(agent.id) and sessions.is_idle(agent.id))
    assert services.graph.get_agent(agent.id).state == "idle"


async def test_a_failed_start_needs_no_attention_once_the_agent_runs(services):
    agent = add_agent(services, "worker")
    attention = services.get("attention")
    attention.raise_item(agent.id, "error", "start failed: no setup")
    attention.raise_item(agent.id, "error", "the agent process exited")
    await services.sessions.start_agent(agent.id)
    assert [i.summary for i in attention.list(agent=agent.id)] == ["the agent process exited"]
