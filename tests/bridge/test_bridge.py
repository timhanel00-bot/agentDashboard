"""The compute bridge on computeMCP (PLAN.md 7.2): the service against a fake gateway whose
configuration files are real, and the pieces it is built from."""

from __future__ import annotations

import asyncio
import re
import socket
import threading
import tomllib

import pytest

from agent_dashboard.bridge import mounts
from agent_dashboard.bridge.clients import (
    PREFIX,
    ClientRecord,
    ClientStore,
    activate,
    client_id,
    revoke,
    set_access,
)
from agent_dashboard.bridge.gateway import GatewayFiles, _load_merged, gateway_port
from agent_dashboard.bridge.service import Track
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.base import RuntimeStatus
from agent_dashboard.runtime.fake import FakeRuntime
from agent_dashboard.store import new_id
from agent_dashboard.testing import FakeComputeGateway, create_agent


class FakeTerok(FakeRuntime):
    name = "terok"

    def __init__(self, config):
        super().__init__(config)
        self.tasks: dict[str, dict] = {}
        self.state = "running"

    def task_info(self, agent):
        return self.tasks.get(agent.id)

    async def status(self, agent):
        return RuntimeStatus(state=self.state)  # type: ignore[arg-type]


def make_env(client, tmp_path, targets=None, offered=True):
    """``offered``: the dashboard offers every target to every task."""
    services = client.app.state.services
    terok = FakeTerok(services.config)
    services.runtimes.register(terok)
    gateway = FakeComputeGateway(tmp_path / "computeMCP-gateway", targets)
    bridge = services.get("bridge")
    bridge.gateway = gateway
    bridge._info = None
    bridge.provisioned = True

    async def has_kit(container):
        return bridge.provisioned

    bridge.container_has_kit = has_kit  # type: ignore[method-assign]
    if offered:
        offers = bridge.offers()
        for name in gateway.files.targets():
            offers.set(name, "dashboard", True)
        bridge.registry.save(offers)
    return services, terok, gateway


@pytest.fixture
def env(client, tmp_path):
    return make_env(client, tmp_path)


def terok_agent(services, terok, with_task=True, name="t", **fields) -> AgentNode:
    node = AgentNode(
        id=new_id(), name=name, runtime="terok", runtime_options={"project": "p"}, **fields
    )
    services.graph.mutate(lambda s: s.add_node(node))
    if with_task:
        terok.tasks[node.id] = {
            "project": "p",
            "task_id": "abc12",
            "container": "p-cli-abc12",
            "task_dir": "/x",
            "workspace_dir": "/x/workspace-dangerous",
        }
    return node


def get(client, agent_id):
    r = client.get(f"/api/agents/{agent_id}/bridge")
    assert r.status_code == 200, r.text
    return r.json()


def target(data, name):
    return next(t for t in data["targets"] if t["name"] == name)


def refresh(services, agent_id) -> dict:
    return asyncio.run(services.get("bridge").refresh(agent_id)).model_dump(mode="json")


def connects(gateway) -> int:
    return len([c for c in gateway.calls if c[0] == "connect"])


# ---------------------------------------------------------------------- explanatory cases


def test_not_installed_without_a_gateway(client):
    agent = create_agent(client)
    data = get(client, agent["id"])
    assert data["status"] == "not_installed"
    assert "computeMCP" in data["detail"] and "once on this host" in data["hint"]
    info = client.get("/api/bridge/targets").json()
    assert info["available"] is False and info["targets"] == []


def test_gateway_down_is_not_installed(client, env):
    services, terok, gateway = env
    gateway.up = False
    node = terok_agent(services, terok)
    data = get(client, node.id)
    assert data["status"] == "not_installed" and "not reachable" in data["detail"]


def test_not_terok(client, env):
    agent = create_agent(client)
    data = get(client, agent["id"])
    assert data["status"] == "not_terok" and "fake" in data["detail"]
    assert [t["name"] for t in data["targets"]] == ["hal", "rosi"]
    assert client.post(f"/api/agents/{agent['id']}/bridge/hal/open").status_code == 409


