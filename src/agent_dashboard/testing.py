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
    ``memory`` of a container (no ``container_limits`` in the routes).
    """

    def __init__(
        self,
        directory: Any,
        targets: dict[str, dict] | None = None,
        *,
        own_files: bool = False,
        environments: bool = True,
        limits: bool = True,
    ) -> None:
        from pathlib import Path

        from agent_dashboard.bridge.gateway import GatewayFiles

        self.limits = limits
        self.files = GatewayFiles(Path(directory))
        self.url = "http://127.0.0.1:2222"
        self.environments = environments
        self.files.directory.mkdir(parents=True, exist_ok=True)
        self.files.operator_token.write_text("admin-token\n")
        targets = {"hal": {}, "rosi": {}} if targets is None else targets
        lines = ["config-version = 2", "", "[server]", "port = 2222", ""]
        if own_files:
            lines[1:1] = [f"include = [{', '.join(f'"systems/{n}.toml"' for n in targets)}]", ""]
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
        # What Slurm says about a waiting job.
        self.diagnosis: dict = {"reason": "Resources", "unavailable": False}
        self.calls: list[tuple] = []
        self.up = True
        self.connect_error: str | None = None
        self.factor_ok = "123456"
        # Folders of Slurm machines: requests and grants by id, and where links lead.
        self.folder_requests_: dict[str, dict] = {}
        self.folders_: dict[str, dict] = {}
        self.links: dict[str, str] = {}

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

    async def jobs(self, unit: str) -> list[dict]:
        """Of a Slurm unit only, as ``GatewayClient.jobs``: a job names the gateway's target and
        its environment (none: the machine's own container)."""
        self._check()
        cfg = self._units()[unit]
        return [
            dict(j)
            for j in self.jobs_
            if cfg.multijob
            and j["target"] == cfg.gateway_target
            and j.get("environment", "default") == cfg.environment
        ]

    async def jobs_of(self, client_id: str) -> list[dict]:
        self._check()
        return [dict(j) for j in self.jobs_ if j.get("owner") == client_id]

    def slurm_on(self, machine: str) -> None:
        """Turn Slurm jobs on in the machine's own file, as its settings page does."""
        from agent_dashboard.bridge.host_setup import HostSetup
        from agent_dashboard.bridge.models import SlurmSettings

        settings = SlurmSettings(jobs=True, storage="/scratch/me/computemcp")
        HostSetup(self.files.directory).set_slurm(self.files, machine, settings)

    def _set_route(self, unit: str, **values: Any) -> None:
        """A route changes; the units of a Slurm machine share its one login."""
        self.routes[unit].update(values)
        units = self._units()
        cfg = units.get(unit)  # None: gone from the configuration, not yet from the gateway
        for name, other in units.items():
            if cfg and cfg.multijob and other.gateway_target == cfg.gateway_target:
                self.routes[name].update(values)

    async def job(self, job_id: str) -> dict | None:
        self._check()
        return next((dict(j) for j in self.jobs_ if j["job_id"] == job_id), None)

    async def diagnose(self, job_id: str) -> dict:
        self._check()
        return dict(self.diagnosis)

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
            self._set_route(target, state="failed", last_error=self.connect_error)
            raise GatewayError(502, self.connect_error)
        self._set_route(
            target, state="connected", last_error=None, connected_since="2026-01-01T10:00:00+00:00"
        )
        return dict(self.routes[target])

    async def stop(self, target: str) -> dict:
        self._check()
        self.calls.append(("stop", target))
        self._set_route(target, state="disconnected", connected_since=None)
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

    def _queue(self, unit: str, name: str | None) -> tuple[str, dict]:
        from agent_dashboard.bridge.gateway import GatewayError

        machine, cfg = self._slurm(unit), self._units()[unit]
        name = name or machine.get("slurm", {}).get("default-queue") or ""
        queue = machine.get("queues", {}).get(name) or {}
        if cfg.environment not in queue.get("environments", {}):
            raise GatewayError(404, f"target '{unit}' or queue '{name}' not found")
        return name, queue

    async def preview(self, unit: str, overrides: dict, queue: str | None = None) -> dict:
        """A small stand-in for computeMCP's renderer: the kind's partition, the machine's
        options, then the request, held against the kind's limits."""
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        self.calls.append(("preview", unit, dict(overrides), *([queue] if queue else [])))
        name, table = self._queue(unit, queue)
        most = table["limits"]
        gpus = int(overrides.get("gpus-per-node", 1 if table["node"]["gpus"] else 0))
        for what, asked, limit in (
            ("nodes", int(overrides.get("nodes", 1)), most["nodes"]),
            ("gpus-per-node", gpus, most["gpus-per-node"]),
        ):
            if asked > limit:
                raise GatewayError(400, f"queue '{name}': {what} {asked} > max-{what} {limit}")
        sbatch = self._slurm(unit)["slurm"]["sbatch"]
        args = [f"--partition={table['partition']}"]
        args += [f"--{k}={v}" for k, v in sbatch.items() if k != "mapping"]
        args += [f"--gpus-per-node={gpus}"] if gpus else []
        return {
            "connected": self.routes[unit]["state"] == "connected",
            "planned": {"plan": {"nodes": 1, "gpus_per_node": gpus or None}},
            "sbatch_args": args,
            "srun_args": [],
            "quota_available": True,
        }

    async def shared(self, unit: str) -> dict:
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        self.calls.append(("shared", unit))
        if self.routes[unit]["state"] != "connected":
            raise GatewayError(409, "a live route connection is required")
        cfg, slurm = self._units()[unit], self._slurm(unit)["slurm"]
        name, queue = self._queue(unit, slurm.get("shared-queue") or "?")
        job = next(
            (
                j
                for j in self.jobs_
                if j["target"] == cfg.gateway_target
                and j["kind"] == "shared"
                and j["state"] != "terminal"
            ),
            None,
        )
        if job is None:
            job = {
                "job_id": f"job-{len(self.jobs_) + 1:032x}",
                "target": cfg.gateway_target,
                "queue": name,
                "environment": queue["default-environment"],
                "kind": "shared",
                "state": "pending",
                "scheduler_state": "PENDING",
                "slurm_job_id": str(4711 + len(self.jobs_)),
                "parameters": {},
                "created_at": 1767261600.0,
            }
            self.jobs_.append(job)
        return {**self.routes[unit], "job": dict(job), "job_id": job["job_id"]}

    # ---------------------------------------------------------------- folders of a cluster

    def ask_folder(self, client: str, path: str, access: str = "ro", reason: str = "why") -> str:
        """An agent's call of ``computeMCP_data_request``."""
        assert client in self.clients_, "the gateway refuses a client it does not know"
        request_id = f"dreq_{len(self.folder_requests_) + 1:016d}"
        self.folder_requests_[request_id] = {
            "request_id": request_id,
            "client": client,
            "target": next(iter(self.clients_[client]["access"])),
            "requested_path": path,
            "requested_access": access,
            "reason": reason,
            "created_at": 1767261600.0 + len(self.folder_requests_),
            "state": "pending",
        }
        return request_id

    def _decide_folder(self, request_id: str, state: str, reason: str, actor: str) -> dict:
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        request = self.folder_requests_[request_id]
        if request["state"] != "pending":
            raise GatewayError(409, "request is no longer pending", "request_state_conflict")
        request.update(state=state, decision_reason=reason, decision_actor=actor)
        return request

    def _look_at(self, unit: str) -> None:
        from agent_dashboard.bridge.gateway import GatewayError

        if self.routes[unit]["state"] != "connected":
            raise GatewayError(409, f"run 'target-open {unit}' first", "route_required")

    def _grant(self, client: str, target: str, path: str, access: str) -> dict:
        path = self.links.get(path, path)
        n = len(self.folders_) + 1
        grant = {
            "grant_id": f"dgrant_{n:016d}",
            "handle": f"data_{n:016d}",
            "client": client,
            "target": target,
            "native_path": path,
            "mount_path": path,
            "access": access,
            "approved_at": 1767265200.0,
            "state": "active",
        }
        self.folders_[grant["grant_id"]] = grant
        return grant

    async def folder_requests(self) -> list[dict]:
        self._check()
        return [dict(r) for r in self.folder_requests_.values() if r["state"] == "pending"]

    async def folder_request(self, request_id: str) -> dict:
        self._check()
        return dict(self.folder_requests_[request_id])

    async def approve_folder(self, request_id: str, access: str, reason: str) -> dict:
        self._check()
        request = self.folder_requests_[request_id]
        self._look_at(request["target"])
        self._decide_folder(request_id, "approved", reason, "admin")
        grant = self._grant(request["client"], request["target"], request["requested_path"], access)
        request.update(
            approved_path=grant["native_path"],
            approved_mount_path=grant["mount_path"],
            approved_access=access,
            handle=grant["handle"],
            grant_id=grant["grant_id"],
        )
        return dict(request)

    async def deny_folder(self, request_id: str, reason: str) -> None:
        self._decide_folder(request_id, "denied", reason, "admin")

    async def cancel_folder(self, request_id: str, reason: str) -> None:
        self._decide_folder(request_id, "cancelled", reason, "admin")

    async def folder_grants(self) -> list[dict]:
        self._check()
        return [dict(g) for g in self.folders_.values() if g["state"] == "active"]

    async def share_folder(
        self, unit: str, client_id: str, path: str, access: str, reason: str
    ) -> dict:
        self._check()
        self._look_at(unit)
        return dict(self._grant(client_id, self._units()[unit].gateway_target, path, access))

    async def revoke_folder(self, grant_id: str, reason: str) -> dict:
        self._check()
        self.folders_[grant_id].update(state="revoked", reason=reason)
        running = [j["job_id"] for j in self.jobs_ if j["state"] == "ready"]
        return {"affected": {"queued": [], "in_flight": [], "running": running}}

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
        if config.get("config-version") != 2:
            raise GatewayError(400, "'config-version = 2' is required in the entry config file")
        targets = {c.gateway_target: c for c in units.values()}
        for name, raw in config.get("targets", {}).items():
            if "slurm" in raw and "queues" not in raw:
                raise GatewayError(400, f"[targets.{name}] unprofiled Slurm target")
        for name, client in config.get("clients", {}).items():
            if old := {"targets", "job_limits"} & set(client):
                raise GatewayError(400, f"[clients.{name}] has unknown key(s): {sorted(old)}")
            for target, access in client.get("access", {}).items():
                if target not in targets:
                    raise GatewayError(400, f"[clients.{name}] unknown target '{target}'")
                queues = config["targets"].get(target, {}).get("queues", {})
                for queue, grant in access.get("queues", {}).items():
                    known = queues.get(queue, {}).get("environments", {})
                    if not grant["environments"] or set(grant["environments"]) - set(known):
                        raise GatewayError(400, f"[clients.{name}] unknown environment of {queue}")
        self.clients_ = config.get("clients", {})
        for grant in self.folders_.values():
            if grant["client"] not in self.clients_:
                grant["state"] = "revoked"
        self._sync_routes()

    def enrolled(self) -> list[str]:
        """The dashboard's clients the running gateway accepts."""
        return [c for c in self.clients_ if c.startswith("agentdash-")]

    def accepts(self, token: str) -> list[str]:
        """The targets a bearer token is good for, as the gateway would check it."""
        digest = "sha256:" + hashlib.sha256(token.encode()).hexdigest()
        return [
            t for c in self.clients_.values() if c.get("token_hash") == digest for t in c["access"]
        ]
