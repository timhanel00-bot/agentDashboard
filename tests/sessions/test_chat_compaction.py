"""Auto-compaction policy (WP-F, R11) against FakeRuntime."""

import asyncio

from agent_dashboard.domain.graph import AgentOptions, AutocompactOptions
from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.testing import add_agent, await_until


def _agent(services, enabled=True, threshold=0.5):
    options = AgentOptions(autocompact=AutocompactOptions(enabled=enabled, threshold=threshold))
    return add_agent(services, "c", options=options)


async def _turn(services, agent_id, text, source="user"):
    entry = services.sessions.enqueue(agent_id, text, source)

    def ended():
        rows = services.sessions.transcript(agent_id)
        start = [r for r in rows if r.kind == "user_message" and r.data.get("entry") == entry.id]
        if start and services.sessions.is_idle(agent_id):
            return [r for r in rows if r.seq >= start[0].seq]
        return None

    return await await_until(ended)


def _markers(services, agent_id):
    return [r.data for r in services.sessions.transcript(agent_id) if r.kind == "compaction"]


async def test_compacts_at_turn_end_above_threshold(services):
    agent = _agent(services)
    await services.sessions.start_agent(agent.id)
    await _turn(services, agent.id, "usage 150000")
    markers = _markers(services, agent.id)
    assert [m["status"] for m in markers] == ["started", "done"]
    assert markers[0]["trigger"] == "auto" and markers[0]["before"]["used"] >= 150000
    assert markers[1]["after"]["used"] < 20000
    assert services.sessions.usage(agent.id)["used"] < 20000


async def test_no_compaction_when_disabled_or_below_threshold(services):
    off = _agent(services, enabled=False)
    low = _agent(services, threshold=0.9)
    for agent in (off, low):
        await services.sessions.start_agent(agent.id)
        await _turn(services, agent.id, "usage 150000")
        assert _markers(services, agent.id) == []


async def test_compaction_runs_before_next_queue_entry_never_mid_turn(services):
    agent = _agent(services)
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake").sessions[agent.id]
    calls = []
    original = fake.compact

    async def compact():
        calls.append(services.sessions.turn_running(agent.id))
        await original()

    fake.compact = compact
    services.sessions.enqueue(agent.id, "usage 150000\nsleep 0.05")
    services.sessions.enqueue(agent.id, "second", "message")
    await await_until(lambda: len(fake.prompts) == 2 and services.sessions.is_idle(agent.id))
    assert calls == [False]
    rows = services.sessions.transcript(agent.id)
    order = [
        (r.kind, r.data.get("status")) for r in rows if r.kind in ("compaction", "user_message")
    ]
    assert order == [
        ("user_message", None),
        ("compaction", "started"),
        ("compaction", "done"),
        ("user_message", None),
    ]


async def test_never_twice_without_a_turn_between(services):
    agent = _agent(services)
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake").sessions[agent.id]

    async def useless_compact():  # does not reduce usage
        fake.emit(SessionEvent(kind="usage", data={"used": 190000, "size": 200000}))

    fake.compact = useless_compact
    await _turn(services, agent.id, "usage 190000")
    assert len(_markers(services, agent.id)) == 2
    policy = services.sessions.compaction
    assert await policy.after_turn(agent.id) is False  # same turn end again: no second run
    await _turn(services, agent.id, "again")  # a turn between: allowed once more
    assert [m["status"] for m in _markers(services, agent.id)] == ["started", "done"] * 2


async def test_failed_compaction_does_not_block_queue(services):
    agent = _agent(services)
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake").sessions[agent.id]

    async def broken():
        raise RuntimeError("compaction exploded")

    fake.compact = broken
    await _turn(services, agent.id, "usage 150000")
    rows = await _turn(services, agent.id, "next")
    assert any(r.kind == "agent_text" for r in rows)
    failed = [m for m in _markers(services, agent.id) if m["status"] == "failed"]
    assert failed and "exploded" in failed[0]["error"]


async def test_hanging_compaction_times_out(services):
    agent = _agent(services)
    await services.sessions.start_agent(agent.id)
    services.sessions.compaction.timeout_s = 0.1
    fake = services.runtimes.get("fake").sessions[agent.id]

    async def hang():
        await asyncio.sleep(30)

    fake.compact = hang
    await _turn(services, agent.id, "usage 150000")
    await _turn(services, agent.id, "next")
    assert [m["status"] for m in _markers(services, agent.id)][:2] == ["started", "failed"]