def test_no_terok_runtime(client, tmp_path, monkeypatch):
    services, _terok, _gateway = make_env(client, tmp_path)
    monkeypatch.delitem(services.runtimes._runtimes, "terok", raising=False)
    node = AgentNode(id=new_id(), name="t", runtime="terok")
    services.graph.mutate(lambda s: s.add_node(node))
    assert get(client, node.id)["status"] == "no_runtime"


def test_no_targets(client, tmp_path):
    services, terok, _gateway = make_env(client, tmp_path, targets={})
    node = terok_agent(services, terok)
    assert get(client, node.id)["status"] == "no_targets"


def test_no_task_then_running(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok, with_task=False)
    assert get(client, node.id)["status"] == "no_task"
    # Opening a bridge before the task exists stores it and tells the gateway nothing.
    r = client.post(f"/api/agents/{node.id}/bridge/hal/open")
    assert r.status_code == 200 and r.json()["status"] == "no_task"
    assert services.graph.get_agent(node.id).bridge_targets == ["hal"]
    assert gateway.enrolled() == []
    # Once the task runs the next refresh activates and connects it.
    terok.tasks[node.id] = {"project": "p", "task_id": "a", "container": "c"}
    assert target(refresh(services, node.id), "hal")["state"] == "Open"


def test_not_running(client, env):
    services, terok, gateway = env
    terok.state = "stopped"
    node = terok_agent(services, terok, bridge_targets=["hal"])
    data = get(client, node.id)
    assert data["status"] == "not_running"
    assert data["project"] == "p" and data["task_id"] == "abc12"
    assert gateway.enrolled() == []


def test_not_provisioned_shows_what_to_add(client, env):
    services, terok, gateway = env
    services.get("bridge").provisioned = False
    node = terok_agent(services, terok, bridge_targets=["hal"])
    data = get(client, node.id)
    assert data["status"] == "not_provisioned"
    assert mounts.KIT_TARGET in data["hint"]
    assert mounts.shield_grant(gateway_port()) in data["hint"]
    assert gateway.enrolled() == []


def test_task_info_failure_reported(client, env):
    services, terok, _gateway = env

    def broken(agent):
        raise RuntimeError("boom")

    terok.task_info = broken  # type: ignore[method-assign]
    node = terok_agent(services, terok)
    data = get(client, node.id)
    assert data["status"] == "error" and "boom" in data["detail"]


# ---------------------------------------------------------------------- open


def tokens(services, node) -> dict[str, str]:
    """What a new session of the agent gets: server name -> token."""
    servers = asyncio.run(services.get("bridge").mcp_servers(node))
    return {s["name"]: s["env"]["COMPUTEMCP_TOKEN"] for s in servers}


def test_opening_activates_one_client_and_connects(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok, name='Worker "ö" 🚀')
    r = client.post(f"/api/agents/{node.id}/bridge/hal/open")
    assert r.status_code == 200, r.text
    hal = target(r.json(), "hal")
    assert hal["state"] == "Open" and hal["wanted"] and hal["enrolled"]
    assert target(r.json(), "rosi")["state"] == "Closed"
    # Exactly one client, for this agent and this target only.
    (cid,) = gateway.enrolled()
    assert cid.startswith(f"{PREFIX}{node.id}-hal-"[:50])
    added = tomllib.loads(gateway.files.config.read_text())["clients"][cid]
    assert added["access"] == {"hal": {}} and node.name in added["label"]
    assert ("connect", "hal", None) in gateway.calls
    # Opening it again neither adds a client nor reconnects a connected route.
    before = len(gateway.calls)
    client.post(f"/api/agents/{node.id}/bridge/hal/open")
    assert gateway.enrolled() == [cid] and gateway.calls[before:] == []


