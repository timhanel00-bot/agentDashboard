"""Bridge integration (PLAN.md 7.2): agents reach compute targets through computeMCP.

The computeMCP gateway on this host owns the SSH routes; one route per target is shared by every
agent. Each ticked (agent, target) is one gateway client allowed exactly that target
(``clients.py``): ticking enrolls it (the dashboard sends the handshake and approves exactly that
request, so the click is the approval), unticking revokes it. The agent's session gets one stdio
MCP server per enrolled target (``mcp_servers``), run from the client kit (``mounts.py``).

Readings per target, shown on the checkbox's badge:

* ``Open``: the agent holds a client and the target's route is connected.
* ``Closed``: no client, or the route is disconnected (opened again while ticked).
* ``Unavailable``: the route failed or waits for a second factor (``login``). Replaces ``Open``
  only after ``UNAVAILABLE_HOLD`` readings in a row (a short network hiccup does not flap the
  badge); until then ``Open`` is shown with its age.
* ``Unknown``: the route is connecting, or the gateway did not answer.

A ticked target stays open: every refresh enrolls a missing client and reconnects a dropped
route (at most every ``RECONNECT_S``). Targets with a second factor never reconnect on their
own; they raise an attention item and the panel asks for the factor.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException

from agent_dashboard.bridge import mounts, ssh_config
from agent_dashboard.bridge.clients import ClientRecord, ClientStore, client_id, revoke
from agent_dashboard.bridge.gateway import (
    GatewayClient,
    GatewayError,
    TargetConfig,
    container_url,
    gateway_port,
)
from agent_dashboard.bridge.host_setup import HostSetup, RestartNeeded, SetupError
from agent_dashboard.bridge.models import (
    AgentBridge,
    BridgeTargets,
    NewTarget,
    ProjectBridgeResult,
    SshHosts,
    TargetState,
)
from agent_dashboard.domain.graph import LIVE_STATES, AgentNode
from agent_dashboard.events import now_iso
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.runtime.registry import UnknownRuntime
from agent_dashboard.services import Services

log = logging.getLogger(__name__)

POLL_S = 30.0
UNAVAILABLE_HOLD = 3
INFO_TTL_S = 30.0
START_WAIT_S = 20.0  # a freshly started gateway answers within this time
RECONNECT_S = 60.0  # a dropped route of a ticked target is reopened at most this often
# Private Slurm jobs an agent's client may hold on a multi-job target.
JOB_LIMIT = 1


@dataclass
class Track:
    """What is known about one agent's view of one target."""

    state: str = "Unknown"
    observed: str = "Unknown"
    confirmed: float | None = None  # time.time() of the last reading that confirmed ``state``
    streak: int = 0  # consecutive held-back Unavailable readings
    login: bool = False
    prompt: str = ""
    error: str = ""

    def apply(self, reading: str, now: float) -> None:
        self.observed = reading
        if reading in ("Open", "Closed"):
            self.state, self.confirmed, self.streak = reading, now, 0
            return
        if reading == "Unavailable":
            self.streak += 1
            if self.state != "Open" or self.streak >= UNAVAILABLE_HOLD:
                self.state, self.confirmed = "Unavailable", now
            return
        if self.state == "Unknown":
            self.confirmed = now


@dataclass
class AgentTrack:
    status: AgentBridge | None = None
    targets: dict[str, Track] = field(default_factory=dict)
    refreshed: float = 0.0


