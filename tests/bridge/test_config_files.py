"""The gateway's TOML files in the editor: which ones open, what is kept out, and safe saving."""

from __future__ import annotations

import os
import tomllib

import pytest

from agent_dashboard.bridge import config_files
from agent_dashboard.bridge.clients import ClientRecord, activate
from agent_dashboard.bridge.gateway import GatewayError, GatewayFiles
from agent_dashboard.bridge.host_setup import HostSetup

OPERATOR = "sha256:" + "a" * 64
HAL = """[targets.hal]
ssh_targets = ["hal"]
client_key = "systems/hal.key.toml"

[targets.hal.bundle]
source = "computemcp-container"

[targets.hal.container]
runtime = "docker"
storage-root = "$HOME/computemcp"
"""


@pytest.fixture
def files(tmp_path):
    files = GatewayFiles(tmp_path / "gw")
    systems = files.directory / "systems"
    systems.mkdir(parents=True)
    files.tokens.write_text('[tokens]\nadmin = "x"\n')
    files.operator_token.write_text("operator\n")
    (tmp_path / "other.toml").write_text("[sessions]\n")
    (systems / "hal.toml").write_text(HAL)
    (systems / "hal.key.toml").write_text("key")
    (systems / "link.toml").symlink_to(files.tokens)
    os.link(files.tokens, systems / "hard.toml")
    names = ["hal", "hal.key", "link", "hard"]
    include = [f"systems/{n}.toml" for n in names] + ["../other.toml", "operator.token"]
    files.config.write_text(
        f"config-version = 2\ninclude = {include}\n\n[sessions]\n\n"
        f'[clients.admin]\ntoken_hash = "{OPERATOR}"\nadmin = true\naccess = {{}}\n'.replace(
            "'", '"'
        )
    )
    return files


def test_only_configuration_files_open(files):
    found = {f.name: f.reason for f in config_files.listing(files)}
    assert [n for n, reason in found.items() if not reason] == ["config.toml", "systems/hal.toml"]
    assert "outside" in found[str(files.directory.parent / "other.toml")]
    for name in (
        "tokens.toml",  # also what systems/link.toml leads to
        "operator.token",
        "systems/hard.toml",
        "systems/hal.key.toml",
        "systems/link.toml",
        "../other.toml",
        "systems/../config.toml",
        str(files.config),
    ):
        with pytest.raises(config_files.NotEditable):
            config_files.find(files, name)


def test_clients_stay_out_of_the_text_and_cannot_be_lost(files):
    record = ClientRecord("agentdash-a-hal-1", "a", "hal", "secret")
    activate(files.config, record, "task", 2)
    raw = files.config.read_text()
    view = config_files.view(raw)
    assert "agentdash-" not in view.text and OPERATOR not in view.text
    assert config_files.restore(view.text, view) == raw

    # A task that opens a bridge meanwhile is no conflict, and it is there after saving.
    activate(files.config, ClientRecord("agentdash-b-hal-2", "b", "hal", "other"), "task b")
    now = config_files.view(files.config.read_text())
    assert now.hash == view.hash
    new = config_files.restore(
        view.text.replace("[sessions]", "[sessions]\nidle_timeout = 60"), now
    )
    data = tomllib.loads(new)
    assert set(data["clients"]) == {"admin", "agentdash-a-hal-1", "agentdash-b-hal-2"}
    assert data["clients"]["admin"]["token_hash"] == OPERATOR
    assert config_files.view(new).text == view.text.replace(
        "[sessions]", "[sessions]\nidle_timeout = 60"
    )
    for text, line in (
        ("[sessions\n", 1),
        ("\n[clients.agentdash-x]\n", 2),
        ("a = '<hidden 1>\n", 1),
    ):
        with pytest.raises(config_files.EditError) as exc:
            config_files.restore(text, now)
        assert exc.value.line == line


def test_a_change_is_checked_saved_and_put_back(client, services, tmp_path):
    from agent_dashboard.testing import FakeComputeGateway

    gateway = FakeComputeGateway(tmp_path / "gw", {"hal": {}}, own_files=True)
    bridge = services.get("bridge")
    bridge.gateway = gateway
    bridge.host.can_restart = lambda: True  # type: ignore[method-assign]
    loader = {"error": ""}
    bridge.host.check_config = lambda files, changed: loader["error"]  # type: ignore[method-assign]
    path = gateway.files.directory / "systems" / "hal.toml"
    path.chmod(0o640)
    old = path.read_text()
    opened = client.get("/api/compute/config/file", params={"name": "systems/hal.toml"}).json()
    body = {
        "name": opened["name"],
        "hash": opened["hash"],
        "text": old.replace("[targets.hal.bundle]", "[targets.hal.bundle]\nprovision-env = ['x']"),
    }
    # The check writes nothing and names what would run; the loader's message gets its line.
    r = client.post("/api/compute/config/check", json=body).json()
    assert not r["saved"] and not r["problems"] and "provision-env of hal" in r["commands"][0]
    loader["error"] = "[targets.hal.container] has unknown key(s): image"
    r = client.put("/api/compute/config/file", json=body).json()
    line = body["text"].split("\n").index('image = "ubuntu:24.04"') + 1
    assert not r["saved"] and r["problems"][0]["line"] == line and path.read_text() == old
    loader["error"] = ""

    # The gateway refuses: the old text comes back.
    real, refuse = gateway.reload, [True]

    async def reload():
        if refuse and refuse.pop():
            raise GatewayError(400, "no")
        await real()

    gateway.reload = reload
    r = client.put("/api/compute/config/file", json=body).json()
    assert not r["saved"] and r["problems"][0]["message"] == "no" and path.read_text() == old

    r = client.put("/api/compute/config/file", json=body).json()
    assert r["saved"] and path.read_text() == body["text"]
    assert path.stat().st_mode & 0o777 == 0o640 and r["file"]["hash"] != opened["hash"]
    r = client.put("/api/compute/config/file", json=body)
    assert r.status_code == 409 and r.json()["detail"]["changed"]
    r = client.get("/api/compute/config/file", params={"name": "tokens.toml"})
    assert r.status_code == 403

    # Session limits are written at once and wait for a restart.
    r = client.put(
        "/api/compute/config/sessions", json={"max_per_client": 64, "idle_timeout": 7200}
    ).json()
    assert r["restart"] == ["sessions.idle_timeout", "sessions.max_per_client"]
    assert tomllib.loads(gateway.files.config.read_text())["sessions"]["max_per_client"] == 64
    assert client.post("/api/compute/gateway/restart", json={}).status_code == 409


def test_the_gateways_loader_decides(files, tmp_path, monkeypatch):
    """With computeMCP installed here: its loader reads the edited copy, not the files."""
    pytest.importorskip("compute_mcp")
    import sys

    setup = HostSetup(tmp_path / "state")
    monkeypatch.setattr(setup, "gateway_python", lambda: sys.executable)
    hal = files.directory / "systems" / "hal.toml"
    # One relative and one absolute entry: both lead to the copy.
    for entry in ("systems/hal.toml", str(hal)):
        config = (
            f'config-version = 2\ninclude = ["{entry}"]\n'
            f'[clients.a]\ntoken_hash = "{OPERATOR}"\naccess = {{ hal = {{}} }}\n'
        )
        files.config.write_text(config)
        assert setup.check_config(files, {}) == ""
        error = setup.check_config(files, {hal.resolve(): HAL + "cores = 4\n"})
        assert error == "[targets.hal.container] has unknown key(s): cores"
        assert config_files.locate(HAL + "cores = 4\n", error) == HAL.count("\n") + 1
    assert hal.read_text() == HAL