def test_a_running_session_can_use_a_bridge_from_the_moment_it_is_opened(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok)
    session = tokens(services, node)
    assert sorted(session) == ["compute-hal", "compute-rosi"]
    assert session["compute-hal"] != session["compute-rosi"]
    # It sees both, and the gateway refuses both.
    assert gateway.accepts(session["compute-hal"]) == []
    for _ in range(2):  # also after closing and opening again
        client.post(f"/api/agents/{node.id}/bridge/hal/open")
        assert gateway.accepts(session["compute-hal"]) == ["hal"]
        assert gateway.accepts(session["compute-rosi"]) == []
        client.post(f"/api/agents/{node.id}/bridge/hal/close")
        assert gateway.accepts(session["compute-hal"]) == []
    assert tokens(services, node) == session


def test_the_mcp_servers_come_from_the_kit(client, env, monkeypatch):
    services, terok, _gateway = env
    monkeypatch.setenv("AGENT_DASHBOARD_COMPUTEMCP_CONTAINER_URL", "http://host:2222")
    bridge = services.get("bridge")
    node = terok_agent(services, terok)
    for server in asyncio.run(bridge.mcp_servers(node)):
        assert server["command"] == mounts.LAUNCHER
        assert server["env"]["COMPUTEMCP_GATEWAY"] == "http://host:2222"
    monkeypatch.delenv("AGENT_DASHBOARD_COMPUTEMCP_CONTAINER_URL")  # the socket in the kit
    assert "COMPUTEMCP_GATEWAY" not in asyncio.run(bridge.mcp_servers(node))[0]["env"]
    bridge.provisioned = False  # the launcher is not in this container
    assert tokens(services, node) == {}


def test_mcp_servers_never_fail_a_session_start(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok, bridge_targets=["hal"])
    gateway.up = False
    assert sorted(tokens(services, node)) == ["compute-hal", "compute-rosi"]
    gateway.files.config.write_text("broken")
    services.get("bridge")._info = None
    assert tokens(services, node) == {}


def test_agents_are_told_that_only_the_user_opens_bridges(client, env):
    services, terok, _gateway = env
    bridge = services.get("bridge")
    text = asyncio.run(bridge.instructions(terok_agent(services, terok)))
    assert "`compute-hal`" in text and "Only the user opens a bridge" in text
    assert asyncio.run(bridge.instructions(AgentNode(id="x", name="x", runtime="fake"))) is None


def test_a_bridge_offered_later_needs_one_restart(client, env, monkeypatch):
    services, terok, _gateway = env
    node = terok_agent(services, terok)
    monkeypatch.setattr(services.sessions, "is_running", lambda agent_id: True)
    put_offer(client, "hal", "dashboard", False)
    tokens(services, node)
    put_offer(client, "hal", f"node:{node.id}", True)
    data = refresh(services, node.id)
    assert target(data, "hal")["needs_restart"] and not target(data, "rosi")["needs_restart"]
    tokens(services, node)  # the restarted session
    assert not target(refresh(services, node.id), "hal")["needs_restart"]


def test_closing_removes_the_client_but_keeps_the_route(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok)
    other = terok_agent(services, terok, name="other")
    client.post(f"/api/agents/{node.id}/bridge/hal/open")
    client.post(f"/api/agents/{other.id}/bridge/hal/open")
    mine, theirs = gateway.enrolled()
    # Clients of older versions have their hash in tokens.toml.
    gateway.files.tokens.write_text(f'[tokens]\n"{mine}" = "x"\n"{theirs}" = "y"\n')
    gateway.jobs_ = [
        {"job_id": "j1", "target": "hal", "owner": mine, "state": "ready"},
        {"job_id": "j2", "target": "hal", "owner": theirs, "state": "ready"},
        {"job_id": "j3", "target": "hal", "owner": mine, "state": "terminal"},
    ]
    r = client.post(f"/api/agents/{node.id}/bridge/hal/close")
    assert r.status_code == 200, r.text
    hal = target(r.json(), "hal")
    assert hal["state"] == "Closed" and not hal["wanted"] and not hal["enrolled"]
    assert ("close_sessions", mine) in gateway.calls
    assert [c for c in gateway.calls if c[0] == "cancel_job"] == [("cancel_job", "j1")]
    assert ("reload",) in gateway.calls
    config = gateway.files.config.read_text()
    assert mine not in config and theirs in config
    tokens = gateway.files.tokens.read_text()
    assert mine not in tokens and theirs in tokens
    assert gateway.routes["hal"]["state"] == "connected"  # other agents keep using it
    assert target(get(client, other.id), "hal")["state"] == "Open"


