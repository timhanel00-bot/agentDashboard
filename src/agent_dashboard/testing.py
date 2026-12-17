"""Helpers for tests of every package (fixtures live in ``tests/conftest.py``)."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable
from typing import Any

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.services import Services
from agent_dashboard.store import new_id


def wait_until(predicate: Callable[[], Any], timeout: float = 5.0, interval: float = 0.02) -> Any:
    """Poll a sync predicate (for TestClient tests); return its first truthy value."""
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError("condition not met within timeout")
        time.sleep(interval)


async def await_until(predicate: Callable[[], Any], timeout: float = 5.0) -> Any:
    """Async variant of ``wait_until`` for tests that drive services directly."""
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError("condition not met within timeout")
        await asyncio.sleep(0.01)


def add_agent(
    services: Services, name: str = "agent", parent: str | None = None, **fields: Any
) -> AgentNode:
    """Create an agent node on the fake runtime directly through the graph service."""
    fields.setdefault("runtime", "fake")
    agent = AgentNode(id=new_id(), name=name, parent=parent, **fields)
    return services.graph.mutate(lambda s: s.add_node(agent))


def create_agent(client: Any, name: str = "agent", **fields: Any) -> dict:
    """Create an agent on the fake runtime through the REST API; returns the node JSON."""
    body = {"kind": "agent", "name": name, "runtime": "fake", **fields}
    response = client.post("/api/nodes", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def run_turn(client: Any, agent_id: str, text: str, timeout: float = 5.0) -> list[dict]:
    """Prompt a started agent and wait for the turn to end; returns that turn's transcript."""
    before = client.get(f"/api/agents/{agent_id}/transcript").json()
    after = before[-1]["seq"] if before else 0
    entry = client.post(f"/api/agents/{agent_id}/prompt", json={"text": text}).json()

    def done() -> list[dict] | None:
        rows = client.get(f"/api/agents/{agent_id}/transcript", params={"after": after}).json()
        started = [
            r for r in rows if r["kind"] == "user_message" and r["data"]["entry"] == entry["id"]
        ]
        if not started:
            return None
        rows = [r for r in rows if r["seq"] >= started[0]["seq"]]
        ends = [i for i, r in enumerate(rows) if r["kind"] == "turn_end"]
        return rows[: ends[0] + 1] if ends else None

    return wait_until(done, timeout)


def agent_text(rows: list[dict]) -> str:
    return "".join(r["data"]["text"] for r in rows if r["kind"] == "agent_text")


def shared_root(services: Services, project: str | None = None):
    """Host path of a project's shared folder (default: the first project), PLAN.md 11.3."""
    return services.get("shared").for_project(services.projects.resolve(project)).root


