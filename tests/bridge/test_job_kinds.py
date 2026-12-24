"""A machine's job kinds: queues in its own file, granted per unit in config.toml."""

from __future__ import annotations

import tomllib

import pytest
from pydantic import ValidationError

from agent_dashboard.bridge import cluster, queues, slurm
from agent_dashboard.bridge.clients import set_access
from agent_dashboard.bridge.gateway import GatewayError, GatewayFiles, TargetConfig
from agent_dashboard.bridge.host_setup import HostSetup, SetupError
from agent_dashboard.bridge.models import JobKindsUpdate, NodeShape, Partition, Partitions
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.store import new_id

# The tests' fixture replaces it: no test logs in anywhere.
REAL_PATH = cluster.real_path

MACHINE = """[targets.rosi]
ssh_targets = ["rosi"]
client_key = "~/.config/computeMCP-gateway/container_key"

[targets.rosi.bundle]
source = "computemcp-container"
# auto-deploy = true

[targets.rosi.container]
runtime = "apptainer"
storage-root = "/scratch/me/computemcp"
image = "docker://nvidia/cuda:13.0.0-devel-ubuntu24.04"

[targets.rosi.slurm]
resource-pool = "rosi"

[targets.rosi.slurm.sbatch]
# what every job gets
ntasks-per-node = 1

[targets.rosi.slurm.srun]
ntasks-per-node = 1

[targets.rosi.queues.no-kind-yet]
partition = "none"

[targets.rosi.environments.ubuntu]
image = "docker://ubuntu:24.04"
"""
CONFIG = """config-version = 2
include = ["systems/rosi.toml"]

[server]
port = 2222

[clients.admin]
admin = true
access = {}
label = "operator"

[clients."agentdash-a-rosi.ubuntu-0001"]
token_hash = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
label = "a"
access = { rosi = { max-jobs = 1 } }
"""
GPU = {
    "name": "gpu",
    "partition": "gpu-std",
    "account": "proj-42",
    "node_cpus": 48,
    "node_gpus": 4,
    "node_memory_mib": 380000,
    "start_time": "01:00:00",
    "max_cpus": 24,
    "max_gpus": 2,
    "max_memory_mib": 190000,
    "max_time": "08:00:00",
    "units": ["rosi"],
    "default_unit": "rosi",
}
CPU = {
    "name": "cpu",
    "partition": "cpu-long",
    "node_cpus": 4,
    "node_memory_mib": 16000,
    "start_time": "00:20:00",
    "max_cpus": 4,
    "max_memory_mib": 16000,
    "max_time": "04:00:00",
    "units": ["rosi.ubuntu"],
    "default_unit": "rosi.ubuntu",
    "job_limit": 2,
}
BOTH = {"kinds": [GPU, CPU], "default": "gpu", "shared": "cpu"}


@pytest.fixture
def machine(tmp_path):
    files = GatewayFiles(tmp_path / "gw")
    (files.directory / "systems").mkdir(parents=True)
    files.config.write_text(CONFIG)
    path = files.directory / "systems" / "rosi.toml"
    path.write_text(MACHINE)
    return HostSetup(tmp_path / "state"), files, path