def test_a_dropped_route_closes_the_bridge_until_the_next_click(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok)
    client.post(f"/api/agents/{node.id}/bridge/hal/open")
    before = connects(gateway)
    gateway.routes["hal"].update(state="failed", last_error="broken pipe")
    for _ in range(3):
        services.get("bridge")._routes_at = 0.0  # the drop is seen at the next gateway read
        hal = target(refresh(services, node.id), "hal")
        assert hal["state"] == "Closed" and not hal["wanted"] and not hal["enrolled"]
        assert "connection was lost" in hal["error"] and "broken pipe" in hal["error"]
    assert connects(gateway) == before and gateway.enrolled() == []
    r = client.post(f"/api/agents/{node.id}/bridge/hal/open")
    hal = target(r.json(), "hal")
    assert hal["state"] == "Open" and not hal["error"] and connects(gateway) == before + 1


def test_a_client_removed_behind_our_back_is_added_again(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok)
    client.post(f"/api/agents/{node.id}/bridge/hal/open")
    (cid,) = gateway.enrolled()
    revoke(gateway.files.config, gateway.files.tokens, cid)
    asyncio.run(gateway.reload())
    assert gateway.enrolled() == []
    refresh(services, node.id)
    assert gateway.enrolled() == [cid]


def test_a_close_the_gateway_missed_is_made_up_for(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok)
    client.post(f"/api/agents/{node.id}/bridge/hal/open")
    (cid,) = gateway.enrolled()
    gateway.up = False
    assert client.post(f"/api/agents/{node.id}/bridge/hal/close").status_code == 409
    # Out of the file at once, and out of the running gateway as soon as it answers.
    assert cid not in gateway.files.config.read_text()
    assert services.graph.get_agent(node.id).bridge_targets == []
    gateway.up = True
    asyncio.run(services.get("bridge").poll_once())
    assert gateway.enrolled() == [] and ("close_sessions", cid) in gateway.calls


def test_one_click_is_one_attempt(client, env):
    services, terok, gateway = env
    gateway.connect_error = "Permission denied (publickey)"
    node = terok_agent(services, terok)
    for clicks in (1, 2):
        r = client.post(f"/api/agents/{node.id}/bridge/hal/open")
        assert r.status_code == 409 and "Permission denied" in r.text and "once more" in r.text
        assert services.graph.get_agent(node.id).bridge_targets == []
        for _ in range(3):
            asyncio.run(services.get("bridge").poll_once())
        assert connects(gateway) == clicks and gateway.enrolled() == []
    hal = target(get(client, node.id), "hal")
    assert hal["state"] == "Closed" and "Permission denied" in hal["error"]
    gateway.connect_error = None
    r = client.post(f"/api/agents/{node.id}/bridge/hal/open")
    assert target(r.json(), "hal")["state"] == "Open"


def test_second_factor_target_asks_the_panel(client, tmp_path):
    services, terok, gateway = make_env(
        client, tmp_path, targets={"rosi": {"interactive_auth": True}}
    )
    node = terok_agent(services, terok, name="Worker")
    r = client.post(f"/api/agents/{node.id}/bridge/rosi/open")
    assert r.status_code == 200, r.text
    rosi = target(r.json(), "rosi")
    assert rosi["login"] and "second factor" in rosi["prompt"] and rosi["enrolled"]
    assert rosi["state"] == "Unavailable"
    assert connects(gateway) == 0  # never without the factor
    items = services.get("attention").list(open_only=True, agent=node.id)
    assert any("second factor" in i.summary for i in items)

    bad = client.post(f"/api/agents/{node.id}/bridge/rosi/factor", json={"factor": "000000"})
    assert bad.status_code == 409 and "second factor" in bad.text
    ok = client.post(f"/api/agents/{node.id}/bridge/rosi/factor", json={"factor": "123456"})
    assert ok.status_code == 200, ok.text
    rosi = target(ok.json(), "rosi")
    assert rosi["state"] == "Open" and not rosi["login"]
    assert not services.get("attention").list(open_only=True, agent=node.id)
    # The factor is passed on once and never stored.
    assert "123456" not in (services.config.state_dir / "compute-clients.json").read_text()


