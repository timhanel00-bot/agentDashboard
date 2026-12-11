"""Bridge integration (PLAN.md 7.2): agents reach compute targets through computeMCP.

The computeMCP gateway on this host owns the SSH routes; one route per target is shared by every
agent. A bridge is a gateway target with a display name and the scopes it is offered at
(``registry.py``). Being offered one, an agent's session gets a stdio MCP server for it
(``mcp_servers``), run from the client kit (``mounts.py``) with a token of its own. The gateway
refuses that token until the user opens the bridge for this very agent (``open``); closing it
makes the gateway refuse it again. Neither needs a restart of the agent.

Readings per target, shown on the checkbox's badge:

* ``Open``: the agent's client is active and the target's route is connected.
* ``Closed``: not opened, or the route is disconnected (connected again while open).
* ``Unavailable``: the route failed or waits for a second factor (``login``). Replaces ``Open``
  only after ``UNAVAILABLE_HOLD`` readings in a row (a short network hiccup does not flap the
  badge); until then ``Open`` is shown with its age.
* ``Unknown``: the route is connecting, or the gateway did not answer.

The dashboard connects only when the user clicks, and then once: a failed attempt, and a route that
drops later, closes the bridge with the reason, and the next attempt is the next click. (A server
that refuses us may block us for trying on.) A target with a second factor stays open without its
route, raises an attention item, and the panel asks for the factor.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from agent_dashboard.bridge import mounts, ssh_config
from agent_dashboard.bridge.clients import ClientRecord, ClientStore, activate, revoke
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
    Bridge,
    BridgeTargets,
    NewTarget,
    OpenTask,
    ProjectBridgeResult,
    ScopeBridge,
    ScopeBridges,
    SshHosts,
    TargetState,
)
from agent_dashboard.bridge.registry import (
    BridgeRegistry,
    Offers,
    UnknownScope,
    node_scope,
    project_scope,
)
from agent_dashboard.domain.graph import LIVE_STATES, AgentNode
from agent_dashboard.domain.projects import Project
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphState
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.runtime.registry import UnknownRuntime
from agent_dashboard.services import Services

log = logging.getLogger(__name__)

POLL_S = 30.0
UNAVAILABLE_HOLD = 3
INFO_TTL_S = 30.0
START_WAIT_S = 20.0  # a freshly started gateway answers within this time
# Whether the container behind a connected route answers is asked again after this long.
ANSWERED_S = 120.0
RECHECK_S = 15.0
ANSWER_TIMEOUT_S = 8.0
TRY_AGAIN = "Nothing is tried again by itself. Tick the bridge to try once more."
LOST = "The connection was lost, so the bridge was closed. Tick it to connect again."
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
    lost: bool = False  # closed because its route dropped; until it is opened again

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
        self.registry = BridgeRegistry(services.store)
        self.gateway: Any = GatewayClient()
        self.store = ClientStore(services.config.state_dir / "compute-clients.json")
        self.kit = mounts.kit_dir(services.config.state_dir)
        self.host = HostSetup(services.config.state_dir)
        self._host_lock = asyncio.Lock()
        self._info: tuple[float, BridgeTargets, dict[str, TargetConfig]] | None = None
        self._tracks: dict[str, AgentTrack] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # target -> (connected since, valid until, its container does not answer)
        self._answers: dict[str, tuple[str, float, bool]] = {}
        # Bridges each running agent's session has an MCP server for.
        self._sessions: dict[str, set[str]] = {}
        # One change of the gateway's configuration at a time.
        self._config_lock = asyncio.Lock()
        self._routes: dict[str, dict[str, Any]] = {}
        self._routes_at = 0.0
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

    async def add_bridge(self, target: NewTarget) -> Bridge:
        if target.scope is not None:
            self._check_scope(target.scope)
        async with self._host_lock, self._config_lock:
            try:
                files, values = self.gateway.files, target.model_dump()
                bridge = self.host.free_id(files, values)
                restarted = await asyncio.to_thread(
                    self.host.add_target, files, {**values, "name": bridge}
                )
                self.registry.rename(bridge, target.name)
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
            await self.targets(refresh=True)
        if target.scope is not None:
            await self.set_offer(bridge, target.scope, True, confirm=True)
        else:
            self._changed()
        return next(b for b in await self.bridges() if b.id == bridge)

    async def remove_bridge(self, bridge: str) -> None:
        """Close the bridge for every task, then take it out of the gateway and the registry."""
        await self._known(bridge)
        async with self._host_lock:
            _, configs = await self._target_info(refresh=True)
            try:
                async with self._config_lock:
                    if bridge in configs:
                        # First the step that may refuse. One reload for all: the gateway rejects
                        # a configuration with clients of a target that is gone.
                        await asyncio.to_thread(self.host.remove_target, self.gateway.files, bridge)
                    for agent in self.services.graph.agents():
                        self._set_wanted(agent.id, bridge, False)
                    for record in self.store.of_target(bridge):
                        if record.active:
                            await self._withdraw(record)
                        self.store.drop(record.client_id)
                    self.registry.forget(bridge)
                    if bridge in configs:
                        await self.gateway.reload()
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Removing '{bridge}': {exc}") from exc
            except GatewayError as exc:
                raise HTTPException(
                    409, f"'{bridge}' is removed, but the gateway did not reload: {exc.message}"
                ) from exc
            await self.targets(refresh=True)
        for servers in self._sessions.values():
            servers.discard(bridge)
        self._changed()
        await self._refresh_shown()

    # ------------------------------------------------------------------ registry

    def offers(self) -> Offers:
        return self.registry.offers(self.services.graph.load(), self.services.projects.names())

    def _changed(self) -> None:
        self.services.bus.publish("bridges.changed", {})

    def _check_scope(self, scope: str) -> Offers:
        offers = self.offers()
        try:
            offers.chain(scope)
        except UnknownScope as exc:
            raise HTTPException(404, str(exc)) from None
        return offers

    async def _known(self, bridge: str) -> None:
        if not any(b.id == bridge for b in await self.bridges()):
            raise HTTPException(404, f"there is no bridge {bridge}")

    async def bridges(self) -> list[Bridge]:
        """Every bridge of the gateway, and those only tasks or scopes still name."""
        info, configs = await self._target_info()
        offers, names = self.offers(), self.registry.names()
        open_tasks = self._open_tasks(offers)
        items = []
        for bridge in {*configs, *offers.entries, *open_tasks}:
            cfg = configs.get(bridge)
            route = self._routes.get(bridge, {}) if info.available else {}
            host = cfg.host if cfg else ""
            items.append(
                Bridge(
                    id=bridge,
                    name=names.get(bridge, bridge),
                    host=ssh_config.typed_host(self.gateway.files, host) or host,
                    image=cfg.image if cfg else "",
                    gpus=list(cfg.gpus) if cfg else [],
                    runtime=cfg.runtime if cfg else "",
                    configured=cfg is not None,
                    route=str(route.get("state") or ""),
                    error=str(route.get("last_error") or "")
                    if route.get("state") == "failed"
                    else "",
                    offers=offers.offers_of(bridge),
                    open=open_tasks.get(bridge, []),
                )
            )
        return sorted(items, key=lambda b: (b.name.lower(), b.id))

    def _open_tasks(self, offers: Offers) -> dict[str, list[OpenTask]]:
        found: dict[str, list[OpenTask]] = {}
        agents = [n for n in offers.state.nodes.values() if isinstance(n, AgentNode)]
        for agent in sorted(agents, key=lambda a: (offers.projects.get(a.project, ""), a.name)):
            track = self._tracks.get(agent.id)
            for bridge in agent.bridge_targets:
                reading = track.targets.get(bridge) if track else None
                found.setdefault(bridge, []).append(
                    OpenTask(
                        agent=agent.id,
                        name=agent.name,
                        project=offers.projects.get(agent.project, ""),
                        state=reading.state if reading else "Unknown",  # type: ignore[arg-type]
                        active=self._active(agent.id, bridge),
                    )
                )
        return found

    async def scope_bridges(self, scope: str) -> ScopeBridges:
        """What the settings window of one scope shows."""
        offers = self._check_scope(scope)
        chain = offers.chain(scope)
        result = ScopeBridges(scope=offers.ref(scope))
        for bridge in await self.bridges():
            origin = offers.origin(bridge.id, chain)
            inside = [t for t in bridge.open if scope in offers.chain(node_scope(t.agent))]
            result.bridges.append(
                ScopeBridge(
                    id=bridge.id,
                    name=bridge.name,
                    host=bridge.host,
                    image=bridge.image,
                    configured=bridge.configured,
                    offered=offers.offered(bridge.id, scope),
                    origin=offers.ref(origin) if origin else None,
                    open=inside,
                )
            )
        return result

    async def rename(self, bridge: str, name: str) -> None:
        await self._known(bridge)
        self.registry.rename(bridge, name)
        self._changed()
        await self._refresh_shown()

    async def set_offer(self, bridge: str, scope: str, offered: bool, confirm: bool) -> None:
        """Offer a bridge at a scope, or leave the scope out. Opens nothing; closes the bridge
        for tasks it is no longer offered to. Without ``confirm`` it answers 409 with
        ``needs_confirm`` when that happens or when projects must get the client first."""
        before = self._check_scope(scope)
        await self._known(bridge)
        after = self.offers()
        after.set(bridge, scope, offered)
        lost = before.lost(after)
        projects = self._without_client(after) if offered else []
        if (lost or projects) and not confirm:
            text = []
            if lost:
                text.append(_closes(lost, self.registry.names()))
            if projects:
                text.append(
                    f"The containers of {', '.join(p.name for p in projects)} get the computeMCP "
                    "client and network access to the gateway. Existing containers are "
                    "recreated for that at their agent's next start."
                )
            raise HTTPException(409, {"message": " ".join(text), "needs_confirm": True})
        self.registry.save(after)
        self._changed()
        await self.reconcile()
        for project in projects:
            await self.set_project_bridge(project.id, True)
        await self._refresh_shown()

    def set_task_offers(self, agent_id: str, bridges: list[str]) -> None:
        """The create dialog's choice for a new task: exactly these are offered to it."""
        offers, scope = self.offers(), node_scope(agent_id)
        for bridge in {*offers.entries, *bridges}:
            if offers.offered(bridge, scope) != (bridge in bridges):
                offers.set(bridge, scope, bridge in bridges)
        self.registry.save(offers)
        self._changed()

    def copy_offers(self, copies: dict[str, str]) -> None:
        """Pasted copies (old node id -> new) are offered what their originals' own entries say.
        Nothing is open for a copy."""
        offers = self.offers()
        for entries in offers.entries.values():
            for old, new in copies.items():
                if node_scope(old) in entries:
                    entries[node_scope(new)] = entries[node_scope(old)]
        self.registry.save(offers)
        self._changed()

    def check_graph_change(self, change: Callable[[GraphState], Any]) -> None:
        """Answer 409 with ``needs_confirm`` when moving nodes would close bridges."""
        before = self.offers()
        if not any(getattr(n, "bridge_targets", None) for n in before.state.nodes.values()):
            return
        state = before.state.copy()
        change(state)
        state.cleanup()
        after = self.registry.offers(state, before.projects)
        if lost := before.lost(after):
            raise HTTPException(
                409, {"message": _closes(lost, self.registry.names()), "needs_confirm": True}
            )

    def _without_client(self, offers: Offers) -> list[Project]:
        """Dashboard-made terok projects that are offered a bridge but whose containers have no
        computeMCP client."""
        found = []
        for project in self.services.projects.list():
            binding = project.runtime_binding
            if binding.mode == "adopted" or binding.bridge:
                continue
            agents = [a for a in self.services.projects.agents(project.id) if a.runtime == "terok"]
            scopes = [node_scope(a.id) for a in agents]
            if self.services.projects.effective_runtime(project) == "terok":
                scopes.append(project_scope(project.id))
            if any(offers.offered(b, s) for b in offers.entries for s in scopes):
                found.append(project)
        return found

    async def give_client(self) -> None:
        """Projects made after a bridge was offered to them get the client as well."""
        for project in self._without_client(self.offers()):
            try:
                await self.set_project_bridge(project.id, True)
            except HTTPException as exc:  # opening a bridge there asks for it again
                log.warning("bridge client for %s: %s", project.name, exc.detail)

    async def reconcile(self) -> None:
        """Close what is open but no longer offered or wanted (moved and deleted tasks, changed
        scopes, a close the gateway missed)."""
        offers = self.offers()
        agents = {a.id: a for a in self.services.graph.agents()}
        changed = False
        for agent in agents.values():
            for bridge in agent.bridge_targets:
                if not offers.offered(bridge, node_scope(agent.id)):
                    self._set_wanted(agent.id, bridge, False)
                    changed = True
        for record in self.store.all():
            if record.active and not self._wanted(record):
                try:
                    await self._deactivate(record)
                except (GatewayError, OSError, ValueError) as exc:  # tried again at every poll
                    log.warning("closing %s failed: %s", record.client_id, exc)
                    continue
            if record.agent not in agents:
                self.store.drop(record.client_id)
        self.registry.save(offers)
        if changed:
            self._changed()
            await self._refresh_shown()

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
        """Read the agent's state; with ``keep_open`` also add missing clients of its opened
        targets and close those whose route dropped (PLAN.md 7.2)."""
        async with self._lock(agent_id):
            agent = self.services.graph.get_agent(agent_id)
            track = self._track(agent_id)
            status = await self._probe(agent, track)
            if keep_open and status.status == "ok" and await self._look_after(agent, status):
                agent = self.services.graph.get_agent(agent_id)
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
        offered = self.offers().to_agent(agent.id)
        names = [name for name in info.targets if name in offered]

        def finish(status: str, detail: str, hint: str = "") -> AgentBridge:
            result.status, result.detail, result.hint = status, detail, hint  # type: ignore[assignment]
            result.targets = self._target_states(agent, track, names)
            return result

        if not info.available:
            return finish("not_installed", info.detail, gateway_hint())
        if agent.runtime != "terok":
            return finish(
                "not_terok",
                f"The bridge connects terok tasks only; this agent runs on '{agent.runtime}'.",
            )
        if not names:
            return finish("no_targets", "No bridge is offered to this task.")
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
                "The agent's terok task does not exist yet. Start the agent; opened bridges "
                "connect once its task runs.",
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
        for name, route in routes.items():
            cfg = configs.get(name, TargetConfig(name))
            if self._active(agent.id, name) and await self._container_silent(name, route, cfg):
                routes[name] = {**route, "silent": True}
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
                "The agent's task is not running. Opened bridges connect when it runs.",
            )
        return finish("ok", "")

    async def _container_silent(self, name: str, route: dict[str, Any], cfg: TargetConfig) -> bool:
        """Whether the route is up but the container behind it is not: the gateway reports only
        the route. An SSH server says its name first, so reading that is enough."""
        port = route.get("local_port")
        # Private Slurm jobs have containers of their own, which run only with a job.
        if route.get("state") != "connected" or not port or cfg.multijob:
            return False
        since = str(route.get("connected_since"))
        known = self._answers.get(name)
        if known and known[0] == since and time.time() < known[1]:
            return known[2]
        silent = not await ssh_answers(int(port))
        until = time.time() + (RECHECK_S if silent else ANSWERED_S)
        self._answers[name] = (since, until, silent)
        return silent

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
            enrolled = self._active(agent.id, name)
            needs_factor = cfg.interactive_auth and state != "connected"
            if not enrolled:
                reading = "Closed"
            elif state == "connected":
                reading = "Unavailable" if route.get("silent") else "Open"
            elif state == "connecting" and not route.get("awaiting_factor"):
                reading = "Unknown"
            elif state == "failed" or needs_factor:
                reading = "Unavailable"
            else:
                reading = "Closed"
            t.apply(reading, now)
            if state == "failed":
                t.error = str(route.get("last_error") or "the route failed")
            elif route.get("silent"):
                t.error = (
                    f"The gateway is connected to {cfg.host or name}, but the bridge's container "
                    "there does not answer. `docker ps -a` and `docker logs` on that host tell why."
                )
            elif state == "connected":
                t.error, t.lost = "", False
            if t.lost:
                t.error = LOST + (f"\n{route['last_error']}" if route.get("last_error") else "")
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
        labels = self.registry.names()
        session = self._sessions.get(agent.id)
        running = session is not None and self.services.sessions.is_running(agent.id)
        for name in sorted(set(names) | set(agent.bridge_targets)):
            t = track.targets.get(name, Track())
            route = self._routes.get(name, {})
            items.append(
                TargetState(
                    name=name,
                    label=labels.get(name, name),
                    state=t.state,  # type: ignore[arg-type]
                    observed=t.observed,  # type: ignore[arg-type]
                    confirmed_at=_iso(t.confirmed),
                    wanted=name in agent.bridge_targets,
                    enrolled=self._active(agent.id, name),
                    needs_restart=running and name not in (session or ()),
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

    # ------------------------------------------------------------------ keep opened bridges open

    async def _look_after(self, agent: AgentNode, status: AgentBridge) -> bool:
        """Activate missing clients of opened bridges, and close a bridge whose route dropped:
        only the user's click connects. Returns whether anything was done (the caller reads the
        state again)."""
        _, configs = await self._target_info()
        acted = False
        for item in status.targets:
            if not item.wanted or item.name not in configs:
                continue
            cfg = configs[item.name]
            track = self._track(agent.id).targets.setdefault(item.name, Track())
            try:
                if item.route in ("disconnected", "failed") and not cfg.interactive_auth:
                    acted = track.lost = True
                    self._set_wanted(agent.id, item.name, False)
                    record = self.store.get(agent.id, item.name)
                    if record is not None:
                        await self._deactivate(record)
                elif await self._ensure_client(agent, item.name, cfg):
                    acted = True
            except GatewayError as exc:
                track.error = exc.message
                acted = True
                log.warning("looking after %s for %s failed: %s", item.name, agent.id, exc)
        return acted

    def _active(self, agent_id: str, target: str) -> bool:
        record = self.store.get(agent_id, target)
        return record is not None and record.active

    def _wanted(self, record: ClientRecord) -> bool:
        """Whether the user has the bridge open for this client's agent and it is offered."""
        offers = self.offers()
        node = offers.state.nodes.get(record.agent)
        return (
            isinstance(node, AgentNode)
            and record.target in node.bridge_targets
            and offers.offered(record.target, node_scope(node.id))
        )

    async def _ensure_client(self, agent: AgentNode, target: str, cfg: TargetConfig) -> bool:
        """Let the agent's client use ``target``, unless the gateway already does."""
        record = self.store.ensure(agent.id, target)
        files = self.gateway.files
        async with self._config_lock:
            if not self._wanted(record):
                return False  # closed or taken away meanwhile
            if record.client_id in await self.gateway.clients():
                self.store.set_active(record.client_id, True)
                return False
            # Marked first: whatever fails below, a later close cleans up.
            self.store.set_active(record.client_id, True)
            try:
                await asyncio.to_thread(
                    activate,
                    files.config,
                    record,
                    f"agentDashboard: {agent.name} ({target})",
                    {target: JOB_LIMIT} if cfg.multijob else None,
                )
            except (OSError, ValueError) as exc:
                raise GatewayError(0, f"{files.config} cannot be changed: {exc}") from exc
            try:
                await self.gateway.reload()
            except GatewayError:
                await asyncio.to_thread(revoke, files.config, files.tokens, record.client_id)
                raise
        log.info("activated %s for %s on %s", record.client_id, agent.id, target)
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
        """Open a bridge for one agent: connect the route, once, and activate the agent's client
        (when its task runs). A failed attempt leaves the bridge closed. Refused when the bridge is
        not offered to the agent.

        When the agent's project was made by the dashboard but lacks the client kit (or this
        agent's container predates it), this answers 409 with ``needs_setup`` and the text to
        confirm; with ``setup`` the project is set up first (PLAN.md 7.2, WP-E2) and the agent's
        container is recreated (now when it runs), after which the bridge opens."""
        info = await self.targets()
        if not info.available:
            raise HTTPException(409, {"message": info.detail, "status": "not_installed"})
        if target not in info.targets:
            raise HTTPException(404, f"bridge target {target} is not configured")
        self.services.graph.get_agent(agent_id)  # 404 when unknown
        if not self.offers().offered(target, node_scope(agent_id)):
            raise HTTPException(409, f"{target} is not offered to this task")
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
            await self._connect_once(target)
            self._set_wanted(agent_id, target, True)
            await self.set_project_bridge(str(status.project_id), True, agent_id)
            return await self.refresh(agent_id)
        await self._connect_once(target)
        self._set_wanted(agent_id, target, True)
        status = await self.refresh(agent_id)
        current = next((t for t in status.targets if t.name == target), None)
        if (
            status.status == "ok"
            and current is not None
            and current.error
            and current.state != "Open"
            and not current.login
        ):
            await self.close(agent_id, target)
            raise HTTPException(409, f"Could not open {target}: {current.error}\n{TRY_AGAIN}")
        return status

    async def _connect_once(self, target: str) -> None:
        """The one attempt of a click; a target with a second factor waits for the factor."""
        _, configs = await self._target_info()
        if configs.get(target, TargetConfig(target)).interactive_auth:
            return
        try:
            route = await self._route(target, max_age_s=0)
            if route.get("state") != "connected":
                await self._connect(target)
        except GatewayError as exc:
            name = self.registry.names().get(target, target)
            raise HTTPException(
                409, f"Could not connect to {name}: {exc.message}\n{TRY_AGAIN}"
            ) from exc

    async def submit_factor(self, agent_id: str, target: str, factor: str) -> AgentBridge:
        """Log ``target``'s route in with a second factor typed into the panel. The factor goes
        to the gateway for this one login and is not kept anywhere."""
        _, configs = await self._target_info()
        if target not in configs:
            raise HTTPException(404, f"bridge target {target} is not configured")
        agent = self.services.graph.get_agent(agent_id)
        if target not in agent.bridge_targets:
            raise HTTPException(409, f"{target} is not open for {agent.name}")
        try:
            await self._ensure_client(agent, target, configs[target])
            await self._connect(target, factor)
        except GatewayError as exc:
            raise HTTPException(409, f"The login to {target} failed: {exc.message}") from exc
        return await self.refresh(agent_id)

    async def close(self, agent_id: str, target: str) -> AgentBridge:
        """Close a bridge for one agent: end its sessions and private jobs there and have the
        gateway refuse its token. The route itself stays: other agents may use it."""
        self._set_wanted(agent_id, target, False)
        record = self.store.get(agent_id, target)
        if record is not None:
            try:
                await self._deactivate(record)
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

    async def _deactivate(self, record: ClientRecord) -> None:
        """Have the gateway refuse the client. Its record (and token) stays, so a later ``open``
        works for the running session. A client that could not be taken out completely stays
        marked active, and ``reconcile`` tries again."""
        if not record.active:
            return
        async with self._config_lock:
            if self._wanted(record):
                return  # opened again meanwhile
            failed = await self._withdraw(record)
            await self.gateway.reload()
            if failed is not None:
                raise failed
            self.store.set_active(record.client_id, False)
        log.info("closed %s", record.client_id)

    async def _withdraw(self, record: ClientRecord) -> GatewayError | None:
        """End the client's sessions and jobs and take it out of the gateway's files, the latter
        also when the former fails (the error is returned). The caller reloads the gateway."""
        files, failed = self.gateway.files, None
        try:
            await self.gateway.close_sessions(record.client_id)
            for job in await self.gateway.jobs(record.target):
                if job.get("owner") == record.client_id and job.get("state") not in (
                    "terminal",
                    "stopping",
                ):
                    await self.gateway.cancel_job(str(job.get("job_id")))
        except GatewayError as exc:
            failed = exc
        await asyncio.to_thread(revoke, files.config, files.tokens, record.client_id)
        return failed

    def _set_wanted(self, agent_id: str, target: str, wanted: bool) -> None:
        agent = self.services.graph.get_agent(agent_id)
        targets = [t for t in agent.bridge_targets if t != target]
        if wanted:
            targets.append(target)
        if sorted(targets) != sorted(agent.bridge_targets):
            self.services.graph.update_agent(agent_id, bridge_targets=sorted(targets))
            self._changed()

    # ------------------------------------------------------------------ terminal

    async def terminal_command(self, target: str) -> list[str]:
        """``ssh`` into the bridge's container for the user, through the port on this computer
        that the gateway keeps for the route; connects the route first when it can."""
        _, configs = await self._target_info()
        cfg = configs.get(target)
        if cfg is None:
            raise HTTPException(404, f"bridge target {target} is not configured")
        try:
            route = await self._route(target)
            if route.get("state") != "connected":
                if cfg.interactive_auth:
                    raise HTTPException(
                        409,
                        "This bridge needs your one-time code first: open it for a task and log "
                        "in there.",
                    )
                await self._connect(target)
                route = await self._route(target)
        except GatewayError as exc:
            raise HTTPException(409, f"Could not connect {target}: {exc.message}") from exc
        port = route.get("local_port")
        if not port or not cfg.client_key:
            raise HTTPException(
                409, "The gateway keeps no local port to a container of this bridge."
            )
        options = {
            # The gateway's own key for this container, and nothing of the user's SSH setup.
            "IdentitiesOnly": "yes",
            "IdentityAgent": "none",
            # The port is the gateway's, on this computer; behind it is its SSH connection. The
            # container gets a new host key whenever it is built again.
            "StrictHostKeyChecking": "no",
            "UserKnownHostsFile": "/dev/null",
            "LogLevel": "ERROR",
        }
        argv = ["ssh", "-F", "/dev/null", "-p", str(int(port))]
        argv += ["-i", str(Path(cfg.client_key).expanduser())]
        for key, value in options.items():
            argv += ["-o", f"{key}={value}"]
        return [*argv, f"{cfg.container_user}@127.0.0.1"]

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
        """The agent's compute MCP servers for a new session: one stdio server per bridge that is
        offered to it, open or not (the gateway refuses the closed ones). Never fails the session
        start: without a gateway, or in a container without the client kit, the agent simply
        starts without them."""
        self._sessions[agent.id] = set()
        if agent.runtime != "terok":
            return []
        _, configs = await self._target_info()
        offered = [b for b in self.offers().to_agent(agent.id) if b in configs]
        if not offered:
            return []
        try:
            _, task = await self.task_info(agent)
            container = _get(task, "container") if task else None
        except Exception:  # noqa: BLE001 - cannot tell: try as before
            container = None
        if container and await self.container_has_kit(container) is False:
            return []
        try:
            for target in agent.bridge_targets:
                if target in offered:
                    await self._ensure_client(agent, target, configs[target])
        except GatewayError as exc:  # the next refresh tries again
            log.warning("compute MCP servers for %s: %s", agent.id, exc)
        self._sessions[agent.id] = set(offered)
        url = container_url()
        way = {"COMPUTEMCP_GATEWAY": url} if url else {}
        return [
            {
                "name": f"compute-{target}",
                "command": mounts.LAUNCHER,
                "args": [],
                "env": {**way, "COMPUTEMCP_TOKEN": self.store.ensure(agent.id, target).token},
            }
            for target in offered
        ]

    async def instructions(self, agent: AgentNode) -> str | None:
        """What an agent must know about the bridges it sees but may not be able to use."""
        if agent.runtime != "terok":
            return None
        _, configs = await self._target_info()
        names = self.registry.names()
        lines = [
            f"- `compute-{b}`: {names.get(b, b)}"
            + (f" (image {configs[b].image})" if configs[b].image else "")
            for b in self.offers().to_agent(agent.id)
            if b in configs
        ]
        if not lines:
            return None
        return (
            "## Compute bridges\n\nThese MCP servers run commands on other machines:\n\n"
            + "\n".join(lines)
            + "\n\nOnly the user opens a bridge, for each task, and may close it at any time. "
            "While it is closed every call to its server fails: do not retry and do not look for "
            "a way around it. If you need it, ask the user to open it (`anet blocker`); it then "
            "works at once, without a restart."
        )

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

    # ------------------------------------------------------------------ lifecycle

    def forget(self, agent_id: str) -> None:
        self._tracks.pop(agent_id, None)
        self._locks.pop(agent_id, None)
        self._sessions.pop(agent_id, None)

    def task_stopped(self, agent_id: str) -> None:
        track = self._tracks.get(agent_id)
        if track:
            track.refreshed = 0.0

    async def poll_once(self) -> None:
        await self.reconcile()
        for agent in self.services.graph.agents():
            if agent.runtime != "terok" or agent.state not in LIVE_STATES:
                continue
            try:
                await self.refresh(agent.id)
            except Exception:
                log.exception("bridge refresh of %s failed", agent.id)


async def ssh_answers(port: int) -> bool:
    """Whether an SSH server answers at a local port."""
    writer = None
    try:
        async with asyncio.timeout(ANSWER_TIMEOUT_S):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            return (await reader.read(4)).startswith(b"SSH-")
    except (OSError, TimeoutError):
        return False
    finally:
        if writer is not None:
            writer.close()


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


def _closes(lost: list[tuple[AgentNode, str]], names: dict[str, str]) -> str:
    tasks = ", ".join(f"{names.get(bridge, bridge)} for {agent.name}" for agent, bridge in lost)
    return f"This closes {tasks}: their sessions and jobs there end."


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