class BridgeService:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.gateway: Any = GatewayClient()
        self.store = ClientStore(services.config.state_dir / "compute-clients.json")
        self.kit = mounts.kit_dir(services.config.state_dir)
        self.host = HostSetup(services.config.state_dir)
        self._host_lock = asyncio.Lock()
        self._info: tuple[float, BridgeTargets, dict[str, TargetConfig]] | None = None
        self._tracks: dict[str, AgentTrack] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._explicit: set[str] = set()
        self._routes: dict[str, dict[str, Any]] = {}
        self._routes_at = 0.0
        self._reconnect_at: dict[str, float] = {}
        self._target_locks: dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------ targets

    async def targets(self, refresh: bool = False) -> BridgeTargets:
        return (await self._target_info(refresh))[0]

    async def _target_info(
        self, refresh: bool = False
    ) -> tuple[BridgeTargets, dict[str, TargetConfig]]:
        if self._info and not refresh and time.monotonic() - self._info[0] < INFO_TTL_S:
            return self._info[1], self._info[2]
        files = self.gateway.files
        info = BridgeTargets(
            available=False,
            gateway=self.gateway.url,
            config=str(files.config),
            kit=mounts.kit_ready(self.kit),
            ssh_config=str(ssh_config.user_path(files)),
            container_key=str(self.host.default_key(files)),
            setup_paths=self.host.paths(files),
        )
        configs: dict[str, TargetConfig] = {}
        try:
            configs = files.targets()
        except (OSError, ValueError) as exc:
            info.detail = f"The computeMCP gateway configuration cannot be read: {exc}"
        if not info.detail:
            try:
                info.version = str((await self.gateway.health()).get("version") or "")
                routes = await self.gateway.targets()
            except GatewayError as exc:
                info.detail = f"The computeMCP gateway does not answer: {exc.message}"
            else:
                self._routes, self._routes_at = routes, time.monotonic()
                info.targets = sorted(name for name in routes if name in configs)
                info.available = True
                if not info.targets:
                    info.detail = f"No targets are configured in {files.config}."
        self._info = (time.monotonic(), info, configs)
        return info, configs

    async def _route(self, target: str, max_age_s: float = 2.0) -> dict[str, Any]:
        """The gateway's status of ``target``'s route (shared by every agent)."""
        if time.monotonic() - self._routes_at > max_age_s:
            self._routes = await self.gateway.targets()
            self._routes_at = time.monotonic()
        return self._routes.get(target, {})

    # ------------------------------------------------------------------ host setup

    async def set_up_gateway(self) -> BridgeTargets:
        """Install and start the gateway on this host, unless it already answers."""
        async with self._host_lock:
            info = await self.targets(refresh=True)
            if info.available:
                return info
            try:
                await asyncio.to_thread(self.host.install, self.gateway.files, gateway_port())
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Setting up computeMCP: {exc}") from exc
            info = await self._wait_ready()
        await self._refresh_shown()
        return info

    async def _wait_ready(self) -> BridgeTargets:
        """Wait for a gateway that was just (re)started."""
        deadline = time.monotonic() + START_WAIT_S
        while not (info := await self.targets(refresh=True)).available:
            if time.monotonic() > deadline:
                raise HTTPException(
                    409,
                    f"computeMCP was set up, but does not work yet: {info.detail} "
                    "`journalctl --user -u 'agentdash-compute-gateway' -u "
                    "'compute-mcp-gateway'` shows why.",
                )
            await asyncio.sleep(0.5)
        return info

    async def read_ssh_hosts(self) -> SshHosts:
        path = ssh_config.user_path(self.gateway.files)
        try:
            hosts = await asyncio.to_thread(ssh_config.host_names, path)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, f"{path} cannot be read: {exc}") from exc
        return SshHosts(path=str(path), hosts=hosts)

    async def add_target(self, target: NewTarget) -> BridgeTargets:
        async with self._host_lock:
            try:
                restarted = await asyncio.to_thread(
                    self.host.add_target, self.gateway.files, target.model_dump()
                )
                if restarted:
                    await self._wait_ready()
                await self.gateway.reload()
            except RestartNeeded:
                raise HTTPException(
                    409,
                    {
                        "message": "The first host entered by hand needs one restart of the "
                        "computeMCP gateway.",
                        "needs_restart": True,
                    },
                ) from None
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Adding '{target.name}': {exc}") from exc
            except GatewayError as exc:
                raise HTTPException(
                    409,
                    f"'{target.name}' is saved, but the gateway did not reload: {exc.message}",
                ) from exc
            info = await self.targets(refresh=True)
        await self._refresh_shown()
        return info

    async def remove_target(self, name: str) -> BridgeTargets:
        """Untick the target everywhere, revoke its clients and remove it from the gateway."""
        async with self._host_lock:
            if name not in (await self.targets(refresh=True)).targets:
                raise HTTPException(404, f"bridge target {name} is not configured")
            try:
                # First the step that may refuse; the gateway keeps the target until the reload.
                await asyncio.to_thread(self.host.remove_target, self.gateway.files, name)
                for agent in self.services.graph.agents():
                    if name in agent.bridge_targets:
                        self._set_wanted(agent.id, name, False)
                self._drop_default(name)
                for record in self.store.of_target(name):
                    await self._revoke(record)
                await self.gateway.reload()
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Removing '{name}': {exc}") from exc
            except GatewayError as exc:
                raise HTTPException(
                    409, f"'{name}' is removed, but the gateway did not reload: {exc.message}"
                ) from exc
            info = await self.targets(refresh=True)
        await self._refresh_shown()
        return info

    def _drop_default(self, name: str) -> None:
        """New agents no longer start with ``name``, in the dashboard or any project."""

        def without(settings: Any) -> Any:
            left = [t for t in settings.bridge_targets if t != name]
            return settings.model_copy(update={"bridge_targets": left})

        settings, projects = self.services.settings, self.services.projects
        if name in settings.general().bridge_targets:
            settings.save(without(settings.general()))
        for project in projects.list():
            if name in (project.settings.bridge_targets or []):
                projects.update(project.id, settings=without(project.settings))

    async def _refresh_shown(self) -> None:
        """Re-read the agents whose panel was shown, so every open panel gets the change."""
        for agent_id in list(self._tracks):
            try:
                await self.refresh(agent_id)
            except Exception as exc:  # deleted meanwhile; the poll reports real trouble
                log.warning("bridge refresh of %s failed: %s", agent_id, exc)

    # ------------------------------------------------------------------ status

    def _track(self, agent_id: str) -> AgentTrack:
        return self._tracks.setdefault(agent_id, AgentTrack())

    def _lock(self, agent_id: str) -> asyncio.Lock:
        return self._locks.setdefault(agent_id, asyncio.Lock())

    async def task_info(self, agent: AgentNode) -> tuple[Any, Any]:
        """Return ``(runtime, task_info)``; raises ``LookupError`` when terok cannot answer."""
        try:
            runtime = self.services.runtimes.get("terok")
        except (UnknownRuntime, KeyError):
            raise LookupError("The terok runtime is not available in this app.") from None
        fn = getattr(runtime, "task_info", None)
        if fn is None:
            raise LookupError("The terok runtime does not report task details yet.")
        info = fn(agent)
        if inspect.isawaitable(info):
            info = await info
        return runtime, info

    async def status(self, agent_id: str, max_age_s: float = POLL_S / 2) -> AgentBridge:
        """The agent's bridge status, refreshed when older than ``max_age_s``."""
        track = self._track(agent_id)
        if track.status is None or time.monotonic() - track.refreshed > max_age_s:
            return await self.refresh(agent_id)
        return self._with_ages(track.status)

    async def refresh(self, agent_id: str, keep_open: bool = True) -> AgentBridge:
        """Read the agent's state; with ``keep_open`` also enroll and reconnect its ticked
        targets (a ticked target stays open, PLAN.md 7.2)."""
        async with self._lock(agent_id):
            agent = self.services.graph.get_agent(agent_id)
            track = self._track(agent_id)
            status = await self._probe(agent, track)
            if keep_open and status.status == "ok" and await self._keep_open(agent, status):
                status = await self._probe(agent, track)
            track.refreshed = time.monotonic()
            changed = track.status is None or _comparable(track.status) != _comparable(status)
            track.status = status
        if changed:
            self.services.bus.publish("bridge.state", self._with_ages(status))
        return self._with_ages(status)

    async def _probe(self, agent: AgentNode, track: AgentTrack) -> AgentBridge:
        result = AgentBridge(agent=agent.id, status="ok", checked_at=now_iso())
        info, configs = await self._target_info()
        names = info.targets

        def finish(status: str, detail: str, hint: str = "") -> AgentBridge:
            result.status, result.detail, result.hint = status, detail, hint  # type: ignore[assignment]
            result.targets = self._target_states(agent, track, names)
            return result

        if not info.available:
            return finish("not_installed", info.detail, gateway_hint())
        if not names:
            return finish("no_targets", info.detail)
        if agent.runtime != "terok":
            return finish(
                "not_terok",
                f"The bridge connects terok tasks only; this agent runs on '{agent.runtime}'.",
            )
        try:
            runtime, task = await self.task_info(agent)
        except LookupError as exc:
            return finish("no_runtime", str(exc))
        except Exception as exc:  # the terok runtime is someone else's code: report, never crash
            log.warning("task_info failed for %s: %s", agent.id, exc)
            return finish("error", f"Could not read the agent's terok task: {exc}")
        if not task:
            return finish(
                "no_task",
                "The agent's terok task does not exist yet. Start the agent; ticked targets "
                "open once its task runs.",
            )
        result.project = _get(task, "project")
        result.task_id = _get(task, "task_id")
        result.container = _get(task, "container")
        try:
            running = (await runtime.status(agent)).state == "running"
        except Exception as exc:
            return finish("error", f"Could not read the task's status: {exc}")
        self._project_setup(agent, result)
        try:
            routes = {name: await self._route(name) for name in names}
        except GatewayError as exc:
            return finish("error", f"The computeMCP gateway does not answer: {exc.message}")
        self._read_targets(agent, track, names, configs, routes)
        provisioned = await self.container_has_kit(result.container) if result.container else None
        if provisioned is False:
            if result.project_bridge:
                return finish(
                    "not_provisioned",
                    "The bridge is set up for this project, but this agent's container was "
                    "created before. It gets the computeMCP client when its container is "
                    "recreated (at its next start, or now with the button).",
                )
            if result.can_set_up:
                return finish(
                    "not_provisioned",
                    f"The terok project '{result.project}' has no computeMCP client mount and "
                    "no Shield grant for the gateway yet, so its tasks cannot reach it. The "
                    "dashboard created this project and can set the bridge up for it.",
                )
            return finish(
                "not_provisioned",
                f"The terok project '{result.project}' has no computeMCP client mount, so its "
                "tasks cannot reach the gateway. It was not created by the dashboard, so the "
                "dashboard leaves its project.yml alone: add these to it by hand, then "
                "recreate the task's container.",
                provision_hint(str(self.kit)),
            )
        if not running:
            return finish(
                "not_running",
                "The agent's task is not running. Ticked targets open when it runs.",
            )
        return finish("ok", "")

    def _read_targets(
        self,
        agent: AgentNode,
        track: AgentTrack,
        names: list[str],
        configs: dict[str, TargetConfig],
        routes: dict[str, dict[str, Any]],
    ) -> None:
        now = time.time()
        for name in sorted(set(names) | set(agent.bridge_targets)):
            t = track.targets.setdefault(name, Track())
            route = routes.get(name, {})
            state = str(route.get("state") or "")
            cfg = configs.get(name, TargetConfig(name))
            enrolled = self.store.get(agent.id, name) is not None
            needs_factor = cfg.interactive_auth and state != "connected"
            if not enrolled:
                reading = "Closed"
            elif state == "connected":
                reading = "Open"
            elif state == "connecting" and not route.get("awaiting_factor"):
                reading = "Unknown"
            elif state == "failed" or needs_factor:
                reading = "Unavailable"
            else:
                reading = "Closed"
            t.apply(reading, now)
            if state == "failed":
                t.error = str(route.get("last_error") or "the route failed")
            elif state == "connected":
                t.error = ""
            wanted_login = name in agent.bridge_targets and needs_factor
            if wanted_login and not t.login:
                self._raise_login(agent, name)
            elif not wanted_login and t.login:
                self._resolve_login(agent, name)
            t.login = wanted_login
            t.prompt = (
                f"{name} needs your second factor (one-time code) to log in" if t.login else ""
            )

    def _target_states(
        self, agent: AgentNode, track: AgentTrack, names: list[str]
    ) -> list[TargetState]:
        items = []
        for name in sorted(set(names) | set(agent.bridge_targets)):
            t = track.targets.get(name, Track())
            route = self._routes.get(name, {})
            items.append(
                TargetState(
                    name=name,
                    state=t.state,  # type: ignore[arg-type]
                    observed=t.observed,  # type: ignore[arg-type]
                    confirmed_at=_iso(t.confirmed),
                    wanted=name in agent.bridge_targets,
                    enrolled=self.store.get(agent.id, name) is not None,
                    route=str(route.get("state") or ""),
                    login=t.login,
                    prompt=t.prompt,
                    error=t.error,
                )
            )
        return items

    def _project_setup(self, agent: AgentNode, result: AgentBridge) -> None:
        """Whether the dashboard may set the bridge up for the agent's project: only for the
        terok project it provisioned itself, and only when the agent's task runs there."""
        result.project_id = agent.project or None
        binding = self.services.projects.binding(agent.project) if agent.project else None
        if binding is None or binding.mode != "provisioned" or not binding.target:
            return
        if binding.target != result.project:
            return
        result.can_set_up = True
        result.project_bridge = binding.bridge

    def _with_ages(self, status: AgentBridge) -> AgentBridge:
        copy = status.model_copy(deep=True)
        track = self._tracks.get(status.agent)
        now = time.time()
        for item in copy.targets:
            t = track.targets.get(item.name) if track else None
            if t and t.confirmed is not None:
                item.age_s = round(now - t.confirmed, 1)
        return copy

    async def container_has_kit(self, container: str) -> bool | None:
        """Whether the container carries the client kit mount (None: cannot tell)."""
        return await container_has_kit(container)

    # ------------------------------------------------------------------ keep ticked targets open

    async def _keep_open(self, agent: AgentNode, status: AgentBridge) -> bool:
        """Enroll missing clients and reconnect dropped routes of ticked targets. Returns
        whether anything was done (the caller reads the state again)."""
        _, configs = await self._target_info()
        acted = False
        for item in status.targets:
            if not item.wanted or item.name not in configs:
                continue
            cfg = configs[item.name]
            track = self._track(agent.id).targets.setdefault(item.name, Track())
            try:
                if await self._ensure_client(agent, item.name, cfg):
                    acted = True
                if item.route in ("connected", "connecting") or cfg.interactive_auth:
                    continue
                if time.monotonic() < self._reconnect_at.get(item.name, 0.0):
                    continue
                self._reconnect_at[item.name] = time.monotonic() + RECONNECT_S
                await self._connect(item.name)
                track.error = ""
                acted = True
            except GatewayError as exc:
                track.error = exc.message
                acted = True
                log.warning("keeping %s open for %s failed: %s", item.name, agent.id, exc)
        return acted

    async def _ensure_client(self, agent: AgentNode, target: str, cfg: TargetConfig) -> bool:
        """Enroll the agent's client for ``target`` unless the gateway still knows it."""
        record = self.store.get(agent.id, target)
        if record is not None:
            clients = await self.gateway.clients()
            if record.client_id in clients:
                return False
            self.store.drop(record.client_id)  # revoked behind our back: enroll a new one
        new_id = client_id(agent.id, target)
        token = await self.gateway.enroll(
            new_id,
            [target],
            label=f"agentDashboard: {agent.name} ({target})",
            job_limits={target: JOB_LIMIT} if cfg.multijob else None,
        )
        self.store.put(ClientRecord(client_id=new_id, agent=agent.id, target=target, token=token))
        log.info("enrolled %s for %s on %s", new_id, agent.id, target)
        return True

    async def _connect(self, target: str, factor: str | None = None) -> dict[str, Any]:
        lock = self._target_locks.setdefault(target, asyncio.Lock())
        try:
            async with lock:
                return await self.gateway.connect(target, factor)
        finally:
            self._routes_at = 0.0  # read the route again, also after a failed connect

    # ------------------------------------------------------------------ open and close

    async def open(self, agent_id: str, target: str, setup: bool = False) -> AgentBridge:
        """Tick a target: store it, and enroll and connect it now when the task runs (else when
        it runs).

        When the agent's project was made by the dashboard but lacks the bridge (or this
        agent's container predates it), ticking answers 409 with ``needs_setup`` and the text to
        confirm; with ``setup`` the project is set up first (PLAN.md 7.2, WP-E2) and the agent's
        container is recreated (now when it runs), after which the target opens."""
        info = await self.targets()
        if not info.available:
            raise HTTPException(409, {"message": info.detail, "status": "not_installed"})
        if target not in info.targets:
            raise HTTPException(404, f"bridge target {target} is not configured")
        status = await self.refresh(agent_id, keep_open=False)
        if status.status in ("not_installed", "no_targets", "not_terok", "no_runtime"):
            raise HTTPException(409, {"message": status.detail, "status": status.status})
        if status.status == "not_provisioned" and status.can_set_up:
            if not setup:
                raise HTTPException(
                    409,
                    {
                        "message": status.detail,
                        "status": status.status,
                        "needs_setup": True,
                        "project_bridge": status.project_bridge,
                    },
                )
            self._set_wanted(agent_id, target, True)
            await self.set_project_bridge(str(status.project_id), True, agent_id)
            return await self.refresh(agent_id)
        self._set_wanted(agent_id, target, True)
        self._reconnect_at.pop(target, None)  # the click asks for a connect now
        status = await self.refresh(agent_id)
        current = next((t for t in status.targets if t.name == target), None)
        if (
            status.status == "ok"
            and current is not None
            and current.error
            and current.state != "Open"
            and not current.login
        ):
            raise HTTPException(409, f"Could not open {target}: {current.error}")
        return status

    async def submit_factor(self, agent_id: str, target: str, factor: str) -> AgentBridge:
        """Log ``target``'s route in with a second factor typed into the panel. The factor goes
        to the gateway for this one login and is not kept anywhere."""
        _, configs = await self._target_info()
        if target not in configs:
            raise HTTPException(404, f"bridge target {target} is not configured")
        agent = self.services.graph.get_agent(agent_id)
        if target not in agent.bridge_targets:
            raise HTTPException(409, f"{target} is not ticked for {agent.name}")
        try:
            await self._ensure_client(agent, target, configs[target])
            await self._connect(target, factor)
        except GatewayError as exc:
            raise HTTPException(409, f"The login to {target} failed: {exc.message}") from exc
        return await self.refresh(agent_id)

    async def close(self, agent_id: str, target: str) -> AgentBridge:
        """Untick a target: end the agent's sessions and private jobs there and revoke its
        client. The route itself stays: other agents may use it."""
        self._set_wanted(agent_id, target, False)
        record = self.store.get(agent_id, target)
        if record is not None:
            try:
                await self._revoke(record)
            except GatewayError as exc:
                raise HTTPException(409, f"Could not close {target}: {exc.message}") from exc
        t = self._track(agent_id).targets.get(target)
        if t is not None and t.login:
            try:
                self._resolve_login(self.services.graph.get_agent(agent_id), target)
            except Exception:  # noqa: BLE001 - the agent may be gone
                pass
            t.login, t.prompt = False, ""
        return await self.refresh(agent_id, keep_open=False)

    async def _revoke(self, record: ClientRecord) -> None:
        await self.gateway.close_sessions(record.client_id)
        for job in await self.gateway.jobs(record.target):
            if job.get("owner") == record.client_id and job.get("state") not in (
                "terminal",
                "stopping",
            ):
                await self.gateway.cancel_job(str(job.get("job_id")))
        files = self.gateway.files
        if await asyncio.to_thread(revoke, files.config, files.tokens, record.client_id):
            await self.gateway.reload()
        self.store.drop(record.client_id)
        log.info("revoked %s", record.client_id)

    def _set_wanted(self, agent_id: str, target: str, wanted: bool) -> None:
        agent = self.services.graph.get_agent(agent_id)
        targets = [t for t in agent.bridge_targets if t != target]
        if wanted:
            targets.append(target)
        if sorted(targets) != sorted(agent.bridge_targets):
            self.services.graph.update_agent(agent_id, bridge_targets=sorted(targets))

    # ------------------------------------------------------------------ attention items

    @staticmethod
    def _login_summary(agent: AgentNode, target: str) -> str:
        return (
            f"The bridge to {target} for {agent.name} waits for your second factor. Open the "
            "agent's Bridge fold-out and enter it."
        )

    def _raise_login(self, agent: AgentNode, target: str) -> None:
        try:
            self.services.get("attention").raise_item(
                agent.id, "blocker", self._login_summary(agent, target)
            )
        except LookupError:
            pass

    def _resolve_login(self, agent: AgentNode, target: str) -> None:
        try:
            attention = self.services.get("attention")
        except LookupError:
            return
        summary = self._login_summary(agent, target)
        for item in attention.list(open_only=True, agent=agent.id):
            if item.summary == summary:
                attention.resolve(item.id)

    # ------------------------------------------------------------------ agent sessions

    async def mcp_servers(self, agent: AgentNode) -> list[dict[str, Any]]:
        """The agent's compute MCP servers for a new session: one stdio server per ticked
        target, enrolling missing clients first. Never fails the session start: without a
        gateway, or in a container without the client kit (a dashboard-wide default reaches
        projects that have no bridge), the agent simply starts without them."""
        if agent.runtime != "terok" or not agent.bridge_targets:
            return []
        try:
            _, task = await self.task_info(agent)
            container = _get(task, "container") if task else None
        except Exception:  # noqa: BLE001 - cannot tell: try as before
            container = None
        if container and await self.container_has_kit(container) is False:
            return []
        try:
            _, configs = await self._target_info()
            for target in agent.bridge_targets:
                if target in configs:
                    await self._ensure_client(agent, target, configs[target])
        except GatewayError as exc:
            log.warning("compute MCP servers for %s: %s", agent.id, exc)
        return [
            {
                "name": f"compute-{rec.target}",
                "command": mounts.LAUNCHER,
                "args": [],
                "env": {"COMPUTEMCP_GATEWAY": container_url(), "COMPUTEMCP_TOKEN": rec.token},
            }
            for rec in self.store.of_agent(agent.id)
            if rec.target in agent.bridge_targets
        ]

    # ------------------------------------------------------------------ project setup

    async def set_project_bridge(
        self, project_id: str, enabled: bool, agent_id: str | None = None
    ) -> ProjectBridgeResult:
        """Turn the bridge (client kit mount and Shield grant) of a dashboard-provisioned
        project on or off (PLAN.md 7.2, WP-E2). Existing containers are marked to be recreated
        at their next start; the agent whose panel was used is restarted now when it runs,
        which recreates its container."""
        projects = self.services.projects
        project = projects.get(project_id)
        if project.runtime_binding.mode == "adopted":
            raise HTTPException(
                409,
                f"The terok project '{project.runtime_binding.target}' was not created by the "
                "dashboard, so the dashboard never edits its project.yml. Add the bridge by "
                "hand as the bridge panel describes.",
            )
        try:
            runtime = self.services.runtimes.get("terok")
        except (UnknownRuntime, KeyError):
            raise HTTPException(409, "The terok runtime is not available in this app.") from None
        setter = getattr(runtime, "set_bridge", None)
        if setter is None:
            raise HTTPException(409, "The terok runtime cannot change project mounts.")
        if enabled and not mounts.kit_ready(self.kit):
            try:
                await asyncio.to_thread(mounts.build_kit, self.kit)
            except (FileNotFoundError, RuntimeError, OSError) as exc:
                raise HTTPException(409, f"The computeMCP client kit: {exc}") from exc
        try:
            changed, marked_ids = await setter(project, enabled)
        except RuntimeFailure as exc:
            raise HTTPException(409, str(exc)) from exc
        binding = projects.get(project_id).runtime_binding
        if binding.bridge != enabled:
            projects.set_binding(project_id, binding.model_copy(update={"bridge": enabled}))

        names = {a.id: a.name for a in projects.agents(project_id)}
        recreated: list[str] = []
        failed = ""
        panel = self.services.graph.get_agent(agent_id) if agent_id else None
        if panel is not None and panel.project == project_id and panel.runtime == "terok":
            if panel.id not in marked_ids and binding.target:
                # The project already was set up: the panel asks for its container only.
                await self._mark_recreate(runtime, panel)
            if self.services.sessions.is_running(panel.id):
                try:
                    await self.services.sessions.restart_agent(panel.id)
                    recreated.append(panel.name)
                except Exception as exc:  # saved; the next start recreates it
                    log.warning("restarting %s for the bridge failed: %s", panel.id, exc)
                    failed = (
                        f" Restarting {panel.name} failed ({exc}); its next start recreates it."
                    )
        marked = [names.get(i, i) for i in marked_ids if i in names and names[i] not in recreated]
        if not binding.target:
            detail = (
                "Saved. The project's terok project is created at the first start, with the "
                "bridge " + ("in place." if enabled else "left out.")
            )
        else:
            what = "added to" if enabled else "removed from"
            detail = (
                f"The computeMCP client mount and Shield grant were {what} the terok project "
                f"'{binding.target}'"
                if changed
                else f"The terok project '{binding.target}' already was as asked"
            )
            detail += ". They apply only when a container is created."
            if recreated:
                detail += f" Recreated the container of {', '.join(recreated)}."
            if marked:
                detail += (
                    f" {len(marked)} agent(s) get a fresh container at their next start: "
                    + ", ".join(marked[:10])
                    + "."
                )
            detail += failed
        for agent in projects.agents(project_id):
            if agent.runtime == "terok":
                self._track(agent.id).refreshed = 0.0  # re-read at the next poll
        if panel is not None:
            await self.refresh(panel.id)
        return ProjectBridgeResult(
            enabled=enabled, changed=changed, recreated=recreated, marked=marked, detail=detail
        )

    @staticmethod
    async def _mark_recreate(runtime: Any, agent: AgentNode) -> None:
        mark = getattr(runtime, "mark_recreate", None)
        if mark is not None:
            result = mark(agent)
            if inspect.isawaitable(result):
                await result

    # ------------------------------------------------------------------ new agents

    def created_by_api(self, agent_id: str) -> None:
        """POST /api/nodes applied the project's targets (or the caller's) already."""
        self._explicit.add(agent_id)

    def apply_new_agent_defaults(self, agent_id: str) -> None:
        """A new terok agent made by another route (a preset drop) starts with the targets its
        project (or the dashboard) sets for new agents."""
        if agent_id in self._explicit:
            self._explicit.discard(agent_id)
            return
        try:
            agent = self.services.graph.get_agent(agent_id)
            targets = self.services.settings.for_project(agent.project).bridge_targets
        except Exception:  # noqa: BLE001 - deleted meanwhile, or not an agent
            return
        if agent.runtime != "terok" or agent.bridge_targets or not targets:
            return
        self.services.graph.update_agent(agent_id, bridge_targets=targets)

    # ------------------------------------------------------------------ lifecycle

    def forget(self, agent_id: str) -> None:
        self._tracks.pop(agent_id, None)
        self._locks.pop(agent_id, None)

    async def end_sessions(self, agent_id: str) -> None:
        """A deleted agent: revoke all its clients."""
        for record in self.store.of_agent(agent_id):
            try:
                await self._revoke(record)
            except (GatewayError, OSError, ValueError) as exc:
                log.warning("revoking %s failed: %s", record.client_id, exc)

    def task_stopped(self, agent_id: str) -> None:
        track = self._tracks.get(agent_id)
        if track:
            track.refreshed = 0.0

    async def poll_once(self) -> None:
        for agent in self.services.graph.agents():
            if agent.runtime != "terok" or agent.state not in LIVE_STATES:
                continue
            try:
                await self.refresh(agent.id)
            except Exception:
                log.exception("bridge refresh of %s failed", agent.id)