class FakeComputeGateway:
    """Stands in for the computeMCP gateway's HTTP API (``bridge.gateway.GatewayClient``).

    Its configuration files are real (``directory``), so revocation is tested against the
    gateway's own file format; routes, clients and jobs live in memory. Every
    call is recorded in ``calls``.

    ``own_files``: each target gets a file of its own under ``systems/`` (as the dashboard adds
    them), with ``[container]`` and ``[bundle]``, so it can have environments. ``environments``
    false acts as a gateway without them (0.2.0): no ``environment_of`` in the routes, and a
    reload refuses a configuration that has any. ``limits`` false: the same for ``cpus`` and
    ``memory`` of a container (no ``container_limits`` in the routes). ``docker_args`` false:
    the same for further docker flags (no ``docker_args`` in ``container_limits``); a reload
    refuses ``--privileged`` with its reason, as computeMCP does. ``job_profiles`` false: the
    same for job profiles (no ``job_profiles`` in the routes of Slurm units).
    """

    def __init__(
        self,
        directory: Any,
        targets: dict[str, dict] | None = None,
        *,
        own_files: bool = False,
        environments: bool = True,
        limits: bool = True,
        docker_args: bool = True,
        job_profiles: bool = True,
    ) -> None:
        from pathlib import Path

        from agent_dashboard.bridge.gateway import GatewayFiles

        self.job_profiles = job_profiles
        self.limits = limits
        self.docker_args = docker_args
        self.files = GatewayFiles(Path(directory))
        self.url = "http://127.0.0.1:2222"
        self.environments = environments
        self.files.directory.mkdir(parents=True, exist_ok=True)
        self.files.operator_token.write_text("admin-token\n")
        targets = {"hal": {}, "rosi": {}} if targets is None else targets
        lines = ["[server]", "port = 2222", ""]
        if own_files:
            lines[:0] = [f"include = [{', '.join(f'"systems/{n}.toml"' for n in targets)}]", ""]
            (self.files.directory / "systems").mkdir(exist_ok=True)
        for name, extra in targets.items():
            block = [f"[targets.{name}]", f'ssh_targets = ["{name}"]']
            for key, value in extra.items():
                block.append(f"{key} = {'true' if value is True else repr(value)}")
            if own_files:
                block += [
                    "",
                    f"[targets.{name}.bundle]",
                    'source = "computemcp-container"',
                    "",
                    f"[targets.{name}.container]",
                    'runtime = "docker"',
                    'storage-root = "$HOME/computemcp"',
                    'image = "ubuntu:24.04"',
                ]
                path = self.files.directory / "systems" / f"{name}.toml"
                path.write_text("\n".join(block) + "\n")
            else:
                lines += [*block, ""]
        self.files.config.write_text("\n".join(lines))
        self.files.tokens.write_text("[tokens]\n")
        self.routes: dict[str, dict] = {}
        self._sync_routes()
        self.clients_: dict[str, dict] = {}
        self.jobs_: list[dict] = []
        self.calls: list[tuple] = []
        self.up = True
        self.connect_error: str | None = None
        self.factor_ok = "123456"

    def _units(self) -> dict:
        return self.files.targets()

    def _sync_routes(self) -> None:
        """A route for every target and environment of the configuration, as a reload does."""
        units = self._units()
        for name in list(self.routes):
            if name not in units:
                del self.routes[name]
        for name, cfg in units.items():
            route = self.routes.setdefault(
                name, {"name": name, "state": "disconnected", "last_error": None}
            )
            if self.environments:
                route["environment_of"] = cfg.environment_of
            else:
                route.pop("environment_of", None)
            if self.limits:
                route["container_limits"] = {"cpus": cfg.cpus, "memory": cfg.memory}
                if self.docker_args:
                    route["container_limits"]["docker_args"] = list(cfg.docker_args or ())
            if self.job_profiles and cfg.multijob:
                route["job_profiles"] = dict(cfg.job_profiles)
            else:
                route.pop("job_profiles", None)

    def _check(self) -> None:
        from agent_dashboard.bridge.gateway import GatewayError

        if not self.up:
            raise GatewayError(0, "the computeMCP gateway is not reachable: refused")

    async def health(self) -> dict:
        self._check()
        return {"status": "ok", "version": "0.2.0"}

    async def targets(self) -> dict[str, dict]:
        self._check()
        return {k: dict(v) for k, v in self.routes.items()}

    async def clients(self) -> dict[str, dict]:
        self._check()
        return {k: dict(v) for k, v in self.clients_.items()}

    async def jobs(self, target: str) -> list[dict]:
        self._check()
        return [dict(j) for j in self.jobs_ if j["target"] == target]

    async def connect(self, target: str, factor: str | None = None) -> dict:
        """One login per machine: an environment joins a connected sibling without a factor."""
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        self.calls.append(("connect", target, factor))
        units = self._units()
        cfg = units[target]
        machine = cfg.environment_of or target
        joined = any(
            (c.environment_of or n) == machine and self.routes[n]["state"] == "connected"
            for n, c in units.items()
        )
        if cfg.interactive_auth and not joined and factor != self.factor_ok:
            raise GatewayError(503, f"{target} requires a second factor")
        if self.connect_error:
            self.routes[target].update(state="failed", last_error=self.connect_error)
            raise GatewayError(502, self.connect_error)
        self.routes[target].update(
            state="connected", last_error=None, connected_since="2026-01-01T10:00:00+00:00"
        )
        return dict(self.routes[target])

    async def stop(self, target: str) -> dict:
        self._check()
        self.calls.append(("stop", target))
        self.routes[target].update(state="disconnected", connected_since=None)
        return dict(self.routes[target])

    async def close_sessions(self, client_id: str) -> None:
        self._check()
        self.calls.append(("close_sessions", client_id))

    async def cancel_job(self, job_id: str) -> None:
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        self.calls.append(("cancel_job", job_id))
        for job in self.jobs_:
            if job.get("job_id") == job_id:
                if job["state"] in ("submitting", "submission_unknown"):
                    raise GatewayError(
                        409, f"illegal job transition '{job['state']}' -> 'stopping'"
                    )
                if job["state"] != "terminal":
                    job.update(state="stopping", scheduler_state="CANCELLING")

    def _slurm(self, target: str) -> dict:
        """The raw target table of ``target`` (an environment: its machine's)."""
        from agent_dashboard.bridge.gateway import _load_merged

        cfg = self._units()[target]
        return _load_merged(self.files.config)["targets"][cfg.environment_of or target]

    async def open(self, target: str, factor: str | None = None) -> dict:
        self._check()
        self.calls.append(("open", target, factor))
        return await self.connect(target, factor)

    async def preview(self, target: str, overrides: dict, profile: str | None = None) -> dict:
        """A small stand-in for computeMCP's renderer: manual options (with the profile's over
        them), then the request."""
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        self.calls.append(("preview", target, dict(overrides), profile))
        raw = self._slurm(target)
        sbatch = dict((raw.get("slurm") or {}).get("sbatch") or {})
        if profile is not None:
            profiles = self._units()[target].job_profiles
            if profile not in profiles:
                raise GatewayError(
                    400,
                    f"target '{target}' has no job profile '{profile}' (job profiles: "
                    f"{', '.join(sorted(profiles)) or 'none'})",
                )
            sbatch.update(profiles[profile])
        node, alloc = raw.get("node") or {}, raw.get("allocation") or {}
        nodes = int(overrides.get("nodes", 1))
        if nodes > int(alloc.get("max-nodes", 1 << 30)):
            raise GatewayError(
                400,
                f"target '{target}': requested {nodes} nodes exceed max-nodes = "
                f"{alloc['max-nodes']}",
            )
        gpus = int(overrides.get("gpus-per-node", 1 if node.get("gpus") else 0))
        if node.get("gpus") and gpus > node["gpus"]:
            raise GatewayError(
                400,
                f"target '{target}': requested {gpus} GPUs per node exceed the node "
                f"capacity of {node['gpus']}",
            )
        args = [f"--account={sbatch['account']}"] if sbatch.get("account") else []
        args += [f"--{k}={v}" for k, v in sbatch.items() if k not in ("account", "mapping")]
        args += [f"--nodes={nodes}"] + ([f"--gpus-per-node={gpus}"] if gpus else [])
        shared = next(
            (
                j["job_id"]
                for j in self.jobs_
                if j["target"] == target and j["kind"] == "shared" and j["state"] != "terminal"
            ),
            False,
        )
        plan = {
            "nodes": nodes,
            "gpus_per_node": gpus or None,
            "cpus_per_node": None,
            "memory_per_node_mib": None,
            "exclusive": False,
            "mode": "gpu-proportional",
        }
        return {
            "target": target,
            "connected": self.routes[target]["state"] == "connected",
            "planned": {"plan": plan},
            "sbatch_args": args,
            "srun_args": [],
            "shared_reuse": shared,
            "settings_conflict": False,
            "quota_available": True,
        }

    async def shared(
        self, target: str, overrides: dict, factor: str | None = None, profile: str | None = None
    ) -> dict:
        self._check()
        self.calls.append(("shared", target, dict(overrides), profile))
        route = await self.connect(target, factor)
        job = next(
            (
                j
                for j in self.jobs_
                if j["target"] == target and j["kind"] == "shared" and j["state"] != "terminal"
            ),
            None,
        )
        if job is None:
            job = {
                "job_id": f"job-{len(self.jobs_) + 1:032x}",
                "target": target,
                "kind": "shared",
                "state": "pending",
                "scheduler_state": "PENDING",
                "slurm_job_id": str(4711 + len(self.jobs_)),
                "parameters": {
                    **({"set": dict(overrides)} if overrides else {}),
                    **({"profile": profile} if profile else {}),
                },
                "created_at": 1767261600.0,
            }
            self.jobs_.append(job)
        return {**route, "job": dict(job), "job_id": job["job_id"]}

    async def reload(self) -> None:
        """Takes over the targets and clients of the configuration (with its includes);
        refuses one the gateway would."""
        from agent_dashboard.bridge.gateway import GatewayError, _load_merged

        self._check()
        self.calls.append(("reload",))
        config = _load_merged(self.files.config)
        units = self._units()
        if not self.environments and any(c.environment_of for c in units.values()):
            raise GatewayError(400, "unknown key 'environments'")
        if not self.limits and any(c.cpus is not None or c.memory for c in units.values()):
            raise GatewayError(400, "[targets.hal.container] has unknown key(s): cpus, memory")
        flags = {a for c in units.values() for a in c.docker_args or ()}
        if flags and not self.docker_args:
            raise GatewayError(400, "[targets.hal.container] has unknown key(s): docker-args")
        if not self.job_profiles and any(c.job_profiles for c in units.values()):
            raise GatewayError(400, "environment 'hal.a' has unknown key(s): job-profiles")
        if "--privileged" in flags:
            raise GatewayError(
                400,
                "[targets.hal.container] docker-args refused:\n  '--privileged': --privileged "
                "is not allowed: it gives the container access to the host (all devices and "
                "capabilities)",
            )
        for name, client in config.get("clients", {}).items():
            if unknown := set(client["targets"]) - {*units, "*"}:
                raise GatewayError(400, f"[clients.{name}] references unknown target {unknown}")
        self.clients_ = config.get("clients", {})
        self._sync_routes()

    def enrolled(self) -> list[str]:
        """The dashboard's clients the running gateway accepts."""
        return [c for c in self.clients_ if c.startswith("agentdash-")]

    def accepts(self, token: str) -> list[str]:
        """The targets a bearer token is good for, as the gateway would check it."""
        digest = "sha256:" + hashlib.sha256(token.encode()).hexdigest()
        return [
            t for c in self.clients_.values() if c["token_hash"] == digest for t in c["targets"]
        ]