def test_kinds_round_trip_and_go_again(machine):
    setup, files, path = machine
    update = JobKindsUpdate.model_validate(BOTH)
    assert setup.set_job_kinds(files, "rosi", update) == MACHINE
    text = path.read_text()
    assert "# what every job gets" in text and "# auto-deploy = true" in text
    parsed = tomllib.loads(text)
    raw = parsed["targets"]["rosi"]
    table = raw["slurm"]
    assert (table["default-queue"], table["shared-queue"]) == ("gpu", "cpu")
    # The first kinds take the place of the queue that ran nothing.
    assert list(raw["queues"]) == ["gpu", "cpu"]
    assert raw["queues"]["gpu"] == {
        "partition": "gpu-std",
        "account": "proj-42",
        "use-site-qos": True,
        "default-time": "01:00:00",
        "default-environment": "default",
        "environments": {"default": {}},
        "limits": {
            "nodes": 1,
            "time": "08:00:00",
            "gpus-per-node": 2,
            "cpus-per-node": 24,
            "mem-per-node": "190000M",
        },
        "node": {"cpus": 48, "gpus": 4, "memory": "380000M"},
        "allocation": {"single-node": "gpu-proportional", "max-nodes": 1},
    }
    cpu = raw["queues"]["cpu"]
    assert cpu["use-site-account"] is True and cpu["environments"] == {"ubuntu": {}}
    assert cpu["allocation"]["single-node"] == "cpu-proportional"
    assert parsed["resource_pools"]["rosi"]["max-total-gpus"] == 8 * 4
    back = queues.read("rosi", raw, {"cpu": 2})
    assert [k.model_dump() for k in back] == [k.model_dump() for k in update.kinds]
    setup.set_job_kinds(files, "rosi", update)
    assert path.read_text() == text

    # A kind goes with everything below it, also what was written by hand; a queue somebody
    # keeps to look at a partition stays.
    path.write_text(
        text + "\n[targets.rosi.queues.cpu.stages.sbatch]\nntasks = 1\n"
        '\n[targets.rosi.queues.look]\npartition = "debug"\n'
    )
    setup.set_job_kinds(
        files, "rosi", JobKindsUpdate.model_validate({**BOTH, "kinds": [GPU], "shared": ""})
    )
    raw = tomllib.loads(path.read_text())["targets"]["rosi"]
    assert set(raw["queues"]) == {"gpu", "look"} and "shared-queue" not in raw["slurm"]
    assert "queues.cpu" not in path.read_text()
    # Without a kind the machine is what it was: nothing can run.
    setup.set_job_kinds(files, "rosi", JobKindsUpdate())
    raw = tomllib.loads(path.read_text())["targets"]["rosi"]
    assert set(raw["queues"]) == {slurm.STUB, "look"} and "default-queue" not in raw["slurm"]


def test_what_a_file_says_about_an_environment_stays(machine):
    setup, files, path = machine
    setup.set_job_kinds(files, "rosi", JobKindsUpdate.model_validate(BOTH))
    pin = "SHA256:" + "A" * 43
    path.write_text(
        path.read_text().replace("environments = { default = {} }\n", "", 1)
        + f'\n[targets.rosi.queues.gpu.environments.default]\nhost_key_sha256 = "{pin}"\n'
    )
    more = {**GPU, "units": ["rosi", "rosi.ubuntu"], "default_unit": "rosi.ubuntu"}
    setup.set_job_kinds(
        files, "rosi", JobKindsUpdate.model_validate({**BOTH, "kinds": [more, CPU]})
    )
    gpu = tomllib.loads(path.read_text())["targets"]["rosi"]["queues"]["gpu"]
    assert gpu["environments"] == {"default": {"host_key_sha256": pin}, "ubuntu": {}}
    assert gpu["default-environment"] == "ubuntu"


def test_what_would_not_load_is_refused(machine):
    setup, files, path = machine
    for bad in (
        {**BOTH, "default": "fast"},
        {**BOTH, "default": ""},
        {**BOTH, "kinds": [GPU, GPU]},
        {**BOTH, "kinds": [{**GPU, "max_gpus": 8}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "max_gpus": 0}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "max_cpus": 8}], "shared": ""},
        {**BOTH, "kinds": [GPU, {**CPU, "max_cpus": 2}]},
        {**BOTH, "kinds": [{**GPU, "start_time": "09:00:00"}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "name": "GPU nodes"}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "units": []}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "default_unit": "rosi.ubuntu"}], "shared": ""},
    ):
        with pytest.raises(ValidationError):
            JobKindsUpdate.model_validate(bad)
    # A machine whose containers run on the login host has no job kinds.
    path.write_text(MACHINE.split("[targets.rosi.slurm]")[0])
    with pytest.raises(SetupError, match="Slurm jobs"):
        setup.set_job_kinds(files, "rosi", JobKindsUpdate.model_validate(BOTH))


def test_access_is_set_for_the_dashboards_clients_only(machine):
    _setup, files, _path = machine
    agent = "agentdash-a-rosi.ubuntu-0001"
    tree = {
        "rosi": {
            "max-jobs": 1,
            "shared-create": True,
            "queues": {"cpu": {"environments": ["ubuntu"], "max-jobs": 2, "shared-use": True}},
        }
    }
    assert set_access(files.config, {agent: tree, "agentdash-gone": tree}) == CONFIG
    clients = tomllib.loads(files.config.read_text())["clients"]
    assert clients[agent]["access"] == tree and "agentdash-gone" not in clients
    assert clients["admin"] == tomllib.loads(CONFIG)["clients"]["admin"]
    assert set_access(files.config, {agent: tree}) is None
    with pytest.raises(ValueError, match="not a dashboard client"):
        set_access(files.config, {"admin": tree})


