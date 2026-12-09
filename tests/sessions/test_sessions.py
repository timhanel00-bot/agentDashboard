import asyncio
import json

import pytest

from agent_dashboard.sessions.service import SessionError
from agent_dashboard.testing import (
    add_agent,
    agent_text,
    await_until,
    create_agent,
    run_turn,
    wait_until,
)


def test_start_prompt_transcript_and_websocket(client):
    agent = create_agent(client, "echo")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
        started = client.post(f"/api/agents/{agent['id']}/start").json()
        assert started["state"] == "idle" and started["runtime_ref"] == f"fake-{agent['id']}"
        rows = run_turn(client, agent["id"], "hello there world")
        assert [r["kind"] for r in rows][0] == "user_message"
        assert rows[-1]["kind"] == "turn_end"
        assert agent_text(rows) == "echo: hello there world"
        seen = []
        while not (
            seen
            and seen[-1]["type"] == "agent.state"
            and seen[-1]["data"]["state"] == "idle"
            and any(e["type"] == "session.event" and e["data"]["kind"] == "turn_end" for e in seen)
        ):
            seen.append(ws.receive_json())
    texts = [
        e["data"]["data"]["text"]
        for e in seen
        if e["type"] == "session.event" and e["data"]["kind"] == "agent_text"
    ]
    assert "".join(texts) == "echo: hello there world"
    states = [e["data"]["state"] for e in seen if e["type"] == "agent.state"]
    assert "working" in states and states[-1] == "idle"


def test_prompt_requires_running_agent(client):
    agent = create_agent(client, "a")
    assert client.post(f"/api/agents/{agent['id']}/prompt", json={"text": "x"}).status_code == 409
    assert client.post("/api/agents/nope/prompt", json={"text": "x"}).status_code == 404


def test_status_stop_and_restart(client):
    agent_id = create_agent(client, "a")["id"]
    client.post(f"/api/agents/{agent_id}/start")
    status = client.get(f"/api/agents/{agent_id}/status").json()
    assert status["state"] == "idle" and status["runtime"]["state"] == "running"
    assert client.post(f"/api/agents/{agent_id}/stop").json()["state"] == "stopped"
    assert client.get(f"/api/agents/{agent_id}/status").json()["runtime"]["state"] == "stopped"
    assert client.post(f"/api/agents/{agent_id}/restart").json()["state"] == "idle"
    assert agent_text(run_turn(client, agent_id, "again")) == "echo: again"


def test_directives_write_outbox_and_events(dashboard_home):
    # Without messaging (WP-C), which would consume the outbox entries this test inspects.
    from fastapi.testclient import TestClient

    from agent_dashboard.app import create_app

    app = create_app(exclude_features={"messaging"})
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _check_directives(client, app)


def _check_directives(client, app):
    agent_id = create_agent(client, "a")["id"]
    client.post(f"/api/agents/{agent_id}/start")
    rows = run_turn(client, agent_id, "send A hi there\nblock need a token\nthink hmm\nusage 1234")
    kinds = [r["kind"] for r in rows]
    assert "tool_call" in kinds and "agent_thought" in kinds
    assert any(r["kind"] == "usage" and r["data"]["used"] == 1234 for r in rows)
    fake = app.state.services.runtimes.get("fake")
    agent = app.state.services.graph.get_agent(agent_id)
    outbox = sorted((fake.mailbox_dir(agent) / "outbox").glob("*.json"))
    entries = [json.loads(p.read_text()) for p in outbox]
    assert [(e["kind"], e["channel"], e["body"]) for e in entries] == [
        ("message", "A", "hi there"),
        ("blocker", None, "need a token"),
    ]
    assert all(e["version"] == 1 for e in entries)


