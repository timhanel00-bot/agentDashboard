"""Unlocking terok's vault from the dashboard (PLAN.md 9.7): a terminal runs
``terok vault unlock``; the dashboard only reads the status and never sees the passphrase."""

from __future__ import annotations

from agent_dashboard.runtime.terok import feature, ownfiles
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

    async def open_terminal(title, failure, *args, done=None):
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


def test_a_finished_sign_in_closes_what_asked_for_it(app, client, fake_terok, monkeypatch):
    install(app, fake_terok)
    services = app.state.services
    monkeypatch.setattr(feature, "SIGN_IN_WATCH_S", 0.02)
    windows = []

    async def open_terminal(title, failure, *args, done=None):
        windows.append(done)

    monkeypatch.setattr(feature, "open_terok_terminal", open_terminal)
    names = {"one": "claude", "two": "claude", "other": "codex"}
    agents = {n: add_agent(services, n, runtime="terok", agent_cli=c) for n, c in names.items()}
    for agent in agents.values():
        services.get("attention").raise_item(agent.id, "signin", "expired")
    asking = lambda: {i["agent"] for i in client.get("/api/attention").json()}  # noqa: E731
    assert client.post("/api/runtimes/terok/auth/claude", json={}).status_code == 204
    assert len(asking()) == 3  # the window is open
    windows[0].touch()
    wait_until(lambda: asking() == {agents["other"].id})
    assert not windows[0].exists()


async def test_the_window_reports_only_a_success(tmp_path, monkeypatch):
    """The script of the window, run without the window."""
    fake = tmp_path / "gnome-terminal"
    fake.write_text('#!/bin/sh\nwhile [ "$1" != -- ]; do shift; done; shift; "$@"; exit 0\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("DISPLAY", ":0")
    for command, ok in (("true", True), ("false", False)):
        done = tmp_path / command
        await vault_mod.open_command_terminal("Sign in", "failed.", command, done=done)
        assert done.exists() is ok


def test_opencode_sign_in_opens_the_running_agents_task(app, client, fake_terok, monkeypatch):
    runtime = install(app, fake_terok)
    services = app.state.services
    agent = add_agent(services, "Reviewer", runtime="terok")
    launched = []

    async def open_terminal(title, failure, *command, done=None):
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

    async def open_terminal(title, failure, *command, done=None):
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

    async def open_terminal(title, failure, *args, done=None):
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


async def test_images_are_rebuilt_and_picked_agents_move(app, client, fake_terok, monkeypatch):
    runtime = install(app, fake_terok, adopt=None)
    services = app.state.services
    url = "/api/runtimes/terok/update"
    r = client.post(url, json={})
    assert r.status_code == 409 and "No project has a container image" in r.text
    agent, other = (add_agent(services, n, runtime="terok") for n in ("worker", "other"))
    for a in (agent, other):
        assert client.post(f"/api/agents/{a.id}/start").status_code == 200
    fake_terok.calls.clear()
    target = services.projects.binding(services.projects.default_id()).target
    name = lambda a: runtime._state(services.graph.get_agent(a.id))["container"]  # noqa: E731

    async def podman(*args):
        if args[0] == "image":
            tag = f"localhost/{target}:l2-cli"
            return 0, f"new 2026-12-24T18:14:56Z {tag}\nold 2026-12-17T10:00:00Z \n", ""
        if args[0] == "diff":
            return 0, "A /home/dev/work\n", ""
        assert args[0] == "inspect"
        return 125, f"{name(agent)} old exited\n/{name(other)} new running\n", "no such object"

    monkeypatch.setattr(ownfiles, "podman", podman)
    containers = lambda: {  # noqa: E731
        c["name"]: c for c in client.get("/api/runtimes/terok/containers").json()
    }
    assert containers()["worker"]["outdated"] and not containers()["worker"]["running"]
    assert containers()["worker"]["image_from"].startswith("2026-12-17")
    assert containers()["other"]["running"] and not containers()["other"]["outdated"]
    marked = lambda: [n for n, c in containers().items() if c["marked"]]  # noqa: E731

    assert client.post(url, json={}).json()["state"] == "running"
    wait_until(lambda: client.get(url).json()["state"] == "done")
    assert [c for c in fake_terok.calls if c[0] == "build-image"] == [("build-image", target, "1")]
    assert client.get(url).json()["moved"] == 0 and marked() == []
    client.post(url, json={"agents": [agent.id]})
    wait_until(lambda: client.get(url).json()["state"] == "done")
    assert client.get(url).json()["moved"] == 1 and marked() == ["worker"]
    never = add_agent(services, "never started", runtime="terok")
    r = client.post(url, json={"agents": [never.id]})
    assert r.status_code == 409 and "never started" in r.text
    fake_terok.fail["build-image"] = "no network"
    client.post(url, json={"agents": [other.id]})
    wait_until(lambda: client.get(url).json()["state"] == "failed")
    assert "no network" in client.get(url).json()["detail"] and marked() == ["worker"]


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
