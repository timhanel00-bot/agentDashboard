"""Helpers for tests of every package (fixtures live in ``tests/conftest.py``)."""

from __future__ import annotations

import asyncio
import hashlib
import time
import tomllib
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
    """

    def __init__(self, directory: Any, targets: dict[str, dict] | None = None) -> None:
        from pathlib import Path

        from agent_dashboard.bridge.gateway import GatewayFiles

        self.files = GatewayFiles(Path(directory))
        self.url = "http://127.0.0.1:2222"
        self.files.directory.mkdir(parents=True, exist_ok=True)
        self.files.operator_token.write_text("admin-token\n")
        targets = {"hal": {}, "rosi": {}} if targets is None else targets
        lines = ["[server]", "port = 2222", ""]
        for name, extra in targets.items():
            lines.append(f"[targets.{name}]")
            lines.append(f'ssh_targets = ["{name}"]')
            for key, value in extra.items():
                lines.append(f"{key} = {'true' if value is True else repr(value)}")
            lines.append("")
        self.files.config.write_text("\n".join(lines))
        self.files.tokens.write_text("[tokens]\n")
        self.routes: dict[str, dict] = {
            name: {"name": name, "state": "disconnected", "last_error": None} for name in targets
        }
        self.clients_: dict[str, dict] = {}
        self.jobs_: list[dict] = []
        self.calls: list[tuple] = []
        self.up = True
        self.connect_error: str | None = None
        self.factor_ok = "123456"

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
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        self.calls.append(("connect", target, factor))
        interactive = "interactive_auth = true" in self._target_block(target)
        if interactive and factor != self.factor_ok:
            raise GatewayError(503, f"{target} requires a second factor")
        if self.connect_error:
            self.routes[target].update(state="failed", last_error=self.connect_error)
            raise GatewayError(502, self.connect_error)
        self.routes[target].update(state="connected", last_error=None)
        return dict(self.routes[target])

    async def close_sessions(self, client_id: str) -> None:
        self._check()
        self.calls.append(("close_sessions", client_id))

    async def cancel_job(self, job_id: str) -> None:
        self._check()
        self.calls.append(("cancel_job", job_id))

    async def reload(self) -> None:
        """Takes over the clients of the configuration file; refuses one the gateway would."""
        from agent_dashboard.bridge.gateway import GatewayError

        self._check()
        self.calls.append(("reload",))
        config = tomllib.loads(self.files.config.read_text())
        targets = config.get("targets", {})
        for name, client in config.get("clients", {}).items():
            if unknown := set(client["targets"]) - set(targets):
                raise GatewayError(400, f"[clients.{name}] references unknown target {unknown}")
        self.clients_ = config.get("clients", {})

    def _target_block(self, target: str) -> str:
        text = self.files.config.read_text()
        start = text.find(f"[targets.{target}]")
        end = text.find("\n[", start + 1)
        return text[start : end if end != -1 else None]

    def enrolled(self) -> list[str]:
        """The dashboard's clients the running gateway accepts."""
        return [c for c in self.clients_ if c.startswith("agentdash-")]

    def accepts(self, token: str) -> list[str]:
        """The targets a bearer token is good for, as the gateway would check it."""
        digest = "sha256:" + hashlib.sha256(token.encode()).hexdigest()
        return [
            t for c in self.clients_.values() if c["token_hash"] == digest for t in c["targets"]
        ]
