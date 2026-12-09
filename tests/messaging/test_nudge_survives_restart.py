"""Finding 7 (reviewer's repro): a nudge queued behind a long turn was dropped by a stop, and
the next start never nudged again although the message stayed unread."""

import asyncio

from agent_dashboard.testing import add_agent, await_until


async def test_nudge_survives_restart(services):
    s = services.sessions
    r = services.get("messaging")
    b = add_agent(services, "b")
    await s.start_agent(b.id)
    s.enqueue(b.id, "sleep 0.3")
    s.enqueue(b.id, "sleep 5")
    await await_until(lambda: s.turn_running(b.id))
    m = r.send("user", "b", "please do X")
    await await_until(lambda: any(e.source == "message" for e in s.queue(b.id)), timeout=5)
    await s.stop_agent(b.id)
    await s.start_agent(b.id)
    for _ in range(5):
        await r.poll_once()
        for a in r.pending_agents():
            r.flush(a)
        await asyncio.sleep(0.2)
    rows = s.transcript(b.id)
    nudged = [x for x in rows if x.kind == "user_message" and x.data.get("source") == "message"]
    assert any(m.id in x.data.get("text", "") for x in nudged) or any(
        e.source == "message" for e in s.queue(b.id)
    )