@pytest.mark.parametrize("banner", [b"SSH-2.0-OpenSSH_9.6\r\n", b""])
def test_open_means_that_the_container_answers(client, env, banner):
    """A connected route says nothing about the container behind it."""
    services, terok, gateway = env
    node = terok_agent(services, terok)
    server = socket.create_server(("127.0.0.1", 0))

    def answer():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                conn.sendall(banner)

    threading.Thread(target=answer, daemon=True).start()
    gateway.routes["hal"]["local_port"] = server.getsockname()[1]
    r = client.post(f"/api/agents/{node.id}/bridge/hal/open")
    assert r.status_code == (200 if banner else 409)
    assert ("container there does not answer" in r.text) is (not banner)
    hal = target(refresh(services, node.id), "hal")
    server.close()
    assert hal["route"] == "connected" and hal["wanted"] is bool(banner)
    assert hal["state"] == ("Open" if banner else "Closed")


def test_factor_needs_an_open_bridge(client, tmp_path):
    services, terok, _gateway = make_env(
        client, tmp_path, targets={"rosi": {"interactive_auth": True}}
    )
    node = terok_agent(services, terok)
    r = client.post(f"/api/agents/{node.id}/bridge/rosi/factor", json={"factor": "1"})
    assert r.status_code == 409


def test_unknown_target(client, env):
    services, terok, _gateway = env
    node = terok_agent(services, terok)
    assert client.post(f"/api/agents/{node.id}/bridge/nowhere/open").status_code == 404


def test_deleting_an_agent_removes_its_clients(client, env):
    services, terok, gateway = env
    node = terok_agent(services, terok)
    client.post(f"/api/agents/{node.id}/bridge/hal/open")
    (cid,) = gateway.enrolled()
    services.graph.mutate(lambda s: s.remove_node(node.id))
    asyncio.run(services.get("bridge").reconcile())
    assert cid not in gateway.files.config.read_text()
    assert services.get("bridge").store.of_agent(node.id) == []


def put_offer(client, bridge, scope, offered, confirm=True):
    body = {"scope": scope, "offered": offered, "confirm": confirm}
    return client.put(f"/api/bridges/{bridge}/offer", json=body)


def test_events_only_on_change(client, env):
    services, terok, _gateway = env
    node = terok_agent(services, terok)
    published = []
    services.bus.subscribe("bridge.state", lambda e: published.append(e.data))
    refresh(services, node.id)
    refresh(services, node.id)
    assert len(published) == 1
    client.post(f"/api/agents/{node.id}/bridge/hal/open")
    assert target(published[-1], "hal")["state"] == "Open"


# ---------------------------------------------------------------------- state mapping


def test_flapping_suppressed():
    t = Track()
    t.apply("Open", 1.0)
    for i in range(2):
        t.apply("Unavailable", 2.0 + i)
        assert t.state == "Open" and t.observed == "Unavailable"
    t.apply("Unavailable", 5.0)
    assert t.state == "Unavailable"


def test_unknown_goes_straight_to_unavailable():
    t = Track()
    t.apply("Unavailable", 1.0)
    assert t.state == "Unavailable"


def test_connecting_keeps_the_last_state():
    t = Track()
    t.apply("Open", 1.0)
    t.apply("Unknown", 2.0)
    assert t.state == "Open" and t.observed == "Unknown"


# ---------------------------------------------------------------------- revocation


