"""Job profiles of Slurm units and the job preset library."""

from __future__ import annotations

import tomllib

import pytest
from tests.bridge.test_slurm import MACHINE, machine  # noqa: F401  (fixture)

from agent_dashboard.bridge.host_setup import SetupError

SLURM = """
[targets.rosi.slurm.sbatch]
time = "01:00:00"
"""


def load(path):
    return tomllib.loads(path.read_text())["targets"]["rosi"]


def test_profiles_of_the_machine_and_an_environment(machine):  # noqa: F811
    setup, files, path = machine
    path.write_text(MACHINE + SLURM)
    setup.set_job_profile(
        files, "rosi", None, "a100", {"partition": "gpu-a100", "time": "04:00:00"}
    )
    setup.set_job_profile(files, "rosi", "cuda", "short", {"time": "00:15:00"})
    setup.set_job_profile(files, "rosi", "cuda", "low", {"constraint": ["v100", "ib"]})
    target = load(path)
    assert target["job-profiles"] == {"a100": {"partition": "gpu-a100", "time": "04:00:00"}}
    assert target["environments"]["cuda"]["job-profiles"] == {
        "short": {"time": "00:15:00"},
        "low": {"constraint": ["v100", "ib"]},
    }
    text = path.read_text()
    # The machine's profile stands before its environments, an environment's after its block.
    assert text.index("[targets.rosi.job-profiles.a100]") < text.index(
        "[targets.rosi.environments.cuda]"
    )
    assert text.index("[targets.rosi.environments.cuda]") < text.index(
        "[targets.rosi.environments.cuda.job-profiles.short]"
    )

    # Saving again replaces the options; an environment setting lands in its own block.
    setup.set_job_profile(files, "rosi", "cuda", "short", {"time": "00:30:00", "qos": "short"})
    setup.update_environment(files, "rosi", "cuda", {"idle_stop": 60})
    cuda = load(path)["environments"]["cuda"]
    assert cuda["job-profiles"]["short"] == {"time": "00:30:00", "qos": "short"}
    assert cuda["idle_stop"] == 60

    setup.set_job_profile(files, "rosi", "cuda", "short", None)
    setup.set_job_profile(files, "rosi", "cuda", "low", None)
    assert "job-profiles" not in load(path)["environments"]["cuda"]
    with pytest.raises(SetupError, match="no job profile 'low'"):
        setup.set_job_profile(files, "rosi", "cuda", "low", None)


def test_removing_an_environment_takes_its_profiles(machine):  # noqa: F811
    setup, files, path = machine
    path.write_text(MACHINE + SLURM)
    setup.set_job_profile(files, "rosi", "cuda", "short", {"time": "00:15:00"})
    setup.set_job_profile(files, "rosi", None, "a100", {"partition": "gpu-a100"})
    setup.remove_environment(files, "rosi", "cuda")
    target = load(path)
    assert "environments" not in target and target["job-profiles"] == {
        "a100": {"partition": "gpu-a100"}
    }


def test_profiles_through_the_api(client, tmp_path):
    from tests.bridge.test_environments import make_env

    services, gateway, bridge = make_env(client, tmp_path)
    bridge.host.own_gateway = lambda: False  # type: ignore[method-assign]
    path = gateway.files.directory / "systems" / "hal.toml"
    path.write_text(path.read_text() + '\n[targets.hal.slurm.sbatch]\ntime = "01:00:00"\n')
    client.post("/api/bridges/hal/environments", json={"name": "cpu", "image": "ubuntu:24.04"})

    body = {
        "options": [{"key": "partition", "value": "gpu-a100"}, {"key": "time", "value": "04:00:00"}]
    }
    r = client.put("/api/bridges/hal/job-profiles/a100", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["job_profiles"] == [
        {
            "name": "a100",
            "options": [
                {"key": "partition", "value": "gpu-a100"},
                {"key": "time", "value": "04:00:00"},
            ],
        }
    ]
    r = client.put(
        "/api/bridges/hal.cpu/job-profiles/short",
        json={"options": [{"key": "time", "value": "00:15:00"}]},
    )
    assert r.status_code == 200, r.text
    units = {u["id"]: u for u in client.get("/api/bridges").json()}
    # Each unit has its own: the environment does not inherit the machine's.
    assert [p["name"] for p in units["hal.cpu"]["job_profiles"]] == ["short"]

    r = client.post("/api/bridges/hal/preview", json={"profile": "a100"})
    assert r.status_code == 200, r.text
    assert "--partition=gpu-a100" in r.json()["sbatch"] and "--time=04:00:00" in r.json()["sbatch"]
    r = client.post("/api/bridges/hal/shared", json={"request": {"profile": "a100"}})
    assert r.status_code == 200, r.text
    assert r.json()["job"]["profile"] == "a100"
    assert ("shared", "hal", {}, "a100") in gateway.calls

    for bad in ({"options": []}, {"options": [{"key": "wrap", "value": "x"}]}):
        assert client.put("/api/bridges/hal/job-profiles/x", json=bad).status_code == 422
    assert client.put("/api/bridges/hal/job-profiles/-x", json=body).status_code == 422
    r = client.delete("/api/bridges/hal/job-profiles/a100")
    assert r.status_code == 200 and r.json()["job_profiles"] == []


def test_profiles_need_slurm_and_a_gateway_that_knows_them(client, tmp_path):
    from tests.bridge.test_environments import make_env

    services, gateway, bridge = make_env(client, tmp_path)
    body = {"options": [{"key": "time", "value": "00:15:00"}]}
    r = client.put("/api/bridges/hal/job-profiles/short", json=body)
    assert r.status_code == 409 and "not in Slurm jobs" in r.text
    path = gateway.files.directory / "systems" / "hal.toml"
    path.write_text(path.read_text() + '\n[targets.hal.slurm.sbatch]\ntime = "01:00:00"\n')
    gateway.job_profiles = False
    gateway._sync_routes()
    bridge._info = None
    r = client.put("/api/bridges/hal/job-profiles/short", json=body)
    assert r.status_code == 409 and r.json()["detail"]["needs_update"]


def test_the_preset_library(client):
    presets = client.get("/api/compute/job-presets").json()
    assert [p["id"] for p in presets] == [
        "builtin:short",
        "builtin:long",
        "builtin:partition",
        "builtin:cpu-only",
        "builtin:whole-node",
    ]
    assert all(p["builtin"] for p in presets)
    mine = {
        "name": "A100",
        "profile": "a100",
        "description": "",
        "options": [{"key": "partition", "value": "gpu-a100"}],
    }
    made = client.post("/api/compute/job-presets", json=mine).json()
    assert made["builtin"] is False
    r = client.put(f"/api/compute/job-presets/{made['id']}", json={**mine, "name": "A100 GPUs"})
    assert r.status_code == 200 and r.json()["name"] == "A100 GPUs"
    assert client.put("/api/compute/job-presets/builtin:short", json=mine).status_code == 409
    assert client.delete("/api/compute/job-presets/builtin:short").status_code == 409
    assert client.delete(f"/api/compute/job-presets/{made['id']}").status_code == 204
    assert len(client.get("/api/compute/job-presets").json()) == 5