async def test_manual_compaction_now_and_deferred(services):
    agent = _agent(services, enabled=False)
    await services.sessions.start_agent(agent.id)
    await _turn(services, agent.id, "usage 5000")
    await services.sessions.compact(agent.id)
    assert [m["status"] for m in _markers(services, agent.id)] == ["started", "done"]
    services.sessions.enqueue(agent.id, "sleep 0.2")
    await await_until(lambda: services.sessions.turn_running(agent.id))
    await services.sessions.compact(agent.id)  # during a turn: deferred, not refused
    assert _markers(services, agent.id)[-1]["status"] == "scheduled"
    assert services.sessions.compaction.context(agent.id).scheduled
    await await_until(lambda: _markers(services, agent.id)[-1]["status"] == "done")
    markers = _markers(services, agent.id)
    assert markers[-3]["id"] == markers[-1]["id"] and markers[-1]["trigger"] == "manual"


async def test_manual_compaction_blocks_new_turn_until_done(services):
    agent = _agent(services, enabled=False)
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake").sessions[agent.id]
    seen = []

    async def slow():
        await asyncio.sleep(0.1)
        seen.append(len(fake.prompts))

    fake.compact = slow
    task = asyncio.create_task(services.sessions.compact(agent.id))
    await asyncio.sleep(0.01)
    services.sessions.enqueue(agent.id, "hello")
    await task
    await await_until(lambda: fake.prompts == ["hello"])
    assert seen == [0]


async def test_fallback_estimate_without_usage_reports(services):
    agent = _agent(services, threshold=0.01)  # 2000 tokens of 200k = 8000 characters
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake").sessions[agent.id]
    emit = fake.emit
    fake.emit = lambda event: None if event.kind == "usage" else emit(event)
    await _turn(services, agent.id, "short")
    assert _markers(services, agent.id) == []
    context = services.sessions.compaction.context(agent.id)
    assert context.estimated and 0 < context.used < 2000
    await _turn(services, agent.id, "x" * 9000)
    markers = _markers(services, agent.id)
    assert [m["status"] for m in markers] == ["started", "done"]
    assert markers[0]["before"]["estimated"] is True
    # The estimate restarts after a successful compaction.
    assert services.sessions.compaction.context(agent.id).used < 100


def test_context_and_compact_endpoints(client):
    agent_id = client.post(
        "/api/nodes",
        json={
            "kind": "agent",
            "name": "c",
            "runtime": "fake",
            "options": {"autocompact": {"enabled": True, "threshold": 0.5}},
        },
    ).json()["id"]
    client.post(f"/api/agents/{agent_id}/start")
    from agent_dashboard.testing import run_turn

    run_turn(client, agent_id, "usage 1000")
    context = client.get(f"/api/agents/{agent_id}/context").json()
    assert context["used"] >= 1000 and not context["estimated"] and context["enabled"]
    assert client.post(f"/api/agents/{agent_id}/compact").status_code == 204
    context = client.get(f"/api/agents/{agent_id}/context").json()
    assert context["last_compaction"]["status"] == "done"
    assert context["last_compaction"]["trigger"] == "manual"


async def test_new_session_id_after_compaction_is_stored(services):
    """The fallback compaction opens a new session (PLAN.md 9.6): resume must use the new id."""
    agent = _agent(services)
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake").sessions[agent.id]
    original = fake.compact

    async def compact_into_new_session():
        await original()
        fake.session_id = "seeded-after-compaction"

    fake.compact = compact_into_new_session
    await _turn(services, agent.id, "usage 150000")
    assert [m["status"] for m in _markers(services, agent.id)] == ["started", "done"]
    assert services.graph.get_agent(agent.id).session_id == "seeded-after-compaction"
    await services.sessions.stop_agent(agent.id)
    await services.sessions.start_agent(agent.id)
    assert services.runtimes.get("fake").sessions[agent.id].session_id == "seeded-after-compaction"


async def test_session_id_after_compaction_survives_dashboard_restart(services):
    """Finding 10: the id stored after a fallback compaction is what a restarted dashboard
    resumes (resume_all reads it from the database, the agent kept running meanwhile)."""
    from agent_dashboard.app import create_app

    agent = _agent(services)
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake").sessions[agent.id]
    original = fake.compact

    async def compact_into_new_session():
        await original()
        fake.session_id = "seeded-after-compaction"

    fake.compact = compact_into_new_session
    await _turn(services, agent.id, "usage 150000")
    await services.sessions.shutdown()  # the dashboard stops; the agent keeps running

    restarted = create_app().state.services
    try:
        runtime = restarted.runtimes.get("fake")
        runtime.running.add(agent.id)  # the runtime still runs the agent
        await restarted.sessions.resume_all()
        assert restarted.sessions.is_running(agent.id)
        assert runtime.sessions[agent.id].session_id == "seeded-after-compaction"
    finally:
        await restarted.sessions.shutdown()
        restarted.store.close()
