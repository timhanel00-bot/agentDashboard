"""One-click setup of the computeMCP gateway: which steps run, and what is never touched."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agent_dashboard.bridge import ssh_config
from agent_dashboard.bridge.clients import ClientRecord
from agent_dashboard.bridge.gateway import GatewayFiles
from agent_dashboard.bridge.host_setup import (
    UNIT,
    USER_UNIT,
    HostSetup,
    RestartNeeded,
    SetupError,
)
from agent_dashboard.bridge.models import NewTarget
from agent_dashboard.domain.settings import SettingsOverrides
from agent_dashboard.testing import FakeComputeGateway, create_agent

TARGET = NewTarget(name="gpu", ssh_host="gpu").model_dump()
PIN = "SHA256:" + "a" * 43
MANUAL = NewTarget(
    name="gpu", manual={"hostname": "gpu.example.org"}, host_key_sha256=PIN
).model_dump()
CONFIG = "[server]\nallow_enrollment = true\n\n[ssh]\n"


class RecordingSetup(HostSetup):
    """Records commands instead of running them."""

    def __init__(self, tmp_path, user_unit=False):
        super().__init__(tmp_path / "state")
        self.unit = tmp_path / "units" / UNIT
        self.user_unit = user_unit
        self.running = True
        self.refuse = False
        self.calls: list[tuple[list[str], str | None]] = []

    def _run(self, argv, stdin=None, check=True):  # type: ignore[override]
        self.calls.append((argv, stdin))
        if argv[1:3] == ["-m", "venv"]:
            self.venv.mkdir(parents=True)
        if argv[0] == "ssh-keygen":
            Path(argv[-1]).write_text("key")
        if stdin and "run_bootstrap" in argv[2]:
            config = Path(json.loads(stdin)["config"])
            config.parent.mkdir()
            config.write_text("[server]\nallow_enrollment = true\n\n[ssh]\n")
        if stdin and "run_add_target" in argv[2] and self.refuse:
            raise SetupError("refused")
        missing = ("cat" in argv and not self.user_unit) or (
            "is-active" in argv and not (self.running and argv[-1] == UNIT)
        )
        return subprocess.CompletedProcess(argv, 1 if missing else 0, "", "")

    def ran(self, *words) -> bool:
        return any(all(w in argv for w in words) for argv, _ in self.calls)


def files_with(tmp_path, text=None) -> GatewayFiles:
    files = GatewayFiles(tmp_path / "gateway")
    if text is not None:
        files.directory.mkdir()
        files.config.write_text(text)
    return files


def test_install_bootstraps_and_starts_the_service(tmp_path):
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path)
    setup.install(files, 2222)
    scripts = [json.loads(stdin) for _, stdin in setup.calls if stdin]
    assert scripts == [{"config": str(files.config), "port": 2222}]
    assert setup.ran("restart", UNIT) and not setup.ran("ssh-keygen")
    # A new gateway starts with its own SSH hosts file, so a manual host needs no restart.
    assert ssh_config.configured(files) == str(ssh_config.managed_path(files))
    assert setup.add_target(files, MANUAL) is False
    assert str(files.config) in setup.unit.read_text()
    setup.calls.clear()
    setup.install(files, 2222)
    assert not setup.ran("venv")  # the installed version is reused


def test_install_keeps_an_existing_config(tmp_path):
    text = "[server]\nallow_enrollment = true\n"
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, text)
    setup.install(files, 2222)
    assert not any(stdin for _, stdin in setup.calls)
    assert files.config.read_text() == text


def test_install_refuses_a_config_without_enrollment(tmp_path):
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, "[server]\n")
    with pytest.raises(SetupError, match="allow_enrollment"):
        setup.install(files, 2222)
    assert setup.calls == []


def test_install_starts_the_users_own_service(tmp_path):
    setup = RecordingSetup(tmp_path, user_unit=True)
    setup.install(files_with(tmp_path), 2222)
    assert setup.ran("enable", "--now", USER_UNIT)
    assert not setup.ran("venv") and not setup.unit.exists()


def test_add_target_refuses_a_known_name(tmp_path):
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, "[targets.GPU]\n")
    with pytest.raises(SetupError, match="already exists"):
        setup.add_target(files, TARGET)
    assert setup.calls == []


def test_a_host_from_the_ssh_config_leaves_the_ssh_folder_alone(tmp_path, monkeypatch):
    home = tmp_path / "user"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh").chmod(0)  # any access would fail
    monkeypatch.setenv("HOME", str(home))
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, CONFIG)
    setup.install(files, 2222)
    assert setup.add_target(files, TARGET) is False
    commands = " ".join(" ".join(argv) + (stdin or "") for argv, stdin in setup.calls)
    assert ".ssh" not in commands and setup.default_key(files).exists()
    assert files.config.read_text() == CONFIG  # the gateway keeps using the user's file


def test_the_first_manual_host_asks_before_restarting(tmp_path):
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, CONFIG)
    with pytest.raises(RestartNeeded):
        setup.add_target(files, MANUAL)
    assert files.config.read_text() == CONFIG and not setup.default_key(files).exists()
    assert not setup.ran("restart")
    assert setup.add_target(files, {**MANUAL, "restart_gateway": True}) is True
    assert setup.ran("restart", UNIT)
    assert "HostName gpu.example.org" in ssh_config.managed_path(files).read_text()
    sent = json.loads(setup.calls[-1][1])
    assert sent["ssh_host"] == "agentdash-gpu" and sent["route_pin"] == PIN


def test_a_gateway_started_by_hand_is_not_restarted(tmp_path):
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, CONFIG)
    setup.running = False
    with pytest.raises(SetupError, match="does not run as a service"):
        setup.add_target(files, {**MANUAL, "restart_gateway": True})
    assert files.config.read_text() == CONFIG


def test_a_refused_target_leaves_no_host_behind(tmp_path):
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, CONFIG)
    setup.refuse = True
    with pytest.raises(SetupError, match="refused"):
        setup.add_target(files, {**MANUAL, "restart_gateway": True})
    assert "agentdash-gpu" not in ssh_config.managed_path(files).read_text()


def test_key_paths(tmp_path):
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, CONFIG)
    for key in (tmp_path / "none" / "key", tmp_path / "key.pub", tmp_path):
        with pytest.raises(SetupError):
            setup.add_target(files, {**TARGET, "container_key": str(key)})
    manual = {**MANUAL["manual"], "identity_file": str(tmp_path / "missing")}
    with pytest.raises(SetupError, match="no key file"):
        setup.add_target(files, {**MANUAL, "manual": manual})
    own = tmp_path / "own"
    own.write_text("mine")
    setup.add_target(files, {**TARGET, "container_key": str(own)})
    assert own.read_text() == "mine"  # an existing file is used, never replaced


@pytest.mark.parametrize(
    "include",
    [
        'include = ["systems/gpu.toml"]',
        'include = ["systems/hal.toml", "systems/gpu.toml"]',
        'include = [\n    "systems/gpu.toml",\n    "systems/hal.toml",\n]',
    ],
)
def test_remove_target(tmp_path, include):
    setup = RecordingSetup(tmp_path)
    files = files_with(tmp_path, f"# mine\n{include}\n{CONFIG}")
    (files.directory / "systems").mkdir()
    for name in ("hal", "gpu"):
        (files.directory / "systems" / f"{name}.toml").write_text(f"[targets.{name}]\n")
    had_hal = "hal" in include
    setup.remove_target(files, "gpu")
    assert set(files.targets()) == ({"hal"} if had_hal else set())
    assert files.config.read_text().startswith("# mine\n") and CONFIG in files.config.read_text()
    assert (files.directory / "systems" / "gpu.toml.removed").is_file()


def test_remove_target_refuses_one_inside_the_main_file(tmp_path):
    text = CONFIG + "[targets.gpu]\n"
    setup, files = RecordingSetup(tmp_path), files_with(tmp_path, text)
    with pytest.raises(SetupError, match="remove it there"):
        setup.remove_target(files, "gpu")
    assert files.config.read_text() == text


def test_setup_endpoint_installs_once(client, tmp_path):
    bridge = client.app.state.services.get("bridge")
    bridge.gateway = gateway = FakeComputeGateway(tmp_path / "gw", {})
    gateway.up = False
    installs = []

    def install(files, port):
        installs.append(port)
        gateway.up = True

    bridge.host.install = install
    for _ in range(2):
        r = client.post("/api/bridge/setup")
        assert r.status_code == 200 and r.json()["available"] is True, r.text
    assert len(installs) == 1


def test_setup_endpoint_reports_the_reason(client):
    def install(files, port):
        raise SetupError("pip failed: no network")

    client.app.state.services.get("bridge").host.install = install
    r = client.post("/api/bridge/setup")
    assert r.status_code == 409 and "no network" in r.text


def test_add_target_endpoint_reloads_the_gateway(client, tmp_path):
    bridge = client.app.state.services.get("bridge")
    bridge.gateway = gateway = FakeComputeGateway(tmp_path / "gw", {})
    added = []
    bridge.host.add_target = lambda files, target: bool(added.append(target))
    body = {"name": "gpu", "ssh_host": "gpu"}
    r = client.post("/api/bridge/targets", json={**body, "gpus": ["nvidia"]})
    assert r.status_code == 200, r.text
    assert added[0]["storage"] == "$HOME/computemcp" and ("reload",) in gateway.calls
    for bad in ({"name": "../x"}, {"ssh_host": "-oProxyCommand=x"}, {"storage": "$(id)"}):
        assert client.post("/api/bridge/targets", json={**body, **bad}).status_code == 422


def test_add_target_endpoint_asks_for_the_restart(client, tmp_path):
    def add_target(files, target):
        raise RestartNeeded

    bridge = client.app.state.services.get("bridge")
    bridge.gateway = FakeComputeGateway(tmp_path / "gw", {})
    bridge.host.add_target = add_target
    body = {"name": "gpu", "manual": {"hostname": "gpu.example.org"}, "host_key_sha256": PIN}
    r = client.post("/api/bridge/targets", json=body)
    assert r.status_code == 409 and '"needs_restart":true' in r.text.replace(" ", "")


def test_remove_target_endpoint_unticks_and_revokes(client, tmp_path):
    services = client.app.state.services
    bridge = services.get("bridge")
    bridge.gateway = gateway = FakeComputeGateway(tmp_path / "gw")
    agent = create_agent(client)
    services.graph.update_agent(agent["id"], bridge_targets=["hal", "rosi"])
    general = services.settings.general()
    services.settings.save(general.model_copy(update={"bridge_targets": ["hal", "rosi"]}))
    services.projects.update(agent["project"], settings=SettingsOverrides(bridge_targets=["hal"]))
    client_id = "agentdash-x-hal-1"
    bridge.store.put(ClientRecord(client_id, agent["id"], "hal", "t"))
    removed = []
    bridge.host.remove_target = lambda files, name: removed.append(name)
    assert client.delete("/api/bridge/targets/none").status_code == 404
    r = client.delete("/api/bridge/targets/hal")
    assert r.status_code == 200 and removed == ["hal"], r.text
    assert services.graph.get_agent(agent["id"]).bridge_targets == ["rosi"]
    assert services.settings.general().bridge_targets == ["rosi"]
    assert services.projects.get(agent["project"]).settings.bridge_targets == []
    assert bridge.store.of_target("hal") == [] and ("close_sessions", client_id) in gateway.calls


def test_the_ssh_config_is_read_only_on_request(client, tmp_path, monkeypatch):
    home = tmp_path / "user"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "config").write_text("Host hal\n  HostName secret.example.org\n")
    monkeypatch.setenv("HOME", str(home))
    client.app.state.services.get("bridge").gateway = FakeComputeGateway(tmp_path / "gw", {})
    info = client.get("/api/bridge/targets?refresh=true")
    assert info.json()["ssh_config"] == str(home / ".ssh" / "config") and "hal" not in info.text
    r = client.post("/api/bridge/ssh-hosts")
    assert r.json()["hosts"] == ["hal"] and "secret" not in r.text
    (home / ".ssh" / "config").unlink()
    assert client.post("/api/bridge/ssh-hosts").status_code == 409