def test_written_kinds_load_in_computemcp(machine, tmp_path):
    """Run where computeMCP is installed (the gateway's venv); skipped otherwise."""
    cm_config = pytest.importorskip("compute_mcp.config")
    setup, files, path = machine
    key = tmp_path / "container_key"
    key.write_text("unused")
    (tmp_path / "container_key.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI test\n")
    path.write_text(MACHINE.replace("~/.config/computeMCP-gateway/container_key", str(key)))
    files.config.write_text(CONFIG.replace("[clients.admin]", '[clients.admin]\ntoken = "t"'))
    # The budget the settings page writes.
    path.write_text(
        path.read_text()
        + "\n[resource_pools.rosi]\n"
        + "".join(
            f"{k} = {slurm.value_text(v)}\n"
            for k, v in slurm.pool("rosi", {}, {}, {}, 8)[0][1].items()
        )
    )
    assert set(cm_config.load_config(files.config).targets) == {"rosi"}
    more = {**GPU, "units": ["rosi", "rosi.ubuntu"], "default_unit": "rosi.ubuntu"}
    for kinds in ([GPU, CPU], [more, CPU]):
        setup.set_job_kinds(files, "rosi", JobKindsUpdate.model_validate({**BOTH, "kinds": kinds}))
        entry = {"environments": ["ubuntu"], "max-jobs": 2, "shared-use": True}
        tree = {"max-jobs": 1, "shared-create": True, "queues": {"cpu": entry}}
        set_access(files.config, {"agentdash-a-rosi.ubuntu-0001": {"rosi": tree}})
        loaded = cm_config.load_config(files.config)
        assert set(loaded.targets["rosi"].slurm_policy.queues) == {"gpu", "cpu"}


SAID = """banner
m home /home/me
m row gpu-std|up|2-00:00:00|22|mixed|48|380000|gpu:a100:4(S:0-1),tmp:100
m row gpu-std|up|2-00:00:00|1|idle|48|380000|gpu:a100:4(S:0-1),tmp:100
m row gpu-std|up|2-00:00:00|1|down*|48|760000|gpu:a100:8
m row debug|up|30:00|2|idle~|8|16000|(null)
m row long|down|infinite|1|allocated|64|512000|(null)
m rule gpu-std AllowGroups=ALL AllowAccounts=proj,acct-a AllowQos=ALL
m rule debug AllowAccounts=other QoS=N/A
m rule long AllowAccounts=ALL DenyAccounts=casus
m account casus
m account acct-a
m default casus
m row $(reboot)|up|infinite|1|idle|8|8|x
x row evil|up|infinite|1|idle|8|8000|(null)
m done
"""


def test_partitions_count_only_behind_the_mark():
    got = cluster.parse(SAID, "m")
    assert got.home == "/home/me" and [p.name for p in got.partitions] == [
        "debug",
        "gpu-std",
        "long",
    ]
    debug, gpu, long = got.partitions
    assert (debug.time_limit, debug.idle, debug.shapes[0].gpus) == (30, 2, 0)
    assert (gpu.time_limit, gpu.nodes, gpu.idle, gpu.mixed) == (2880, 24, 1, 22)
    assert gpu.shapes == [
        NodeShape(cpus=48, gpus=4, gpu_type="a100", memory_mib=380000, count=23),
        NodeShape(cpus=48, gpus=8, gpu_type="a100", memory_mib=760000, count=1),
    ]
    assert not long.up and long.time_limit is None and long.allocated == 1
    # Which account a job must name: one the partition takes, none, or there is no such account.
    assert [(p.account, p.allowed) for p in (gpu, debug, long)] == [
        ("acct-a", True),
        ("", False),
        ("acct-a", True),
    ]
    assert cluster.parse("banner\n", "m") is None
    failed = cluster.parse("m home /home/me\nm failed\n", "m")
    assert failed.home == "/home/me" and "sinfo" in failed.problem


