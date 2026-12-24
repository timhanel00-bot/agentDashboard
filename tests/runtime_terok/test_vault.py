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


def test_terok_setup_opens_in_a_terminal(app, client, fake_terok, monkeypatch):
    install(app, fake_terok)
    launched = []

    async def open_terminal(title, failure, *args):
        launched.append(args)

    monkeypatch.setattr(feature, "open_terok_terminal", open_terminal)
    assert client.post("/api/runtimes/terok/setup").status_code == 204
    assert launched == [("setup",)]

    async def no_terminal(title, failure, *args):
        raise TerminalUnavailable("no display")

    monkeypatch.setattr(feature, "open_terok_terminal", no_terminal)
    r = client.post("/api/runtimes/terok/setup")
    assert r.status_code == 409 and "setup` in a terminal" in r.text


async def test_an_expired_sign_in_needs_attention_until_a_turn_works(services):
    agent = add_agent(services, "worker")
    services.graph.update_agent(agent.id, runtime="terok")
    attention = services.get("attention")

    async def turn(message):
        for hook in services.sessions.on_turn_result:
            await hook(agent.id, message)
        return [i.kind for i in attention.list(agent=agent.id)]

    assert await turn("some other error") == []
    assert await turn("Authentication required") == ["signin"]
    assert await turn("Authentication required") == ["signin"]
    assert await turn("") == []


async def test_agent_programs_are_updated_in_every_image(app, client, fake_terok):
    runtime = install(app, fake_terok, adopt=None)
    services = app.state.services
    url = "/api/runtimes/terok/update"
    r = client.post(url, json={})
    assert r.status_code == 409 and "No project has a container image" in r.text
    agent = add_agent(services, "worker", runtime="terok")
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    fake_terok.calls.clear()
    target = services.projects.binding(services.projects.default_id()).target
    assert client.post(url, json={}).json()["state"] == "running"
    wait_until(lambda: client.get(url).json()["state"] == "done")
    assert [c for c in fake_terok.calls if c[0] == "build-image"] == [("build-image", target, "1")]
    state = lambda: runtime._state(services.graph.get_agent(agent.id))  # noqa: E731
    assert client.get(url).json()["moved"] == 0 and not state()["recreate"]
    client.post(url, json={"move": True})
    wait_until(lambda: client.get(url).json()["state"] == "done")
    assert client.get(url).json()["moved"] == 1 and state()["recreate"]
    fake_terok.fail["build-image"] = "no network"
    client.post(url, json={})
    wait_until(lambda: client.get(url).json()["state"] == "failed")
    assert "no network" in client.get(url).json()["detail"]


def test_a_missing_sign_in_service_needs_attention(app, client, fake_terok):
    install(app, fake_terok)
    services = app.state.services
    agent = add_agent(services, "worker", runtime="terok")
    shown = lambda: [i.summary for i in services.get("attention").list(agent=agent.id)]  # noqa: E731
    why = "PermissionError: [Errno 13] Permission denied: '/x/idna'"
    fake_terok.supervision = {"missing": ["vault"], "why": why, "log": "/x/c.log"}
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    wait_until(lambda: shown())
    (text,) = shown()
    assert text.startswith(feature.NO_VAULT) and why in text and "/x/c.log" in text
    fake_terok.supervision = {"missing": []}
    assert client.post(f"/api/agents/{agent.id}/restart").status_code == 200
    wait_until(lambda: not shown())