async def container_has_kit(container: str) -> bool | None:
    """Whether the container carries the client kit mount (None: cannot tell)."""
    podman = shutil.which("podman")
    if not podman:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            podman,
            "container",
            "inspect",
            "--format",
            "json",
            container,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    except (OSError, TimeoutError):
        return None
    if proc.returncode:
        return None
    try:
        rows = json.loads(out or b"[]")
    except ValueError:
        return None
    if not rows:
        return None
    return any(m.get("Destination") == mounts.KIT_TARGET for m in rows[0].get("Mounts", []))


def gateway_hint() -> str:
    return (
        "The gateway is needed once on this host, not in every container: containers get their "
        "client from the dashboard. Setting it up installs computeMCP in the dashboard's data "
        "folder and starts it as a user service. An existing computeMCP configuration is kept."
    )


def provision_hint(kit: str) -> str:
    return (
        "In the terok project's project.yml:\n"
        "  run:\n"
        f"    podman_args: [--volume, '{kit}:{mounts.KIT_TARGET}:ro,z']\n"
        "  shield:\n"
        f"    allow: ['{mounts.shield_grant(gateway_port())}']\n"
        "The kit is built when the bridge is first switched on in a dashboard-made project."
    )


def _get(info: Any, key: str) -> Any:
    if isinstance(info, dict):
        return info.get(key)
    return getattr(info, key, None)


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _comparable(status: AgentBridge) -> dict[str, Any]:
    data = status.model_dump(mode="json", exclude={"checked_at"})
    for item in data["targets"]:
        item.pop("age_s", None)
        item.pop("confirmed_at", None)
    return data
