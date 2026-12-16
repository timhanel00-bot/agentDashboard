"""Unlocking terok's vault from the dashboard (PLAN.md 9.7): a terminal runs
``terok vault unlock``; the dashboard only reads the status and never sees the passphrase."""

from __future__ import annotations

from agent_dashboard.runtime.terok import feature
from agent_dashboard.runtime.terok import vault as vault_mod
from agent_dashboard.runtime.terok.vault import TerminalUnavailable
from agent_dashboard.testing import add_agent, wait_until

from .test_integration import install


def test_provider_sign_in_uses_terok_project_and_keeps_auth_in_terminal(
    app, client, fake_terok, monkeypatch
):
    install(app, fake_terok)
    project_id = app.state.services.projects.default_id()
    launched = []

    async def open_terminal(title, failure, *args):
        launched.append(args)

    monkeypatch.setattr(feature, "open_terok_terminal", open_terminal)
    path = "/api/runtimes/terok/auth/codex"
    assert client.post(path, json={"project_id": project_id}).status_code == 204
    assert client.post(path, json={}).status_code == 204
    assert launched == [("auth", "codex", "--project", "agent-dashboard-test"), ("auth", "codex")]
    assert client.post("/api/runtimes/terok/auth/opencode", json={}).status_code == 422
    # OpenCode's providers store their key with terok, like Codex.
    launched.clear()
    assert client.post("/api/runtimes/terok/auth/blablador", json={}).status_code == 204
    assert launched == [("auth", "blablador")]


def test_opencode_sign_in_opens_the_running_agents_task(app, client, fake_terok, monkeypatch):
    runtime = install(app, fake_terok)
    services = app.state.services
    agent = add_agent(services, "Reviewer", runtime="terok")
    launched = []

    async def open_terminal(title, failure, *command):
        launched.append(command)

    monkeypatch.setattr(feature, "open_command_terminal", open_terminal)
    path = "/api/runtimes/terok/auth/opencode"
    assert client.post(path, json={"agent_id": agent.id}).status_code == 409
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    assert client.post(path, json={"agent_id": agent.id, "project_id": "other"}).status_code == 409
    assert (
        client.post(path, json={"agent_id": agent.id, "project_id": agent.project}).status_code
        == 204
    )
    info = runtime.task_info(services.graph.get_agent(agent.id))
    assert launched == [
        (
            "podman",
            "exec",
            "-it",
            "-w",
            "/workspace",
            info["container"],
            "opencode",
            "auth",
            "login",
        )
    ]


def test_unlock_opens_a_terminal_and_clears_the_vault_failure(app, client, fake_terok, monkeypatch):
    monkeypatch.setattr(vault_mod, "WATCH_S", 0.05)
    install(app, fake_terok)
    services = app.state.services
    service = services.get("terok_vault")
    terok_vault = {"locked": True, "lock_reason": "no passphrase in any tier"}
    opened: list[str] = []

    async def read_status():
        return dict(terok_vault)

    async def no_terminal():
        raise TerminalUnavailable("the dashboard has no desktop display to open a terminal on")

    async def terminal():
        opened.append("terok vault unlock")

    service.read_status = read_status
    service.open_terminal = no_terminal

    fake_terok.fail["start"] = "Vault DB unavailable. Check logs for details."
    agent = add_agent(services, "W", runtime="terok")
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 409
    assert client.get("/api/runtimes/terok/vault").json()["state"] == "locked"

    # No terminal: a clear refusal that names the command.
    refused = client.post("/api/runtimes/terok/vault/unlock")
    assert refused.status_code == 409 and "terok vault unlock" in refused.json()["detail"]

    service.open_terminal = terminal
    response = client.post("/api/runtimes/terok/vault/unlock")
    assert response.status_code == 200 and response.json()["waiting"] is True
    assert opened == ["terok vault unlock"]
    assert services.graph.get_agent(agent.id).state == "error"

    terok_vault["locked"] = False  # the user typed the passphrase into terok
    wait_until(lambda: services.graph.get_agent(agent.id).state == "stopped")
    assert services.graph.get_agent(agent.id).error is None
    assert not any(i["agent"] == agent.id for i in client.get("/api/attention").json())
    wait_until(lambda: client.get("/api/runtimes/terok/vault").json()["waiting"] is False)
    assert client.get("/api/runtimes/terok/vault").json()["state"] == "unlocked"
    # Started again only by the user.
    assert services.graph.get_agent(agent.id).state == "stopped"


def test_a_terminal_opens_in_the_agents_workspace(app, client, fake_terok, monkeypatch):
    install(app, fake_terok)
    agent = add_agent(app.state.services, "Worker", runtime="terok")
    launched = []

    async def open_terminal(title, failure, *command):
        launched.append((title, command))

    monkeypatch.setattr(feature, "open_command_terminal", open_terminal)
    path = f"/api/agents/{agent.id}/open-terminal"
    assert client.post(path).status_code == 409  # no container yet
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    assert client.post(path).status_code == 204
    ((title, command),) = launched
    assert title == "Worker" and command[1:5] == ("exec", "-it", "-w", "/workspace")
    assert command[-2:] == ("bash", "-l")
    other = add_agent(app.state.services, "Other", runtime="fake")
    assert client.post(f"/api/agents/{other.id}/open-terminal").status_code == 409