def test_revoke_removes_only_the_dashboard_block(tmp_path):
    config = tmp_path / "config.toml"
    tokens = tmp_path / "tokens.toml"
    cid = client_id("abc", "hal")
    config.write_text(
        "# operator comment\n[server]\nallow_enrollment = true\n\n"
        "[clients.laptop.access.hal]\n\n"
        f'[clients.{cid}]\nlabel = "x"\naccess = {{ "hal" = {{ "max-jobs" = 1 }} }}\n\n'
        '[targets.hal]\nssh_targets = ["hal"]\n'
    )
    tokens.write_text(f'[tokens]\nlaptop = "sha256:1"\n"{cid}" = "sha256:2"\n')
    tokens.chmod(0o600)
    assert revoke(config, tokens, cid) is True
    text = config.read_text()
    assert "[clients.laptop.access.hal]" in text and "# operator comment" in text
    assert cid not in text and "[targets.hal]" in text
    assert "laptop" in tokens.read_text() and cid not in tokens.read_text()
    assert tokens.stat().st_mode & 0o777 == 0o600
    assert revoke(config, tokens, cid) is False
    with pytest.raises(ValueError):
        revoke(config, tokens, "laptop")


def test_activate_adds_only_the_dashboard_block(tmp_path):
    config = tmp_path / "config.toml"
    before = "# mine\n[server]\nport = 1\n\n[clients.laptop.access.hal]\nmax-jobs = 1"
    config.write_text(before)
    config.chmod(0o600)
    record = ClientRecord("agentdash-a-hal-1", "a", "hal", "secret")
    assert activate(config, record, 'a "quoted"\nname\x7f') is True
    assert activate(config, record, "again") is False
    text = config.read_text()
    assert text.startswith(before) and "secret" not in text
    assert config.stat().st_mode & 0o777 == 0o600
    assert revoke(config, tmp_path / "none", record.client_id) is True
    assert config.read_text().strip() == before
    with pytest.raises(ValueError):
        activate(config, ClientRecord("laptop", "a", "hal", "t"), "x")
    config.write_text("broken [")
    with pytest.raises(ValueError):
        activate(config, record, "x")
    assert config.read_text() == "broken ["