async def test_the_lookup_script_runs_and_reads_sinfo(tmp_path, monkeypatch):
    """The script as the login host runs it, with a ``sinfo`` of our own on the PATH."""
    tool = tmp_path / "bin" / "sinfo"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\necho '@gpu|up|1:00:00|2|idle|8|64000|gpu:2'\necho noise\n")
    tool.chmod(0o755)
    for name, line in {
        "scontrol": "PartitionName=gpu AllowAccounts=acct-a",
        "sacctmgr": "acct-a",
    }.items():
        other = tool.with_name(name)
        other.write_text(f"#!/bin/sh\necho '{line}'\n")
        other.chmod(0o755)
    (tmp_path / ".bash_profile").write_text(f"export PATH={tool.parent}:$PATH\necho hello\n")

    async def here(argv, stdin, timeout):
        from agent_dashboard.bridge.runtime_search import run

        monkeypatch.setenv("HOME", str(tmp_path))
        return await run(["bash", "-s"], stdin, timeout)

    (tmp_path / "config.toml").write_text("")
    got = await cluster.read(GatewayFiles(tmp_path), TargetConfig("rosi", host="rosi"), here)
    assert got.problem == "" and got.home == str(tmp_path)
    (gpu,) = got.partitions
    assert gpu.allowed and gpu.account == ""  # the default account is let in
    assert (gpu.name, gpu.time_limit, gpu.idle, gpu.shapes[0].gpus) == ("gpu", 60, 2, 2)
    # A login that needs a code is not tried.
    cfg = TargetConfig("rosi", host="rosi", interactive_auth=True)
    assert "one-time code" in (await cluster.read(GatewayFiles(tmp_path), cfg, None)).problem


async def test_folders_are_found_without_links(tmp_path, monkeypatch):
    """computeMCP refuses a storage folder behind a link, as ``/home`` is on some clusters."""
    from agent_dashboard.bridge.runtime_search import run

    (tmp_path / "data" / "me").mkdir(parents=True)
    (tmp_path / "home").symlink_to(tmp_path / "data")
    (tmp_path / "config.toml").write_text("")
    monkeypatch.setenv("HOME", str(tmp_path / "home" / "me"))
    files, cfg = GatewayFiles(tmp_path), TargetConfig("cluster-a", host="cluster-a")

    async def here(argv, stdin, timeout):
        return await run(["bash", "-s"], stdin, timeout)

    assert (await cluster.read(files, cfg, here)).home == str(tmp_path / "data" / "me")
    folder = f"{tmp_path}/home/me/not/yet"
    assert await REAL_PATH(files, cfg, folder, here) == f"{tmp_path}/data/me/not/yet"
    assert await REAL_PATH(files, cfg, "/a/$(id)", here) == ""


async def test_why_a_job_waits_or_never_started(client, tmp_path):
    from tests.bridge.test_environments import make_env

    _services, gateway, bridge = make_env(client, tmp_path)

    async def read(files, cfg):
        return Partitions(partitions=[Partition(name="gpu-std", account="acct-a")], home="/home/me")

    async def real(files, cfg, path):
        return path if path.startswith("/data/") else f"/data{path}"

    bridge.read_cluster = read
    body = {"jobs": True, "storage": "/home/me/c"}
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json=body)
    assert r.json()["settings"]["storage"] == "/home/me/c"
    kinds = {"kinds": [{**GPU, "units": ["hal"], "default_unit": "hal"}], "default": "gpu"}
    assert client.put("/api/bridges/hal/job-kinds", json=kinds).is_success
    bridge.real_path = real
    job = {"job_id": "j", "target": "hal", "environment": "default", "queue": "gpu"}
    gateway.jobs_.append({**job, "state": "pending"})

    def why():
        r = client.get("/api/compute/jobs/j/why")
        assert r.status_code == 200, r.text
        return r.json()

    assert "busy" in why()["text"] and why()["fix"] == ""
    start = "2026-12-25T04:27:15Z"
    gateway.diagnosis = {"reason": "PartitionConfig", "estimated_start": start}
    got = why()
    assert got["reason"] == "PartitionConfig" and got["estimated_start"] == start
    assert "set the account acct-a in the job kind gpu" in got["fix"]
    gateway.diagnosis = {"unavailable": True}
    assert "while the login is open" in why()["text"]
    # Preparing it on the login host failed: the storage folder is behind a link.
    gateway.jobs_[0] |= {
        "state": "terminal",
        "terminal_reason": "scheduler_rejected: prepare_failed",
    }
    assert "/data/home/me/c" in why()["fix"]
    # Saved again, the folder is written as it really is.
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json=body)
    assert r.json()["settings"]["storage"] == "/data/home/me/c"
    assert "writable" in why()["fix"]
    assert client.get("/api/compute/jobs/gone/why").status_code == 404


