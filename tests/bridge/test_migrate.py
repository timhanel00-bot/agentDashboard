"""An old gateway configuration in the format of ``config-version = 2``."""

from __future__ import annotations

import hashlib
import tomllib

import pytest

from agent_dashboard.bridge import migrate, slurm
from agent_dashboard.bridge.gateway import GatewayFiles

HASH = "sha256:" + "1" * 64
ENTRY = """# mine
include = ["systems/hal.toml", "systems/rosi.toml"]

[server]
port = 2222

[clients.admin]
targets = ["*"]
token_hash = "{admin}"

[clients.laptop]
token_hash = "{other}"
targets = ["hal", "gone"]

[clients.laptop.job_limits]
hal = 2

[clients."agentdash-a-hal.cuda-01"]
token_hash = "{hash}"
label = "agentDashboard: a (hal.cuda)"
targets = ["hal.cuda"]
"""
HAL = """[targets.hal]
connect_backoff_initial = 31536000
ssh_targets = ["hal"]
client_key = "{key}"

[targets.hal.bundle]
source = "computemcp-container"

[targets.hal.container]
runtime = "docker"
storage-root = "$HOME/computemcp"
image = "ubuntu:24.04"

[targets.hal.environments.cuda]
image = "nvidia/cuda:13"
idle_stop = 60  # keep
docker-args = ["--ipc=host"]
"""
ROSI = """[targets.rosi]
ssh_targets = ["rosi"]
client_key = "{key}"

[targets.rosi.bundle]
source = "computemcp-container"
provision-env = ["module load apptainer >&2"]

[targets.rosi.container]
runtime = "apptainer"
storage-root = "$HOME/computemcp"
image = "docker://ubuntu:24.04"

[targets.rosi.node]
gpus = 1

[targets.rosi.allocation]
single-node = "gpu-proportional"

[targets.rosi.slurm.sbatch]
time = "01:00:00"
ntasks-per-node = 1

[targets.rosi.environments.ubuntu]
image = "docker://ubuntu:22.04"
"""


@pytest.fixture
def old(tmp_path):
    key = tmp_path / "container_key"
    key.write_text("unused")
    (tmp_path / "container_key.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI test\n")
    files = GatewayFiles(tmp_path / "gw")
    (files.directory / "systems").mkdir(parents=True)
    files.operator_token.write_text("admin-token\n")
    admin = "sha256:" + hashlib.sha256(b"admin-token").hexdigest()
    files.config.write_text(ENTRY.format(admin=admin, other="sha256:" + "2" * 64, hash=HASH))
    (files.directory / "systems/hal.toml").write_text(HAL.format(key=key))
    (files.directory / "systems/rosi.toml").write_text(ROSI.format(key=key))
    return files


def test_an_old_configuration_becomes_the_new_format(old):
    assert migrate.without_path(old) == ["rosi"]
    # Only the machine knows its home directory; without it nothing is written.
    with pytest.raises(ValueError, match="rosi runs Slurm jobs"):
        migrate.convert(old, {})
    texts = {p: p.read_text() for p in (old.config, *old.directory.glob("systems/*"))}
    changed = migrate.convert(old, {"rosi": "/home/me"})
    assert {p: p.read_text() for p in texts} == texts and set(changed) == set(texts)
    migrate.save(old, changed)
    assert migrate.convert(old, {}) == {} and migrate.without_path(old) == []
    for path, text in texts.items():
        assert path.with_name(path.name + migrate.BACKUP).read_text() == text

    entry = tomllib.loads(old.config.read_text())
    assert entry["config-version"] == 2 and "# mine" in old.config.read_text()
    clients = entry["clients"]
    assert (clients["admin"]["admin"], clients["admin"]["access"]) == (True, {})
    assert clients["laptop"]["access"] == {"hal": {"max-jobs": 2}}
    assert "admin" not in clients["laptop"]
    assert clients["agentdash-a-hal.cuda-01"] == {
        "token_hash": HASH,
        "label": "agentDashboard: a (hal.cuda)",
        "access": {"hal.cuda": {}},
    }
    text = (old.directory / "systems/hal.toml").read_text()
    hal = tomllib.loads(text)["targets"]["hal"]
    assert hal["connect_backoff_max"] == 31536000 and "idle_stop = 60  # keep" in text
    assert hal["environments"]["cuda"] == {"image": "nvidia/cuda:13", "idle_stop": 60}
    # The cluster keeps to Slurm jobs, and nothing runs before the user picks a job kind.
    rosi = tomllib.loads((old.directory / "systems/rosi.toml").read_text())["targets"]["rosi"]
    assert rosi["queues"] == {slurm.STUB: {"partition": "none"}}
    assert rosi["container"]["storage-root"] == "/home/me/computemcp"
    assert rosi["slurm"]["sbatch"] == {"ntasks-per-node": 1}
    assert not {"node", "allocation"} & set(rosi)


def test_the_converted_configuration_loads_in_computemcp(old):
    """Run where computeMCP is installed (the gateway's venv); skipped otherwise."""
    cm_config = pytest.importorskip("compute_mcp.config")
    with pytest.raises(cm_config.ConfigError):
        cm_config.load_config(old.config)
    migrate.save(old, migrate.convert(old, {"rosi": "/home/me"}))
    loaded = cm_config.load_config(old.config)
    assert set(loaded.targets) == {"hal", "hal.cuda", "rosi"} and len(loaded.clients) == 3


def test_nothing_new_is_written_before_the_update(client, tmp_path):
    from tests.bridge.test_environments import make_env

    from agent_dashboard.domain.graph import AgentNode
    from agent_dashboard.store import new_id

    services, gateway, bridge = make_env(client, tmp_path)
    agents = [AgentNode(id=new_id(), name=n, runtime="terok") for n in ("early", "late")]
    for node in agents:
        services.graph.mutate(lambda s, node=node: s.add_node(node))
    offers = bridge.offers()
    offers.set("hal", "dashboard", True)
    bridge.registry.save(offers)
    assert client.post(f"/api/agents/{agents[0].id}/bridge/hal/open").status_code == 200
    (early,) = gateway.enrolled()

    config = gateway.files.config
    config.write_text(config.read_text().replace("config-version = 2\n", ""))
    machine = gateway.files.directory / "systems" / "hal.toml"
    before = config.read_text(), machine.read_text()
    calls = len(gateway.calls)
    r = client.post(f"/api/agents/{agents[1].id}/bridge/hal/open")
    assert r.status_code == 409 and "Update computeMCP" in r.text
    assert client.post(f"/api/agents/{agents[0].id}/bridge/hal/open").status_code == 200
    body = {"jobs": True, "storage": "/scratch/me/computemcp"}
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json=body)
    assert r.status_code == 409 and "Update computeMCP" in r.text
    client.portal.call(bridge.refresh_access, "hal")
    assert (config.read_text(), machine.read_text()) == before
    assert list(gateway.enrolled()) == [early]
    assert ("reload",) not in gateway.calls[calls:]