def test_new_access_changes_only_the_clients_access(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("# mine\n[server]\nport = 1\n")
    record = ClientRecord("agentdash-a-hal.cuda-1", "a", "hal.cuda", "secret")
    assert activate(config, record, "x")
    config.write_text(config.read_text() + "\n[clients.laptop.access.hal]\n")
    before, tree = config.read_text(), {"hal": {"max-jobs": 3}}
    assert set_access(config, {record.client_id: tree, "agentdash-none": tree}) == before
    assert set_access(config, {record.client_id: tree}) is None
    clients = tomllib.loads(config.read_text())["clients"]
    assert clients[record.client_id]["access"] == tree
    assert clients["laptop"] == {"access": {"hal": {}}}
    assert config.read_text().startswith("# mine\n")
    with pytest.raises(ValueError):
        set_access(config, {"laptop": tree})


def test_client_ids_are_valid_gateway_names():
    cid = client_id("x" * 80, "a-very-long-target-name")
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", cid)
    assert client_id("a", "hal") != client_id("a", "hal")  # never reused after a revoke


def test_store_is_private(tmp_path):
    store = ClientStore(tmp_path / "s.json")
    store.put(ClientRecord(client_id="agentdash-a", agent="a", target="hal", token="t"))
    assert (tmp_path / "s.json").stat().st_mode & 0o777 == 0o600
    assert store.get("a", "hal").token == "t" and store.get("a", "rosi") is None
    store.drop("agentdash-a")
    assert store.of_agent("a") == []


# ---------------------------------------------------------------------- gateway configuration


def test_config_includes_are_merged(tmp_path):
    (tmp_path / "systems").mkdir()
    (tmp_path / "config.toml").write_text('include = ["systems/*.toml"]\n[server]\nport = 2222\n')
    (tmp_path / "systems" / "hal.toml").write_text('[targets.hal]\nssh_targets = ["hal"]\n')
    (tmp_path / "systems" / "rosi.toml").write_text(
        "[targets.rosi]\ninteractive_auth = true\n"
        '[targets.rosi.queues.gpu]\npartition = "gpu"\n'
        '[targets.rosi.bundle]\nsource = "x"\n'
    )
    merged = _load_merged(tmp_path / "config.toml")
    assert set(merged["targets"]) == {"hal", "rosi"}
    targets = GatewayFiles(tmp_path).targets()
    assert not targets["hal"].interactive_auth and not targets["hal"].multijob
    assert targets["rosi"].interactive_auth and targets["rosi"].multijob


# ---------------------------------------------------------------------- client kit


def test_kit_launcher_and_specs(tmp_path):
    kit = tmp_path / "kit"
    with pytest.raises(FileNotFoundError):
        mounts.volume_specs(kit)
    with pytest.raises(FileNotFoundError):
        mounts.build_kit(kit, source=tmp_path / "missing")
    source = tmp_path / "computeMCP"
    source.mkdir()
    (source / "pyproject.toml").write_text("")
    fake_python = tmp_path / "python"
    fake_python.write_text(
        "#!/bin/sh\n"
        'for a; do case "$a" in --wheel-dir|--dest) next=1;; *) '
        '[ -n "$next" ] && dir="$a" && next=;; esac; done\n'
        'touch "$dir/computeMCP_gateway-0.2.0-py3-none-any.whl" "$dir/pip-25.3-py3-none-any.whl"\n'
    )
    fake_python.chmod(0o755)
    mounts.build_kit(kit, source=source, python=str(fake_python))
    assert mounts.kit_ready(kit)
    assert mounts.volume_specs(kit) == [f"{kit}:{mounts.KIT_TARGET}:ro,z"]
    launcher = (kit / "bin" / "computemcp-mcp").read_text()
    assert "bin/mcp-server.py" in launcher and "--no-index" in launcher
    assert ">&2" in launcher  # stdout belongs to MCP
    assert mounts.shield_grant(2222) == "localhost:2222"


# ---------------------------------------------------------------------- servers in sessions


SERVER = {
    "name": "compute-hal",
    "command": mounts.LAUNCHER,
    "args": [],
    "env": {"COMPUTEMCP_GATEWAY": "http://h:2222", "COMPUTEMCP_TOKEN": "tok"},
}


def test_acp_sessions_get_stdio_servers():
    from agent_dashboard.runtime.terok.runtime import acp_stdio_server

    server = acp_stdio_server(SERVER)
    assert server.name == "compute-hal" and server.command == mounts.LAUNCHER
    assert {e.name: e.value for e in server.env} == SERVER["env"]
    dumped = server.model_dump(by_alias=True, exclude_none=True)
    assert dumped["args"] == [] and dumped["command"] == mounts.LAUNCHER


def test_claude_api_sessions_get_an_mcp_config():
    import json

    from agent_dashboard.runtime.claude_api.runtime import headless_launch

    agent = AgentNode(id="a", name="a", runtime="terok", agent_cli="claude-api")
    common = dict(
        podman="podman",
        container="c",
        workspace="/w",
        mailbox="/m",
        shared_bin="/b",
        instructions=None,
        model=None,
        session_id="s",
        resume=False,
    )
    assert "--mcp-config" not in headless_launch(agent, **common).argv
    argv = headless_launch(agent, **common, mcp_servers=[SERVER]).argv
    config = json.loads(argv[argv.index("--mcp-config") + 1])
    assert config["mcpServers"]["compute-hal"] == {
        "type": "stdio",
        "command": mounts.LAUNCHER,
        "args": [],
        "env": SERVER["env"],
    }


def test_example_gateway_config_is_understood():
    from pathlib import Path

    examples = Path(__file__).parents[2] / "docs" / "examples" / "computemcp"
    targets = GatewayFiles(examples).targets()
    assert set(targets) == {"hal", "rosi"}
    assert not targets["hal"].interactive_auth and not targets["hal"].multijob
    assert targets["rosi"].interactive_auth and targets["rosi"].multijob


def test_default_kit_source_is_pinned_to_a_commit():
    """An unpinned git URL would build the kit from the default branch, not the tested commit."""
    url, _, ref = mounts.DEFAULT_SOURCE.rpartition("@")
    assert url == "git+https://github.com/psychocoderHPC-bot/computeMCP"
    assert re.fullmatch(r"[0-9a-f]{40}", ref)