async def test_user_prompts_go_ahead_of_nudges(services):
    agent = add_agent(services, "a")
    await services.sessions.start_agent(agent.id)
    sessions = services.sessions
    sessions.enqueue(agent.id, "sleep 0.2", "user")  # occupies the turn
    await await_until(lambda: not sessions.queue(agent.id))
    sessions.enqueue(agent.id, "nudge 1", "message")
    sessions.enqueue(agent.id, "wake", "wake")
    sessions.enqueue(agent.id, "user 1", "user")
    sessions.enqueue(agent.id, "user 2", "user")
    assert [e.text for e in sessions.queue(agent.id)] == ["user 1", "user 2", "nudge 1", "wake"]
    await await_until(lambda: sessions.is_idle(agent.id), timeout=5)
    order = [e.data["text"] for e in sessions.transcript(agent.id) if e.kind == "user_message"]
    assert order == ["sleep 0.2", "user 1", "user 2", "nudge 1", "wake"]
    sources = [e.data["source"] for e in sessions.transcript(agent.id) if e.kind == "user_message"]
    assert sources == ["user", "user", "user", "message", "wake"]
    assert sessions.last_turn_end(agent.id) is not None


async def test_cancel_and_permission_flow(services):
    agent = add_agent(services, "a")
    sessions = services.sessions
    await sessions.start_agent(agent.id)
    sessions.enqueue(agent.id, "permission write file")
    await await_until(lambda: services.graph.get_agent(agent.id).state == "waiting")
    status = await sessions.status(agent.id)
    request_id = status.pending_permissions[0]["id"]
    with pytest.raises(SessionError):
        await sessions.respond_permission(agent.id, "wrong", "allow")
    await sessions.respond_permission(agent.id, request_id, "allow")
    await await_until(lambda: sessions.is_idle(agent.id))
    text = "".join(e.data["text"] for e in sessions.transcript(agent.id) if e.kind == "agent_text")
    assert "permission allow" in text

    sessions.enqueue(agent.id, "sleep 10")
    await await_until(lambda: services.graph.get_agent(agent.id).state == "working")
    await sessions.cancel(agent.id)
    await await_until(lambda: sessions.is_idle(agent.id))
    ends = [e.data["stop_reason"] for e in sessions.transcript(agent.id) if e.kind == "turn_end"]
    assert ends[-1] == "cancelled"


async def test_failure_reported_status_and_hooks(services):
    agent = add_agent(services, "a", role_instructions="Be terse.")
    sessions = services.sessions
    seen_turns, started = [], []

    async def on_turn_end(agent_id):
        seen_turns.append(agent_id)

    async def on_started(node):
        started.append(node.id)

    sessions.on_turn_end.append(on_turn_end)
    sessions.on_started.append(on_started)
    sessions.instruction_providers.clear()  # feature packages add their own sections
    sessions.instruction_providers.append(lambda a: f"You are {a.name}.")
    await sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake")
    assert fake.instructions[agent.id] == "Be terse.\n\nYou are a.\n"
    assert started == [agent.id]
    sessions.enqueue(agent.id, "fail boom")
    await await_until(lambda: seen_turns)
    kinds = [e.kind for e in sessions.transcript(agent.id)]
    assert kinds[-2:] == ["error", "turn_end"]
    sessions.report_status(agent.id, "blocked", "need input")
    assert services.graph.get_agent(agent.id).state == "blocked"
    sessions.report_status(agent.id, "idle")
    assert services.graph.get_agent(agent.id).state == "idle"


async def test_resume_after_restart_marks_dead_agents_stopped(services):
    agent = add_agent(services, "a")
    services.graph.update_agent(agent.id, state="working")
    await services.sessions.resume_all()
    assert services.graph.get_agent(agent.id).state == "stopped"


async def test_compact_and_unknown_runtime(services):
    agent = add_agent(services, "a")
    await services.sessions.start_agent(agent.id)
    services.sessions.enqueue(agent.id, "usage 5000")
    await await_until(lambda: services.sessions.is_idle(agent.id))
    await services.sessions.compact(agent.id)
    await asyncio.sleep(0.05)
    assert services.sessions.usage(agent.id)["used"] < 5000
    assert await services.sessions.maybe_autocompact(agent.id) is False  # WP-F hook
    other = add_agent(services, "b", runtime="missing")
    with pytest.raises(SessionError):
        await services.sessions.start_agent(other.id)


def test_runtimes_endpoint(client):
    runtimes = client.get("/api/runtimes").json()
    assert [r["name"] for r in runtimes] == ["fake"]
    assert runtimes[0]["default"] is True
    assert runtimes[0]["options_schema"]["type"] == "object"


def test_wait_until_raises():
    with pytest.raises(AssertionError):
        wait_until(lambda: False, timeout=0.05)
