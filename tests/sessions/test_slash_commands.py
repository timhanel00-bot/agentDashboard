"""Slash commands: the CLI's announced commands are listed, the user's go through unchanged,
and messages or system notes never run one."""

from agent_dashboard.testing import add_agent, await_until


def test_the_running_cli_lists_its_commands(app, client):
    agent = add_agent(app.state.services, "a")
    url = f"/api/agents/{agent.id}/commands"
    assert client.get(url).json() == []  # not running
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    commands = {c["name"]: c for c in client.get(url).json()}
    assert set(commands) == {"compact", "plan", "review"}
    assert commands["review"]["hint"] == "what to review"
    assert client.get("/api/agents/nope/commands").status_code == 404


async def test_only_the_users_prompts_run_commands(services):
    agent = add_agent(services, "a")
    sessions = services.sessions
    await sessions.start_agent(agent.id)
    session = services.runtimes.get("fake").sessions[agent.id]
    sessions.enqueue(agent.id, "/review the branch")
    sessions.enqueue(agent.id, "/plan", "message")
    sessions.enqueue(agent.id, "  /compact", "system")
    sessions.enqueue(agent.id, "/plan", "wake")
    await await_until(lambda: len(session.prompts) == 4 and sessions.is_idle(agent.id))
    assert session.prompts == [
        "/review the branch",
        "[message] /plan",
        "[system]   /compact",
        "/plan",
    ]
    replies = [e.data["text"] for e in sessions.transcript(agent.id) if e.kind == "agent_text"]
    assert "ran /review the branch" in replies and "ran /plan" in replies