async def test_an_environment_of_a_slurm_machine_can_be_changed(client, tmp_path):
    """The panel sends an idle stop with every change; computeMCP refuses the key there."""
    from tests.bridge.test_environments import make_env

    _services, gateway, bridge = make_env(client, tmp_path)

    async def read(files, cfg):
        return Partitions(home="/home/me")

    bridge.read_cluster = read
    new = {"name": "cpu", "image": "ubuntu:24.04"}
    assert client.post("/api/bridges/hal/environments", json=new).status_code == 201
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json={"jobs": True})
    assert r.status_code == 200, r.text
    body = {"image": None, "gpus": ["nvidia"], "idle_stop": 0}
    r = client.patch("/api/bridges/hal.cpu/environment", json=body)
    assert r.status_code == 200, r.text
    raw = tomllib.loads((gateway.files.directory / "systems" / "hal.toml").read_text())
    env = raw["targets"]["hal"]["environments"]["cpu"]
    assert env["gpus"] == ["nvidia"] and "idle_stop" not in env


def test_job_kinds_through_the_api(client, tmp_path):
    from tests.bridge.test_environments import make_env

    services, gateway, bridge = make_env(client, tmp_path)
    files = gateway.files
    path = files.directory / "systems" / "hal.toml"

    async def read(files, cfg):
        shape = NodeShape(cpus=48, gpus=4, memory_mib=380000, count=22)
        return Partitions(partitions=[Partition(name="gpu-std", shapes=[shape])], home="/home/me")

    bridge.read_cluster = read
    r = client.post("/api/bridges/hal/environments", json={"name": "cpu", "image": "ubuntu:24.04"})
    assert r.status_code == 201, r.text
    assert client.get("/api/bridges/hal/job-kinds").json()["editable"] is False
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json={"jobs": True})
    assert r.status_code == 200, r.text
    got = client.get("/api/bridges/hal/job-kinds").json()
    assert got["editable"] and got["kinds"] == [] and got["units"] == ["hal", "hal.cpu"]
    assert client.get("/api/bridges/hal/partitions").json()["partitions"][0]["kinds"] == []

    agents = [AgentNode(id=new_id(), name=n, runtime="terok") for n in ("bench", "late")]
    for node in agents:
        services.graph.mutate(lambda s, node=node: s.add_node(node))
    offers = bridge.offers()
    offers.set("hal.cpu", "dashboard", True)
    bridge.registry.save(offers)
    assert client.post(f"/api/agents/{agents[0].id}/bridge/hal.cpu/open").status_code == 200
    (cid,) = gateway.enrolled()

    def access(name):
        return tomllib.loads(files.config.read_text())["clients"][name]["access"]

    assert access(cid) == {"hal": {"max-jobs": 1}}
    # Opening logs in and starts no job.
    assert not any(c[0] == "shared" for c in gateway.calls)

    kinds = [
        {**GPU, "units": ["hal"], "default_unit": "hal"},
        {**CPU, "units": ["hal.cpu"], "default_unit": ""},
    ]
    body = {**BOTH, "kinds": kinds}
    stray = {**kinds[0], "units": ["x"], "default_unit": ""}
    r = client.put("/api/bridges/hal/job-kinds", json={**body, "kinds": [stray], "shared": ""})
    assert r.status_code == 409 and "not an environment" in r.text
    r = client.put("/api/bridges/hal/job-kinds", json=body)
    assert r.status_code == 200, r.text
    got = r.json()
    assert [(k["name"], k["units"], k["job_limit"]) for k in got["kinds"]] == [
        ("gpu", ["hal"], None),
        ("cpu", ["hal.cpu"], 2),
    ]
    assert (got["default"], got["shared"]) == ("gpu", "cpu")
    # The task's client gets the kinds of its one unit.
    entry = {"environments": ["cpu"], "max-jobs": 2, "shared-use": True}
    assert access(cid) == {"hal": {"max-jobs": 1, "shared-create": True, "queues": {"cpu": entry}}}
    assert client.get("/api/bridges/hal/partitions").json()["partitions"][0]["kinds"] == ["gpu"]

    # A kind renders only where it is placed.
    r = client.post("/api/bridges/hal.cpu/preview", json={"job_kind": "cpu"})
    assert r.status_code == 200 and "--partition=cpu-long" in r.json()["sbatch"]
    assert client.post("/api/bridges/hal.cpu/preview", json={"job_kind": "gpu"}).status_code == 409
    r = client.post("/api/bridges/hal/preview", json={"gpus_per_node": 3})
    assert r.status_code == 409 and r.json()["detail"]["field"] == "gpus_per_node"

    # The shared job runs in one environment, over a login that is opened first.
    r = client.post("/api/bridges/hal.cpu/stop", json={"confirm": True})
    assert r.status_code == 200, r.text
    bridge._routes_at = 0.0
    units = client.get("/api/compute/topology").json()["units"]
    assert {u["route"] for u in units if u["id"] != "rosi"} == {"disconnected"}
    r = client.post("/api/bridges/hal.cpu/shared", json={})
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    assert (job["unit"], job["kind"], job["job_kind"]) == ("hal.cpu", "shared", "cpu")
    r = client.post("/api/bridges/hal/shared", json={})
    assert r.status_code == 409 and "does not run in" in r.text
    gateway.jobs_.append(
        {
            "job_id": "job-own",
            "target": "hal",
            "environment": "cpu",
            "queue": "cpu",
            "kind": "own",
            "state": "submission_unknown",
            "owner": cid,
            "created_at": 1767261600.0,
        }
    )
    jobs = client.get("/api/compute/topology").json()["jobs"]
    assert [(j["unit"], j["kind"], j["task_name"]) for j in jobs] == [
        ("hal.cpu", "shared", ""),
        ("hal.cpu", "private", "bench"),
    ]
    r = client.post("/api/compute/jobs/job-own/cancel")
    assert r.status_code == 409 and "cannot be cancelled" in r.text
    assert client.post(f"/api/compute/jobs/{job['id']}/cancel").status_code == 204
    gateway.jobs_.clear()

    # A client made afterwards gets the same.
    assert client.post(f"/api/agents/{agents[1].id}/bridge/hal.cpu/open").status_code == 200
    late = next(c for c in gateway.enrolled() if c != cid)
    assert access(late) == access(cid)

    # The gateway refuses: both files are put back, and the limits per kind.
    before = path.read_text(), files.config.read_text()
    real = gateway.reload

    async def refuse():
        raise GatewayError(400, "no")

    gateway.reload = refuse
    r = client.put("/api/bridges/hal/job-kinds", json={**body, "kinds": [kinds[0]], "shared": ""})
    assert r.status_code == 409 and "nothing was changed" in r.text
    assert (path.read_text(), files.config.read_text()) == before
    assert bridge.registry.kind_limits()["hal"] == {"cpu": 2}
    gateway.reload = real

    # An environment goes with the kinds only it runs; the login of the others stays open.
    gateway.jobs_.append(
        {"job_id": "j-late", "target": "hal", "environment": "cpu", "owner": late, "state": "ready"}
    )
    calls = len(gateway.calls)
    assert client.delete("/api/bridges/hal.cpu").status_code == 200
    raw = tomllib.loads(path.read_text())["targets"]["hal"]
    assert list(raw["queues"]) == ["gpu"] and "environments" not in raw
    assert gateway.jobs_[0]["state"] == "stopping"
    assert not gateway.enrolled() and not any(c[0] == "stop" for c in gateway.calls[calls:])


async def test_agents_are_told_what_to_name_in_a_job(client, tmp_path):
    from tests.bridge.test_environments import make_env

    services, _gateway, bridge = make_env(client, tmp_path)

    async def read(files, cfg):
        return Partitions(home="/home/me")

    bridge.read_cluster = read
    node = AgentNode(id=new_id(), name="bench", runtime="terok")
    services.graph.mutate(lambda s: s.add_node(node))
    offers = bridge.offers()
    offers.set("hal", "dashboard", True)
    bridge.registry.save(offers)
    assert client.put(
        "/api/bridges/hal/slurm", params={"confirm": True}, json={"jobs": True}
    ).is_success
    assert "no queue yet" in await bridge.instructions(node)
    kinds = [{**GPU, "units": ["hal"], "default_unit": "hal"}]
    body = {"kinds": kinds, "default": "gpu", "shared": "gpu"}
    assert client.put("/api/bridges/hal/job-kinds", json=body).is_success
    text = await bridge.instructions(node)
    assert "target `hal`, environment `default`, queue `gpu` (up to 2 GPUs, 24 CPUs" in text
    assert "computeMCP_job_start" in text
