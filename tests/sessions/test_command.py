"""Command: stop what an agent does and run a prompt first (cancel, then queue at the front)."""

import pytest

from agent_dashboard.capabilities import ControlDenied
from agent_dashboard.capabilities.registry import USER_GRANTED, may_hand_out
from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.testing import add_agent, await_until


def _turns(sessions, agent_id):
    return [e.data["text"] for e in sessions.transcript(agent_id) if e.kind == "user_message"]


async def _busy(services, agent):
    """The agent runs a long turn and has a queued prompt behind it."""
    sessions = services.sessions
    await sessions.start_agent(agent.id)
    sessions.enqueue(agent.id, "sleep 30")
    await await_until(lambda: services.graph.get_agent(agent.id).state == "working")
    sessions.enqueue(agent.id, "queued before")


async def test_command_cancels_the_turn_and_runs_before_the_queue(services):
    agent = add_agent(services, "a")
    sessions = services.sessions
    await _busy(services, agent)
    await sessions.command(agent.id, "do this now")
    await await_until(lambda: len(_turns(sessions, agent.id)) == 3 and sessions.is_idle(agent.id))
    assert _turns(sessions, agent.id) == ["sleep 30", "do this now", "queued before"]
    ends = [e.data["stop_reason"] for e in sessions.transcript(agent.id) if e.kind == "turn_end"]
    assert ends[0] == "cancelled"


def test_the_api_takes_a_mode(app, client):
    agent = add_agent(app.state.services, "a")
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    response = client.post(f"/api/agents/{agent.id}/prompt", json={"text": "hi", "mode": "command"})
    assert response.status_code == 202, response.text
    bad = client.post(f"/api/agents/{agent.id}/prompt", json={"text": "hi", "mode": "now"})
    assert bad.status_code == 422


async def test_agents_command_only_with_the_capability_the_user_grants(services):
    boss = add_agent(services, "boss", options=AgentOptions(manager=True))
    worker = add_agent(services, "worker", parent=None)
    assert "tasks.command" in USER_GRANTED and not may_hand_out(boss, "tasks.command")
    await _busy(services, worker)
    control = services.get("control")
    args = {"agent": "worker", "prompt": "stop and report"}
    with pytest.raises(ControlDenied, match="tasks.command"):
        await control.handle(boss.id, "tasks.command", args)

    services.graph.update_agent(boss.id, capabilities=["tasks.command"])
    answer = await control.handle(boss.id, "tasks.command", args)
    assert answer["result"]["commanded"] if "result" in answer else answer["commanded"]
    sessions = services.sessions
    await await_until(lambda: len(_turns(sessions, worker.id)) >= 2)
    second = _turns(sessions, worker.id)[1]
    assert second.startswith("[command from boss") and "stop and report" in second
