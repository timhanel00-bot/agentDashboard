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
import contextlib
import inspect
import json
import logging
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from agent_dashboard.bridge import (
    cluster,
    config_files,
    instructions,
    migrate,
    mounts,
    queues,
    runtime_search,
    slurm,
    ssh_config,
)
from agent_dashboard.bridge.clients import (
    PREFIX,
    ClientRecord,
    ClientStore,
    activate,
    restore,
    revoke,
    set_access,
)
from agent_dashboard.bridge.gateway import (
    DEFAULT_ENVIRONMENT,
    GatewayClient,
    GatewayError,
    GatewayFiles,
    TargetConfig,
    _load_merged,
    container_url,
    gateway_port,
)
from agent_dashboard.bridge.host_setup import HostSetup, RestartNeeded, SetupError, update_by_hand
from agent_dashboard.bridge.models import (
    AgentBridge,
    AllocationRequest,
    Bridge,
    BridgeTargets,
    ComputeTopology,
    ConfigProblem,
    ContainerLimits,
    EnvironmentChange,
    EnvironmentChanged,
    EnvironmentOptions,
    GatewayConfig,
    GatewayFile,
    GatewayFileEdit,
    GatewayFileResult,
    GatewayFileText,
    JobKind,
    JobKinds,
    JobKindsUpdate,
    JobWhy,
    NewEnvironment,
    NewTarget,
    OfferEntry,
    OpenTask,
    Partitions,
    ProjectBridgeResult,
    RuntimeSearch,
    ScopeBridge,
    ScopeBridges,
    ScopeLine,
    SessionLimits,
    SharedJobRequest,
    SharedJobResult,
    SlurmCheck,
    SlurmConfig,
    SlurmJob,
    SlurmPlan,
    SlurmPreview,
    SlurmSettings,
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
from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import LIVE_STATES, AgentNode
from agent_dashboard.domain.projects import Project
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphState
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.runtime.registry import UnknownRuntime
from agent_dashboard.services import Services

if TYPE_CHECKING:
    from agent_dashboard.bridge.folders import Folders
    from agent_dashboard.bridge.mandates import Mandates
    from agent_dashboard.bridge.requests import BridgeRequests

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
# Private Slurm jobs an agent's client may hold on a multi-job target, unless the machine's
# settings say otherwise (computeMCP's default as well).
JOB_LIMIT = 1
# How a connect error says that the host has no Apptainer (computeMCP's helper scripts).
NO_APPTAINER = "apptainer not found"
# The gateway plans and previews such a job; its helper on the cluster refuses to submit it.
# Jobs that ended are shown this long.
ENDED_SHOWN_S = 1800.0
# Where a new environment is offered when it copies its machine's offers.
LIKE_MACHINE = "like_machine"
# computeMCP's rule for target names, which environments (``<machine>.<env>``) are as well.
TARGET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
SPAWN_CAPABILITY = "bridges.spawn"
UPDATE_CONFIRM = (
    "This installs the computeMCP the dashboard is tested with and restarts the gateway. Every "
    "open bridge closes, and the containers it runs on Docker and Apptainer hosts stop; their "
    "files stay. Bridges with a one-time code need it again."
)


def server_name(unit: str) -> str:
    """The MCP server name agents see for a unit: no dot (tool names, Codex TOML)."""
    return "compute-" + unit.replace(".", "-")


def env_slug(name: str) -> str:
    """The short name of a new environment, made from its display name: ``[a-z0-9-]``, 1 to
    16 characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:16].strip("-")
    return slug or "env"


def _own_options(cfg: TargetConfig) -> EnvironmentOptions:
    """What the unit's own table sets. Not validated: the file may hold what the dashboard would
    not write."""
    own = cfg.own
    flags = {
        k: own[k] if isinstance(own.get(k), bool) else None for k in ("auto_connect", "sandbox")
    }
    place = own.get("build-location")
    return EnvironmentOptions.model_construct(
        cpus=cfg.cpus if "cpus" in own else None,
        memory=cfg.memory if "memory" in own else None,
        host_home=str(own["host-home"]) if own.get("host-home") else None,
        build_location="compute" if place in ("compute", "compute-node") else place and "login",
        **flags,
    )


def _file_text(entry: config_files.ConfigFile, view: config_files.View) -> GatewayFileText:
    return GatewayFileText(
        name=entry.name,
        path=str(entry.path),
        text=view.text,
        hash=view.hash,
        clients=len(view.blocks),
        hidden=len(view.hidden),
    )


def _problem(text: str, message: str) -> ConfigProblem:
    """A message of the gateway or its loader, at the line it is about where it says one."""
    own = re.search(rf"\[clients\.[\"']?{PREFIX}", message)
    if own and "unknown target" in message:
        message += (
            ". That is a task that was given this bridge: take it away from the task, or remove "
            "the machine in the Map, first"
        )
    return ConfigProblem(message=message, line=None if own else config_files.locate(text, message))


def _without_unit(kinds: JobKinds, unit: str) -> JobKindsUpdate:
    """The machine's job kinds when ``unit`` is gone: a kind only it runs goes with it."""
    left = []
    for kind in kinds.kinds:
        units = [u for u in kind.units if u != unit]
        if units:
            default = kind.default_unit if kind.default_unit in units else ""
            left.append(kind.model_copy(update={"units": units, "default_unit": default}))
    names = [k.name for k in left]
    return JobKindsUpdate(
        kinds=left,
        default=kinds.default if kinds.default in names else next(iter(names), ""),
        shared=kinds.shared if kinds.shared in names else "",
        max_jobs=kinds.max_jobs,
    )


def machine_of(cfg: TargetConfig) -> str:
    return cfg.environment_of or cfg.name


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


# Slurm's reasons that pass by themselves; any other one is shown with its own name.
WAITS = {
    "Resources": "All nodes it could run on are busy. Slurm starts it when one has room.",
    "Priority": "Other jobs of the partition come first.",
    "None": "Slurm has not looked at it yet.",
}

UPDATE_FIRST = (
    "The computeMCP gateway still has its configuration in the old format. Press Update "
    "computeMCP on the gateway card first."
)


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
        # Requests of agents holding bridges.spawn, and what they may do without asking each
        # time (set by the feature).
        self.requests: BridgeRequests
        self.mandates: Mandates
        # Folders of Slurm clusters agents ask for (set by the feature).
        self.folders: Folders
        # What the running gateway started with, once it was changed here: the settings that
        # differ from it wait for a restart.
        self._started_with: dict[str, Any] | None = None
        # Machine -> the last search for Apptainer on its host, the one running now, and the
        # machine's configuration after the last one: the same is not searched twice by itself.
        self._searches: dict[str, RuntimeSearch] = {}
        self._search_tasks: dict[str, asyncio.Task[RuntimeSearch]] = {}
        self._searched: dict[str, str] = {}
        self.search_host: Any = runtime_search.search
        self.read_cluster: Any = cluster.read
        self.real_path: Any = cluster.real_path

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
        routes: dict[str, dict[str, Any]] = {}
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
                # A gateway with the environments PR names the machine of every target (null
                # for a machine); 0.2.0 does not know the key. It is the capability check.
                info.environments = bool(routes) and all(
                    "environment_of" in route for route in routes.values()
                )
                info.limits = all("container_limits" in route for route in routes.values())
                if info.limits and not routes:
                    info.limits = await asyncio.to_thread(self.host.knows_limits)
                if not info.targets:
                    info.detail = f"No targets are configured in {files.config}."
        info.source = mounts.source_spec()
        old = routes and not (info.environments and info.limits)
        if info.available and (old or self.host.outdated()):
            info.can_update = await asyncio.to_thread(self.host.own_gateway)
        self._info = (time.monotonic(), info, configs)
        return info, configs

    def _configs(self) -> dict[str, TargetConfig]:
        """The configured targets as last read."""
        if self._info:
            return self._info[2]
        try:
            return self.gateway.files.targets()
        except (OSError, ValueError):
            return {}

    def machine_of_unit(self, unit: str) -> str:
        """The machine of a unit, also of one the gateway no longer has (``<machine>.<env>``)."""
        configs = self._configs()
        if unit in configs:
            return machine_of(configs[unit])
        head = unit.rpartition(".")[0]
        if not configs:
            return head or unit
        return head if head in configs and not configs[head].environment_of else unit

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
            limits = {}
            if target.limits is not None and target.runtime == "docker":
                limits = self._limit_values(target.limits)
            if limits:
                self._check_limits(await self.targets(refresh=True))
            try:
                files, values = self.gateway.files, target.model_dump()
                bridge = self.host.free_id(files, values)
                restarted = await asyncio.to_thread(
                    self.host.add_target, files, {**values, "name": bridge}
                )
                self.registry.rename(bridge, target.name)
                if limits:
                    await asyncio.to_thread(self.host.set_container, files, bridge, limits)
                if target.slurm:
                    try:
                        new = files.targets()[bridge]
                        settings = SlurmSettings(
                            jobs=True, storage=await self._full_storage(new, new.storage)
                        )
                        await asyncio.to_thread(self.host.set_slurm, files, bridge, settings)
                    except (HTTPException, SetupError):
                        # Never a cluster whose containers would run on its login host.
                        await asyncio.to_thread(self.host.remove_target, files, bridge)
                        self.registry.forget(bridge)
                        raise
                if restarted:
                    self._started_with = None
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
        if target.runtime == "apptainer":
            self._start_search(bridge)  # its answer comes later, whatever it is
        if target.scope is not None:
            await self.set_offer(bridge, target.scope, True, confirm=True)
        else:
            self._changed()
        return next(b for b in await self.bridges() if b.id == bridge)

    async def remove_bridge(self, bridge: str) -> None:
        """Close a unit for every task, then take it out of the gateway and the registry. An
        environment: its block leaves its machine's file and its container stops. A machine: the
        same for each of its environments, then the machine's file is set aside."""
        await self._known(bridge)
        async with self._host_lock:
            _, configs = await self._target_info(refresh=True)
            cfg = configs.get(bridge)
            machine = cfg.environment_of if cfg else None
            environments = (
                sorted(n for n, c in configs.items() if c.environment_of == bridge)
                if cfg is not None and machine is None
                else []
            )
            if machine:
                environments = [bridge]
            files = self.gateway.files
            try:
                async with self._config_lock:
                    # First the step that may refuse. One reload for all: the gateway rejects a
                    # configuration with clients of a target that is gone.
                    if machine:
                        await asyncio.to_thread(self._drop_environment, machine, bridge)
                    elif cfg is not None:
                        await asyncio.to_thread(self.host.remove_target, files, bridge)
                    for unit in environments if machine else [*environments, bridge]:
                        # Stopping a unit of a Slurm machine would close the login of them all.
                        await self._take_out(
                            unit, stop=unit in environments and not configs[unit].multijob
                        )
                    if machine and cfg is not None and cfg.multijob:
                        await asyncio.to_thread(
                            set_access, files.config, self._machine_access(machine)
                        )
                    if cfg is not None:
                        await self.gateway.reload()
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Removing '{bridge}': {exc}") from exc
            except GatewayError as exc:
                raise HTTPException(
                    409, f"'{bridge}' is removed, but the gateway did not reload: {exc.message}"
                ) from exc
            await self.targets(refresh=True)
        self.mandates.removed(bridge)
        self._changed()
        await self._refresh_shown()

    def _drop_environment(self, machine: str, unit: str) -> None:
        """Take an environment out of its machine's file; on a Slurm machine out of its job kinds
        first, and a kind only this environment runs goes with it."""
        files, slug = self.gateway.files, unit[len(machine) + 1 :]
        configs = files.targets()
        old = None
        if configs[machine].multijob:
            now = self._read_kinds(configs[machine], configs)
            if not now.editable:
                raise SetupError(now.reason)
            if any(unit in k.units for k in now.kinds):
                old = self.host.set_job_kinds(files, machine, _without_unit(now, unit))
            if slug not in (self.host.slurm_table(files, machine).get("environments") or {}):
                return
        try:
            self.host.remove_environment(files, machine, slug)
        except SetupError:
            if old is not None:
                self.host.restore_environments(files, machine, old)
            raise

    async def _take_out(self, unit: str, stop: bool) -> None:
        """Close ``unit`` for every task, withdraw its clients, stop its container (``stop``,
        best effort) and forget it. The caller holds the config lock and reloads."""
        for agent in self.services.graph.agents():
            self._set_wanted(agent.id, unit, False)
        for record in self.store.of_target(unit):
            if record.active:
                await self._withdraw(record)
            self.store.drop(record.client_id)
        if stop:
            try:
                await self.gateway.stop(unit)
            except GatewayError as exc:
                log.warning("stopping the container of %s failed: %s", unit, exc)
        self.registry.forget(unit)
        self._searches.pop(unit, None)
        self._searched.pop(unit, None)
        self._answers.pop(unit, None)
        for servers in self._sessions.values():
            servers.discard(unit)

    # ------------------------------------------------------------------ environments

    def _check_environments(self, info: BridgeTargets) -> None:
        """Every write of an environment needs a gateway that loads them: 0.2.0 would refuse
        the whole configuration at its next reload or restart."""
        if not info.available:
            raise HTTPException(409, {"message": info.detail, "status": "not_installed"})
        if not info.environments:
            raise HTTPException(
                409,
                {
                    "message": "The computeMCP gateway on this computer does not know "
                    "environments yet. Update it first.",
                    "needs_update": True,
                },
            )

    def _own_file(self, machine: str) -> bool:
        try:
            self.host.environment_file(self.gateway.files, machine)
        except SetupError:
            return False
        return True

    def _check_limits(self, info: BridgeTargets) -> None:
        """Every write of ``cpus`` or ``memory`` needs a gateway that loads them: an older one
        would refuse the whole configuration."""
        if not info.available:
            raise HTTPException(409, {"message": info.detail, "status": "not_installed"})
        if not info.limits:
            raise HTTPException(
                409,
                {
                    "message": "The computeMCP gateway on this computer cannot set the CPUs and "
                    "memory of a container yet. Update it first.",
                    "needs_update": True,
                },
            )

    @staticmethod
    def _limit_values(body: ContainerLimits, unset: bool = False) -> dict[str, Any]:
        """The limits as the file has them; with ``unset`` a null that was sent removes one."""
        values = {"cpus": body.cpus, "memory": body.memory}
        return {
            k: v
            for k, v in values.items()
            if v is not None or (unset and k in body.model_fields_set)
        }

    def _environment_values(
        self, info: BridgeTargets, cfg: TargetConfig, body: Any, change: bool = False
    ) -> dict[str, Any]:
        values: dict[str, Any] = {}
        if cfg.multijob and any(
            (body.idle_stop, body.host_home, body.auto_connect, body.cpus, body.memory)
        ):
            raise HTTPException(
                409,
                "The containers of a Slurm machine run only as long as their job, with the size "
                "of its job kind: an idle stop, a home folder, limits and connecting by itself "
                "do not apply.",
            )
        if body.image is not None:
            values["image"] = ("docker://" if cfg.runtime == "apptainer" else "") + body.image
        if body.gpus is not None:
            values["gpus"] = list(body.gpus)
        # A Slurm machine's environment has no idle stop; computeMCP refuses the key there.
        if not cfg.multijob and (body.idle_stop or (change and body.idle_stop is not None)):
            values["idle_stop"] = body.idle_stop
        limits = self._limit_values(body, unset=change)
        if any(v is not None for v in limits.values()):
            self._check_limits(info)
            if cfg.runtime != "docker":
                raise HTTPException(
                    409,
                    f"CPUs and memory can be limited for Docker containers only, and {cfg.name} "
                    f"runs {cfg.runtime or 'no container'}.",
                )
        values |= limits
        more = {
            "host-home": body.host_home or None,
            "auto_connect": body.auto_connect,
            "sandbox": body.sandbox,
            "build-location": body.build_location,
        }
        for key, value in more.items():
            if value is not None or (change and key.replace("-", "_") in body.model_fields_set):
                values[key] = value
        return values

    async def add_environment(self, machine: str, body: NewEnvironment) -> Bridge:
        """A further container on ``machine``, behind its login, offered as ``body.offer``
        says. Refused without a gateway that knows environments."""
        if body.offer not in (None, LIKE_MACHINE):
            self._check_scope(str(body.offer))
        slug = env_slug(body.name)
        if slug == DEFAULT_ENVIRONMENT:
            raise HTTPException(409, f"'{slug}' is the machine's own container. Choose another.")
        unit = f"{machine}.{slug}"
        files = self.gateway.files
        async with self._host_lock, self._config_lock:
            info, configs = await self._target_info(refresh=True)
            self._check_environments(info)
            cfg = configs.get(machine)
            if cfg is None:
                raise HTTPException(404, f"there is no machine {machine}")
            if cfg.environment_of:
                raise HTTPException(
                    409, f"{machine} is an environment of {cfg.environment_of}, not a machine."
                )
            if not cfg.can_have_environments or not self._own_file(machine):
                raise HTTPException(
                    409,
                    f"{machine} cannot get environments from the dashboard: that needs a file of "
                    f"its own under systems/ with [container] and [bundle]. Add them by hand.",
                )
            if unit in configs:
                raise HTTPException(409, f"{machine} already has an environment '{slug}'.")
            taken = {server_name(n): n for n in configs}
            if server_name(unit) in taken:
                raise HTTPException(
                    409,
                    f"'{slug}' would give agents the same server name as {taken[server_name(unit)]}"
                    f" ({server_name(unit)}). Choose another name.",
                )
            if not TARGET_NAME.fullmatch(unit):
                raise HTTPException(409, f"'{unit}' is too long for a computeMCP target name.")
            values = self._environment_values(info, cfg, body)
            try:
                old = await asyncio.to_thread(
                    self.host.add_environment, files, machine, slug, values
                )
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Adding '{body.name}': {exc}") from exc
            await self._reload_or_restore(machine, old, f"Adding '{body.name}'")
            await self.targets(refresh=True)
            # Offers or a name a removed unit of that id left behind do not carry over.
            self.registry.forget(unit)
            self.registry.rename(unit, body.name)
        if body.offer == LIKE_MACHINE:
            offers = self.offers()
            own = dict(offers.entries.get(machine, {}))
            for scope in sorted(own, key=lambda s: len(offers.chain(s))):
                offers.set(unit, scope, own[scope])
            self.registry.save(offers)
            self._changed()
            await self.give_client()
            self.mandates.soon()
        elif body.offer is not None:
            await self.set_offer(unit, body.offer, True, confirm=True)
        else:
            self._changed()
        return await self._unit(unit)

    async def change_environment(self, unit: str, body: EnvironmentChange) -> EnvironmentChanged:
        """New image, GPUs or idle stop of an environment the dashboard may edit."""
        files = self.gateway.files
        async with self._host_lock, self._config_lock:
            info, configs = await self._target_info(refresh=True)
            self._check_environments(info)
            cfg = configs.get(unit)
            if cfg is None:
                raise HTTPException(404, f"there is no environment {unit}")
            machine = cfg.environment_of
            if machine is None or not self._own_file(machine):
                raise HTTPException(409, f"{unit} is not an environment the dashboard can change.")
            values = self._environment_values(info, cfg, body, change=True)
            if values:
                slug = unit[len(machine) + 1 :]
                try:
                    old = await asyncio.to_thread(
                        self.host.update_environment, files, machine, slug, values
                    )
                except (SetupError, OSError) as exc:
                    raise HTTPException(409, f"Changing '{unit}': {exc}") from exc
                await self._reload_or_restore(machine, old, f"Changing '{unit}'")
            _, configs = await self._target_info(refresh=True)
        notes = []
        new = configs.get(unit)
        if new is not None and new.image != cfg.image:
            notes.append(
                "The new image takes effect after the old container was removed on the host "
                f"({cfg.host or machine})."
            )
        if new is not None:
            notes.append(self._limits_note({unit: cfg}, configs))
        self._changed()
        return EnvironmentChanged(unit=await self._unit(unit), note=" ".join(n for n in notes if n))

    async def set_limits(self, machine: str, body: ContainerLimits) -> EnvironmentChanged:
        """CPUs and memory of a machine's default container. Its environments without limits of
        their own get the same."""
        files = self.gateway.files
        async with self._host_lock, self._config_lock:
            info, before = await self._target_info(refresh=True)
            self._check_limits(info)
            cfg = before.get(machine)
            if cfg is None or cfg.environment_of:
                raise HTTPException(404, f"there is no machine {machine}")
            if cfg.runtime != "docker":
                raise HTTPException(
                    409, "CPUs and memory can be limited for Docker containers only."
                )
            what = f"Changing '{machine}'"
            try:
                old = await asyncio.to_thread(
                    self.host.set_container, files, machine, self._limit_values(body, unset=True)
                )
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"{what}: {exc}") from exc
            await self._reload_or_restore(machine, old, what)
            _, after = await self._target_info(refresh=True)
        units = {n: c for n, c in before.items() if machine_of(c) == machine}
        note = self._limits_note(units, after)
        self._changed()
        return EnvironmentChanged(unit=await self._unit(machine), note=note)

    def _limits_note(self, before: dict[str, TargetConfig], after: dict[str, TargetConfig]) -> str:
        """Which running containers keep their old limits for now."""
        names = self.registry.names()
        waiting = [
            names.get(n, n)
            for n, old in before.items()
            if n in after
            and (after[n].cpus, after[n].memory) != (old.cpus, old.memory)
            and self._connected(n)
        ]
        if not waiting:
            return ""
        return (
            f"{', '.join(sorted(waiting))} {'keeps' if len(waiting) == 1 else 'keep'} the old "
            "limits until the next start: stop it and connect again. Its files and installed "
            "software stay."
        )

    async def _reload_or_restore(self, machine: str, old: str, what: str) -> None:
        """Reload the gateway after an edit of the machine's file; when the gateway refuses the
        new configuration the file gets its old text back."""
        try:
            await self.gateway.reload()
        except GatewayError as exc:
            files = self.gateway.files
            await asyncio.to_thread(self.host.restore_environments, files, machine, old)
            try:
                await self.gateway.reload()
            except GatewayError:
                pass
            raise HTTPException(
                409, f"{what}: the gateway did not take it ({exc.message}); nothing was changed."
            ) from exc

    async def _unit(self, unit: str) -> Bridge:
        return next(b for b in await self.bridges() if b.id == unit)

    async def connect_unit(self, unit: str, factor: str | None) -> Bridge:
        """One connection attempt of a unit, from the Compute view. The factor goes to the
        gateway for this one login and is not kept anywhere."""
        _, configs = await self._target_info()
        if unit not in configs:
            raise HTTPException(404, f"bridge target {unit} is not configured")
        name = self.registry.names().get(unit, unit)
        try:
            await self._route(unit, max_age_s=0)
            if not factor and self._needs_factor(unit, configs):
                raise HTTPException(
                    409, f"{name} needs your second factor (one-time code) to log in."
                )
            await self._connect(unit, factor)
        except GatewayError as exc:
            raise HTTPException(409, f"Could not connect {name}: {exc.message}") from exc
        finally:
            self._changed()
        with contextlib.suppress(GatewayError):
            await self._route(unit)  # what the connect made of it
        return await self._unit(unit)

    async def stop_unit(self, unit: str, confirm: bool) -> Bridge:
        """Stop a unit's container. Its files stay; the next connect starts it again."""
        _, configs = await self._target_info()
        if unit not in configs:
            raise HTTPException(404, f"bridge target {unit} is not configured")
        name = self.registry.names().get(unit, unit)
        if not confirm:
            hit = {unit}
            if configs[unit].multijob:
                name = self.registry.names().get(machine_of(configs[unit]), name)
                hit = {n for n, c in configs.items() if machine_of(c) == machine_of(configs[unit])}
            users = sorted(
                a.name for a in self.services.graph.agents() if hit & {*a.bridge_targets}
            )
            text = (
                f"This closes the login of {name}, which all of its environments share, and ends "
                "what runs through it now. Its Slurm jobs go on; the next login finds them again."
                if configs[unit].multijob
                else f"This stops the container of {name}; its files stay."
            )
            if users:
                text += (
                    f" It is open for {', '.join(users)}: commands running there end, and the "
                    "bridge closes for them."
                )
            raise HTTPException(409, {"message": text, "needs_confirm": True})
        try:
            await self.gateway.stop(unit)
        except GatewayError as exc:
            raise HTTPException(409, f"Could not stop {name}: {exc.message}") from exc
        finally:
            self._routes_at = 0.0
            self._changed()
        return await self._unit(unit)

    # ------------------------------------------------------------------ Slurm

    def _job_limit(self, cfg: TargetConfig, agent_id: str | None = None) -> int:
        """Private jobs of a task (``agent_id``: of this one) on a unit. Access that comes from
        managing the machine is there to look, so it submits none."""
        if agent_id and self.offers().by_mandate(cfg.name, agent_id):
            return 0
        return int(self.registry.job_limits().get(machine_of(cfg), JOB_LIMIT))

    def _machine(self, machine: str, configs: dict[str, TargetConfig]) -> TargetConfig:
        cfg = configs.get(machine)
        if cfg is None:
            raise HTTPException(404, f"there is no machine {machine}")
        if cfg.environment_of:
            raise HTTPException(
                409,
                f"{machine} is an environment of {cfg.environment_of}: its Slurm settings are "
                "its machine's.",
            )
        return cfg

    async def slurm_config(self, machine: str) -> SlurmConfig:
        """Where the machine's containers run and its Slurm settings, with what must be true
        before jobs work."""
        info, configs = await self._target_info()
        cfg = self._machine(machine, configs)
        files = self.gateway.files
        limit = self._job_limit(cfg)
        reason, path = "", files.directory / "systems" / f"{machine}.toml"
        try:
            raw = await asyncio.to_thread(self.host.slurm_table, files, machine)
        except SetupError:
            reason = (
                f"{machine} is not a file of its own under systems/; change its Slurm settings "
                f"in {files.config} by hand (docs/examples/computemcp/systems/rosi.toml shows "
                "them)."
            )
            path = files.config
            try:
                raw = (await asyncio.to_thread(_load_merged, files.config))["targets"][machine]
            except (OSError, ValueError, KeyError):
                raw = {}
        if not reason and not cfg.can_have_environments:
            reason = (
                f"{machine} has no [container] and [bundle]: the gateway cannot run its "
                "containers in Slurm jobs."
            )
        try:
            settings = slurm.read(raw, limit)
        except slurm.SlurmEditError as exc:
            settings, reason = SlurmSettings(job_limit=limit), reason or f"{path}: {exc}"
        return SlurmConfig(
            machine=machine,
            settings=settings,
            editable=not reason,
            reason=reason,
            file=str(path),
            checks=await self._slurm_checks(info, cfg, raw, settings),
        )

    async def _slurm_checks(
        self, info: BridgeTargets, cfg: TargetConfig, raw: dict[str, Any], s: SlurmSettings
    ) -> list[SlurmCheck]:
        checks = []
        version = tuple(int(p) for p in re.findall(r"\d+", info.version or "")[:3])
        checks.append(
            SlurmCheck(
                id="gateway",
                label="The gateway runs multi-job Slurm targets",
                state="ok" if info.available and version >= (0, 2, 0) else "missing",
                detail=f"computeMCP {info.version}"
                if info.available
                else "The gateway does not answer.",
            )
        )
        checks.append(
            SlurmCheck(
                id="bundle",
                label="The gateway deploys its helper (bundle)",
                state="ok" if isinstance(raw.get("bundle"), dict) else "missing",
                detail="It submits the jobs and starts the containers on the compute nodes."
                if isinstance(raw.get("bundle"), dict)
                else "The machine needs a [bundle] table.",
            )
        )
        if cfg.multijob:
            kinds = self._read_kinds(cfg, self._configs()).kinds
            checks.append(
                SlurmCheck(
                    id="kinds",
                    label="The machine has a job kind",
                    state="ok" if kinds else "missing",
                    detail=", ".join(k.name for k in kinds)
                    or "Nothing can run yet: drag a job kind from the shelf onto an environment.",
                )
            )
        deploy = s.bundle.deploy_dir or (f"{cfg.storage.rstrip('/')}/bundle" if cfg.storage else "")
        checks.append(
            SlurmCheck(
                id="deploy",
                label="The deploy directory is on storage the login and compute nodes share",
                state="unknown" if deploy else "missing",
                detail=f"{deploy}: cannot be checked from here."
                if deploy
                else "Set a deploy directory or the container's storage root.",
            )
        )
        if cfg.interactive_auth:
            checks.append(
                SlurmCheck(
                    id="factor",
                    label="The login asks for a one-time code",
                    state="info",
                    detail="Open the login with it (Open login only, or Start shared job). Jobs "
                    "keep running when the login drops; the next login finds them again.",
                )
            )
        checks.append(
            SlurmCheck(
                id="runtime",
                label="The compute nodes have the container runtime",
                state="unknown" if cfg.runtime == "apptainer" else "info",
                detail="Apptainer: cannot be checked from here; a setup line can put it on "
                "the PATH or load its module."
                if cfg.runtime == "apptainer"
                else f"{cfg.runtime or 'No runtime'}: clusters usually offer Apptainer, rarely "
                "Docker on compute nodes.",
            )
        )
        login = self._login(cfg.name, self._configs()) if info.available else ""
        checks.append(
            SlurmCheck(
                id="login",
                label="Logged in",
                state="ok" if login == "connected" else "info",
                detail="The login is open."
                if login == "connected"
                else "Not now. Opening a unit or starting its shared job logs in.",
            )
        )
        return checks

    async def set_slurm(
        self, machine: str, settings: SlurmSettings, confirm: bool = False
    ) -> SlurmConfig:
        """Write the settings into the machine's own file, reload the gateway (or put the file
        back when it refuses), and give every task's client the new private job limit. Moving
        the containers between the login host and Slurm jobs closes the machine first."""
        files = self.gateway.files
        async with self._host_lock, self._config_lock:
            info, configs = await self._target_info(refresh=True)
            if not info.available:
                raise HTTPException(409, {"message": info.detail, "status": "not_installed"})
            cfg = self._machine(machine, configs)
            name = self.registry.names().get(machine, machine)
            what = f"Saving the settings of {name}"
            if settings.jobs:
                storage = settings.storage or cfg.storage
                settings = settings.model_copy(
                    update={"storage": await self._full_storage(cfg, storage)}
                )
            if settings.jobs != cfg.multijob:
                units = [n for n, c in configs.items() if machine_of(c) == machine]
                connected = [n for n in units if self._connected(n)]
                if not confirm:
                    await self._confirm_move(cfg, name, units, connected, settings.jobs)
                # The gateway keeps a connected route across a reload, and a route of the one
                # kind does not work for the other: it goes while the old settings still hold.
                for unit in connected:
                    try:
                        await self.gateway.stop(unit)
                    except GatewayError as exc:
                        raise HTTPException(
                            409,
                            f"{what}: {unit} could not be closed ({exc.message}); nothing was "
                            "changed.",
                        ) from exc
            limit = self.registry.job_limits().get(machine)
            self.registry.set_job_limit(machine, settings.job_limit)
            try:
                await self._save_machine(
                    machine, what, lambda: self.host.set_slurm(files, machine, settings)
                )
            except HTTPException:
                self.registry.set_job_limit(machine, 1 if limit is None else limit)
                raise
        self._changed()
        return await self.slurm_config(machine)

    async def _full_storage(self, cfg: TargetConfig, storage: str) -> str:
        """A Slurm machine's storage folder with its full path: computeMCP takes no ``$HOME``
        there and refuses a path through a link, and only the machine knows both."""
        if not storage:
            return storage
        if storage.startswith("/"):
            return await self.real_path(self.gateway.files, cfg, storage) or storage
        home = (await self.read_cluster(self.gateway.files, cfg)).home
        if not home:
            raise HTTPException(
                409,
                {
                    "message": f"Slurm needs the full path of the storage folder instead of "
                    f"'{storage}', and the dashboard could not ask the machine for it. Type it, "
                    "for example /home/<you>/computemcp.",
                    "field": "storage",
                },
            )
        return home + storage.removeprefix("$HOME").removeprefix("~")

    async def _save_machine(self, machine: str, what: str, write: Callable[[], str]) -> None:
        """Change the machine's own file with ``write`` (which returns its old text), give every
        task's client the access that goes with it, and reload the gateway. Both files get their
        old text back when the gateway refuses the result. The caller holds the config lock."""
        if await asyncio.to_thread(self._old_format):
            raise HTTPException(409, UPDATE_FIRST)
        files = self.gateway.files
        try:
            old = await asyncio.to_thread(write)
        except (SetupError, OSError) as exc:
            raise HTTPException(409, f"{what}: {exc}") from exc
        old_config: str | None = None
        try:
            access = await asyncio.to_thread(self._machine_access, machine)
            old_config = await asyncio.to_thread(set_access, files.config, access)
            await self.gateway.reload()
        except (GatewayError, OSError, ValueError) as exc:
            await asyncio.to_thread(self.host.restore_environments, files, machine, old)
            if old_config is not None:
                await asyncio.to_thread(restore, files.config, old_config)
            why = f"{files.config} could not be changed ({exc})"
            if isinstance(exc, GatewayError):
                with contextlib.suppress(GatewayError):
                    await self.gateway.reload()
                why = f"the gateway did not take it ({exc.message})"
            raise HTTPException(409, f"{what}: {why}; nothing was changed.") from exc
        await self._target_info(refresh=True)

    def _old_format(self) -> bool:
        """Whether the gateway's files are from before ``config-version = 2``: nothing in the new
        format may be written into them, the gateway that runs would refuse it."""
        try:
            return migrate.needed(self.gateway.files)
        except (OSError, ValueError):
            return False  # what reads or writes them next says what is wrong

    async def refresh_access(self, machine: str) -> None:
        """Give every task's client on the machine what it may use now."""
        files = self.gateway.files
        if await asyncio.to_thread(self._old_format):
            return  # the update gives them their access in the new format
        try:
            access = await asyncio.to_thread(self._machine_access, machine)
            if await asyncio.to_thread(set_access, files.config, access) is not None:
                await self.gateway.reload()
        except (GatewayError, OSError, ValueError) as exc:
            raise HTTPException(
                409, f"The gateway did not take the tasks' new access to {machine}: {exc}"
            ) from exc

    def _machine_access(self, machine: str) -> dict[str, dict[str, Any]]:
        """What every task's client may use on the machine, as its files are now."""
        configs = self.gateway.files.targets()
        kinds = self._read_kinds(configs[machine], configs)
        return {
            record.client_id: self._access(cfg, record.agent, kinds)
            for unit, cfg in configs.items()
            if machine_of(cfg) == machine
            for record in self.store.of_target(unit)
        }

    def _connected(self, unit: str) -> bool:
        return self._routes.get(unit, {}).get("state") in ("connected", "connecting")

    async def _confirm_move(
        self,
        cfg: TargetConfig,
        name: str,
        units: list[str],
        connected: list[str],
        to_jobs: bool,
    ) -> None:
        """409 with ``needs_confirm`` when moving the containers ends or hides something."""
        jobs = 0
        if not to_jobs:
            for unit in units:
                try:
                    found = await self.gateway.jobs(unit)
                except GatewayError:
                    continue
                jobs += sum(j.get("state") != "terminal" for j in found)
        text = []
        if to_jobs and cfg.home:
            text.append(
                f"Jobs get new home folders below {cfg.storage.rstrip('/')}-homes, one per "
                f"environment and job kind. What tasks left in {cfg.home} stays there, but jobs "
                "do not see it."
            )
        if not connected and not jobs and not text:
            return
        if connected:
            end = "stops its containers" if to_jobs else "closes its login"
            text.append(f"This {end}; files stay. Connect again afterwards.")
            users = sorted(
                a.name for a in self.services.graph.agents() if {*connected} & {*a.bridge_targets}
            )
            if users:
                text.append(
                    f"{name} is open for {', '.join(users)}: commands running there end, and it "
                    "closes for them."
                )
        if jobs:
            text.append(
                f"{jobs} Slurm job{'s' if jobs > 1 else ''} of it go{'' if jobs > 1 else 'es'} on "
                "in Slurm and cannot be cancelled from here any more; cancel what you do not "
                "need first."
            )
        raise HTTPException(409, {"message": " ".join(text), "needs_confirm": True})

    # ------------------------------------------------------------------ job kinds

    async def job_kinds(self, machine: str) -> JobKinds:
        """The machine's job kinds and which of its units run which."""
        _, configs = await self._target_info()
        cfg = self._machine(machine, configs)
        return await asyncio.to_thread(self._read_kinds, cfg, configs)

    def _read_kinds(self, cfg: TargetConfig, configs: dict[str, TargetConfig]) -> JobKinds:
        files, machine = self.gateway.files, cfg.name
        units = [n for n, c in configs.items() if machine_of(c) == machine]
        name = self.registry.names().get(machine, machine)
        try:
            merged = _load_merged(files.config)
        except (OSError, ValueError):
            merged = {}
        reason = ""
        try:
            raw = self.host.slurm_table(files, machine)
        except SetupError:
            raw = (merged.get("targets") or {}).get(machine) or {}
            reason = (
                f"{name} is not a file of its own under systems/; its job kinds are set in "
                f"{files.config} by hand."
            )
        if not reason and not cfg.multijob:
            reason = f"{name} runs its containers on the login host, not in Slurm jobs."
        kinds: list[JobKind] = []
        if cfg.multijob:
            try:
                kinds = queues.read(machine, raw, self.registry.kind_limits().get(machine, {}))
            except queues.JobKindError as exc:
                reason = reason or str(exc)
        table = raw.get("slurm") if isinstance(raw.get("slurm"), dict) else {}
        names = [k.name for k in kinds]
        default, shared = (str(table.get(k) or "") for k in ("default-queue", "shared-queue"))
        return JobKinds(
            machine=machine,
            kinds=kinds,
            default=default if default in names else next(iter(names), ""),
            shared=shared if shared in names else "",
            max_jobs=queues.max_jobs(merged, slurm.pool_name(raw, machine)),
            editable=not reason,
            reason=reason,
            units=units,
        )

    async def set_job_kinds(self, machine: str, body: JobKindsUpdate) -> JobKinds:
        """Write the machine's job kinds into its own file and, in ``config.toml``, which client
        may submit which kind; then reload the gateway."""
        files = self.gateway.files
        async with self._host_lock, self._config_lock:
            info, configs = await self._target_info(refresh=True)
            if not info.available:
                raise HTTPException(409, {"message": info.detail, "status": "not_installed"})
            self._machine(machine, configs)
            self._multijob(machine, configs)
            name = self.registry.names().get(machine, machine)
            units = [n for n, c in configs.items() if machine_of(c) == machine]
            for kind in body.kinds:
                if stray := [u for u in kind.units if u not in units]:
                    raise HTTPException(409, f"{stray[0]} is not an environment of {name}.")
            limits = self.registry.kind_limits().get(machine, {})
            self.registry.set_kind_limits(
                machine, {k.name: k.job_limit for k in body.kinds if k.job_limit is not None}
            )
            try:
                await self._save_machine(
                    machine,
                    f"Saving the job kinds of {name}",
                    lambda: self.host.set_job_kinds(files, machine, body),
                )
            except HTTPException:
                self.registry.set_kind_limits(machine, limits)
                raise
        self._changed()
        return await self.job_kinds(machine)

    def _access(self, cfg: TargetConfig, agent_id: str, kinds: JobKinds) -> dict[str, Any]:
        """A task's access to one unit (computeMCP's ``clients.<id>.access``): the unit's target,
        and on a Slurm machine its job limit, the kinds placed on the unit and the shared job
        where it runs in this unit."""
        if not cfg.multijob:
            return {cfg.gateway_target: {}}
        limit, granted, shared = self._job_limit(cfg, agent_id), {}, False
        for kind in kinds.kinds:
            if cfg.name not in kind.units:
                continue
            entry: dict[str, Any] = {"environments": [cfg.environment]}
            if kind.job_limit is not None:
                entry["max-jobs"] = kind.job_limit
            if kind.name == kinds.shared and kind.default_unit == cfg.name:
                entry["shared-use"] = True
                shared = bool(limit) and kind.job_limit != 0
            granted[kind.name] = entry
        tree: dict[str, Any] = {"max-jobs": limit}
        if shared:
            tree["shared-create"] = True
        if granted:
            tree["queues"] = granted
        return {cfg.gateway_target: tree}

    async def partitions(self, machine: str) -> Partitions:
        """The cluster's partitions, asked on its login host over SSH."""
        _, configs = await self._target_info()
        result = await self.read_cluster(self.gateway.files, self._machine(machine, configs))
        kinds = (await self.job_kinds(machine)).kinds
        for row in result.partitions:
            row.kinds = [k.name for k in kinds if k.partition == row.name]
        return result

    def _multijob(self, unit: str, configs: dict[str, TargetConfig]) -> TargetConfig:
        cfg = configs.get(unit)
        if cfg is None:
            raise HTTPException(404, f"bridge target {unit} is not configured")
        if not cfg.multijob:
            raise HTTPException(
                409,
                f"{self.registry.names().get(unit, unit)} runs its container on the login host, "
                "not in Slurm jobs.",
            )
        return cfg

    async def preview(self, unit: str, request: AllocationRequest) -> SlurmPreview:
        """What sbatch and srun receive for ``request``: the gateway renders it from the saved
        settings without logging in. A refusal names the request field it is about."""
        _, configs = await self._target_info()
        self._multijob(unit, configs)
        result = await self._preview(unit, request)
        planned = result.get("planned") or {}
        shared = result.get("shared_reuse")
        return SlurmPreview(
            unit=unit,
            plan=SlurmPlan.model_validate(
                {k: v for k, v in (planned.get("plan") or {}).items() if v is not None}
            ),
            sbatch=[str(a) for a in result.get("sbatch_args") or []],
            srun=[str(a) for a in result.get("srun_args") or []],
            connected=bool(result.get("connected")),
            shared_reuse=str(shared) if shared else None,
            settings_conflict=bool(result.get("settings_conflict")),
            quota_available=result.get("quota_available"),
            warning=str(result.get("warning") or ""),
        )

    async def _preview(self, unit: str, request: AllocationRequest) -> dict[str, Any]:
        try:
            return await self.gateway.preview(unit, request.overrides(), request.job_kind)
        except GatewayError as exc:
            if exc.status == 0:
                raise HTTPException(409, exc.message) from exc
            raise HTTPException(
                409, {"message": exc.message, "field": refused_field(exc.message)}
            ) from exc

    async def open_login(self, unit: str, factor: str | None) -> Bridge:
        """Log in to a multi-job unit's machine without starting a job."""
        _, configs = await self._target_info()
        self._multijob(unit, configs)
        name = self.registry.names().get(unit, unit)
        try:
            await self._route(unit, max_age_s=0)
            if not factor and self._needs_factor(unit, configs):
                raise HTTPException(
                    409, f"{name} needs your second factor (one-time code) to log in."
                )
            await self.gateway.connect(unit, factor)
        except GatewayError as exc:
            raise HTTPException(409, f"Could not log in to {name}: {exc.message}") from exc
        finally:
            self._routes_at = 0.0
            self._changed()
        return await self._unit(unit)

    async def start_shared(self, unit: str, body: SharedJobRequest) -> SharedJobResult:
        """Start the shared job of the unit's machine (or find the one that runs): one job of the
        machine's shared kind, which every task that has the unit open can use."""
        _, configs = await self._target_info()
        cfg = self._multijob(unit, configs)
        name = self.registry.names().get(unit, unit)
        kinds = await asyncio.to_thread(self._read_kinds, configs[machine_of(cfg)], configs)
        if not any(k.name == kinds.shared and k.default_unit == unit for k in kinds.kinds):
            raise HTTPException(
                409,
                f'The shared job of this machine does not run in {name}. Tick "The shared job '
                'runs as this kind" on a job kind and choose this environment for it, or let '
                "tasks submit their own jobs.",
            )
        # The gateway refuses a request before it logs in: ask first.
        await self._preview(unit, AllocationRequest(job_kind=kinds.shared))
        try:
            route = await self._route(unit, max_age_s=0)
            if not body.factor and self._needs_factor(unit, configs):
                raise HTTPException(
                    409, f"{name} needs your second factor (one-time code) to log in."
                )
            if route.get("state") != "connected":
                await self.gateway.connect(unit, body.factor)
            result = await self._with_apptainer(
                unit, lambda: self.gateway.shared(unit), body.factor
            )
        except GatewayError as exc:
            raise HTTPException(
                409, f"Could not start the shared job of {name}: {exc.message}"
            ) from exc
        finally:
            self._routes_at = 0.0
            self._changed()
        job = result.get("job")
        note = ""
        if result.get("settings_conflict"):
            note = (
                "A shared job with other settings runs already; it is kept. Cancel it first to "
                "start one with these."
            )
        owners = self._owners()
        return SharedJobResult(
            job=_job(job, unit, owners) if isinstance(job, dict) else None, note=note
        )

    async def job_why(self, job_id: str) -> JobWhy:
        """Why a job waits or never started: Slurm's reason, or what the dashboard finds on the
        login host when the gateway only says that preparing it failed."""
        try:
            job = await self.gateway.job(job_id)
        except GatewayError as exc:
            raise HTTPException(409, f"The gateway does not answer: {exc.message}") from exc
        if job is None:
            raise HTTPException(404, "The gateway does not know this job any more.")
        _, configs = await self._target_info()
        machine = configs.get(str(job.get("target") or ""))
        ended = str(job.get("terminal_reason") or "")
        if job.get("state") == "terminal":
            if ended.endswith("prepare_failed") and machine is not None:
                return await self._why_unprepared(machine)
            return JobWhy()
        if job.get("state") != "pending":
            return JobWhy()
        try:
            said = await self.gateway.diagnose(job_id)
        except GatewayError as exc:
            return JobWhy(text=f"Slurm could not be asked why it waits: {exc.message}")
        if said.get("unavailable"):
            return JobWhy(text="Slurm can only be asked why it waits while the login is open.")
        reason = str(said.get("reason") or "")
        why = JobWhy(
            reason=reason,
            text=WAITS.get(reason, f"Slurm holds it back: {reason}." if reason else ""),
            estimated_start=str(said.get("estimated_start") or "") or None,
        )
        if reason and reason not in WAITS and machine is not None:
            why.fix = await self._account_fix(machine, str(job.get("queue") or ""), configs)
        return why

    async def _why_unprepared(self, machine: TargetConfig) -> JobWhy:
        text = (
            "computeMCP could not prepare the container on the login host, so Slurm never got it."
        )
        real = await self.real_path(self.gateway.files, machine, machine.storage)
        if real and real != machine.storage:
            return JobWhy(
                text=f"{text} The storage folder {machine.storage} is reached through a link, "
                "which computeMCP refuses.",
                fix=f"Set the storage folder to {real} in the machine's Slurm settings.",
            )
        return JobWhy(
            text=text,
            fix="The gateway does not pass on the exact error. Check that the storage folder "
            f"{machine.storage} is writable with space left, and that the login host has "
            "Apptainer.",
        )

    async def _account_fix(
        self, machine: TargetConfig, kind_name: str, configs: dict[str, TargetConfig]
    ) -> str:
        """What to change when the job kind's account may not use its partition."""
        kinds = await asyncio.to_thread(self._read_kinds, machine, configs)
        kind = next((k for k in kinds.kinds if k.name == kind_name), None)
        if kind is None:
            return ""
        found = (await self.read_cluster(self.gateway.files, machine)).partitions
        row = next((p for p in found if p.name == kind.partition), None)
        if row is None:
            return ""
        if not row.allowed:
            return f"None of your Slurm accounts may use the partition {row.name}: choose another."
        if row.account and row.account != kind.account:
            return (
                f"The partition {row.name} does not take the account of this job. Cancel it, set "
                f"the account {row.account} in the job kind {kind.name}, and start it again."
            )
        return ""

    async def cancel_job(self, job_id: str) -> None:
        try:
            await self.gateway.cancel_job(job_id)
        except GatewayError as exc:
            if "submission_unknown" in exc.message or "submitting" in exc.message:
                raise HTTPException(
                    409,
                    "Nobody knows yet whether Slurm took this job, so it cannot be cancelled. "
                    "Opening the login lets the gateway look for it.",
                ) from exc
            raise HTTPException(409, f"Could not cancel the job: {exc.message}") from exc
        finally:
            self._changed()

    def _owners(self) -> dict[str, tuple[str, str]]:
        """Client id -> (task id, task name) for the dashboard's clients."""
        names = {a.id: a.name for a in self.services.graph.agents()}
        return {r.client_id: (r.agent, names.get(r.agent, "")) for r in self.store.all()}

    async def jobs(self, units: list[Bridge]) -> list[SlurmJob]:
        """The jobs of every multi-job unit: active ones and those that ended lately."""
        wanted = [u.id for u in units if u.jobs and u.configured]
        if not wanted:
            return []
        results = await asyncio.gather(
            *(self.gateway.jobs(u) for u in wanted), return_exceptions=True
        )
        owners, now, out = self._owners(), time.time(), []
        for unit, result in zip(wanted, results, strict=True):
            if isinstance(result, BaseException):
                continue
            for raw in result:
                ended = raw.get("terminal_at")
                if raw.get("state") == "terminal" and (
                    not isinstance(ended, int | float) or now - ended > ENDED_SHOWN_S
                ):
                    continue
                out.append(_job(raw, unit, owners))
        return out

    async def update_gateway(self, confirm: bool) -> BridgeTargets:
        """Install the tested computeMCP into the gateway's venv and restart its service. Only
        for the gateway the dashboard set up; one the user runs by hand gets the pip command."""
        async with self._host_lock:
            if not await asyncio.to_thread(self.host.own_gateway):
                raise HTTPException(409, update_by_hand())
            if not confirm:
                raise HTTPException(409, {"message": UPDATE_CONFIRM, "needs_confirm": True})
            files = self.gateway.files
            try:
                await asyncio.to_thread(self.host.update, files, await self._homes(files))
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Updating computeMCP: {exc}") from exc
            self._started_with = None
            info = await self._wait_ready()
        self._changed()
        await self._refresh_shown()
        if info.targets and not info.environments:
            raise HTTPException(
                409,
                "computeMCP was updated and restarted, but the gateway still does not know "
                f"environments. Check what {info.source} installs.",
            )
        return info

    async def _homes(self, files: GatewayFiles) -> dict[str, str]:
        """The home directory on every Slurm machine whose storage folder the old configuration
        names with ``$HOME``: the new format needs the full path."""
        try:
            machines, configs = migrate.without_path(files), files.targets()
        except (OSError, ValueError):
            return {}  # the update says what is wrong with the files
        found = await asyncio.gather(*(self.read_cluster(files, configs[m]) for m in machines))
        return {m: r.home for m, r in zip(machines, found, strict=True) if r.home}

    def _needs_factor(self, unit: str, configs: dict[str, TargetConfig]) -> bool:
        """Whether connecting ``unit`` needs a second factor: its machine asks for one, and no
        unit of that machine is connected (the others join the login without one)."""
        cfg = configs.get(unit, TargetConfig(unit))
        if not cfg.interactive_auth:
            return False
        machine = machine_of(cfg)
        return not any(
            machine_of(c) == machine and self._routes.get(n, {}).get("state") == "connected"
            for n, c in configs.items()
        )

    def _login(self, machine: str, configs: dict[str, TargetConfig]) -> str:
        """The state of a machine's login, which all of its units share."""
        units = {n for n, c in configs.items() if machine_of(c) == machine}
        states = {str(self._routes.get(n, {}).get("state") or "") for n in units}
        tracks = [
            t for track in self._tracks.values() for n, t in track.targets.items() if n in units
        ]
        waiting = any(self._routes.get(n, {}).get("awaiting_factor") for n in units) or any(
            t.login for t in tracks
        )
        for state in ("connected", "waiting", "connecting", "failed", "disconnected"):
            if state in states or (state == "waiting" and waiting):
                return state
        return ""

    # ------------------------------------------------------------------ the gateway's files

    async def gateway_config(self) -> GatewayConfig:
        """The files of the gateway's configuration and the settings of its own."""
        files = self.gateway.files
        found = await asyncio.to_thread(config_files.listing, files)
        now = await asyncio.to_thread(config_files.merged, files)
        sessions = now.get("sessions") if isinstance(now.get("sessions"), dict) else {}
        values = {}
        for key, info in SessionLimits.model_fields.items():
            value = sessions.get(key, info.default)
            is_number = isinstance(value, int | float) and not isinstance(value, bool)
            values[key] = int(value) if is_number else info.default
        started = self._started_with
        return GatewayConfig(
            directory=str(files.directory),
            files=[
                GatewayFile(name=f.name, path=str(f.path), reason=f.reason, targets=list(f.targets))
                for f in found
            ],
            sessions=SessionLimits.model_construct(**values),
            sessions_file=await asyncio.to_thread(self._sessions_file, found),
            restart=config_files.restart_keys(started, now) if started is not None else [],
            can_restart=await asyncio.to_thread(self.host.can_restart),
        )

    @staticmethod
    def _sessions_file(found: list[config_files.ConfigFile]) -> str:
        """The included file that has ``[sessions]`` ("" for ``config.toml`` or none)."""
        for entry in found[1:]:
            try:
                if "sessions" in config_files.parse(entry.path.read_text()):
                    return entry.name
            except (OSError, ValueError):
                continue
        return ""

    def _open_file(self, name: str) -> tuple[config_files.ConfigFile, str, config_files.View]:
        try:
            entry = config_files.find(self.gateway.files, name)
            raw = config_files.read(entry)
            return entry, raw, config_files.view(raw)
        except config_files.NotEditable as exc:
            raise HTTPException(403, f"{name} cannot be opened here. {exc}") from exc
        except OSError as exc:
            raise HTTPException(409, f"{name} cannot be read: {exc.strerror or exc}") from exc

    async def gateway_file(self, name: str) -> GatewayFileText:
        entry, _, view = await asyncio.to_thread(self._open_file, name)
        return _file_text(entry, view)

    async def edit_gateway_file(self, body: GatewayFileEdit, save: bool) -> GatewayFileResult:
        """Check the edited text with the gateway's own loader, and with ``save`` write it and
        reload the gateway. Refused (409 with ``changed``) when the file is not the one that was
        opened; a text the loader or the gateway refuses comes back with the problems."""
        _, old = await self._target_info()
        async with self._host_lock, self._config_lock:
            entry, raw, view = await asyncio.to_thread(self._open_file, body.name)
            if view.hash != body.hash:
                raise HTTPException(
                    409,
                    {
                        "message": f"{body.name} was changed since you opened it.",
                        "changed": True,
                    },
                )
            try:
                new = config_files.restore(body.text, view)
            except config_files.EditError as exc:
                return GatewayFileResult(problems=[ConfigProblem(message=str(exc), line=exc.line)])
            result = await self._write_config(entry, raw, new, save)
            if result.saved:
                result.file = await self.gateway_file(body.name)
        if result.saved:
            _, configs = await self._target_info()
            for name, cfg in configs.items():
                switched = name not in old or old[name].runtime != "apptainer"
                if cfg.runtime == "apptainer" and switched and not cfg.environment_of:
                    if not cfg.setup_lines:
                        self._start_search(name)
            self._changed()
            await self._refresh_shown()
        return result

    async def _write_config(
        self, entry: config_files.ConfigFile, raw: str, new: str, save: bool
    ) -> GatewayFileResult:
        """Check ``new`` in place of ``raw`` and, when it is to be saved and loads, write it,
        reload the gateway and put ``raw`` back if the gateway refuses. The caller holds the
        locks."""
        files, path = self.gateway.files, entry.path
        before = await asyncio.to_thread(config_files.merged, files)
        after = await asyncio.to_thread(config_files.merged, files, {path: new})
        changed = config_files.changed_units(before, after)
        result = GatewayFileResult(
            restart=config_files.restart_keys(before, after),
            reconnect=sorted(n for n in changed if self._connected(n)),
            commands=config_files.new_commands(before, after),
        )
        try:
            error = await asyncio.to_thread(self.host.check_config, files, {path: new})
        except (SetupError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        if error:
            result.problems = [_problem(new, error)]
        if error or not save:
            return result
        mode = path.stat().st_mode & 0o777
        if config_files.read(entry) != raw:
            raise HTTPException(
                409, {"message": f"{entry.name} was changed just now.", "changed": True}
            )
        await asyncio.to_thread(ssh_config._write, path, new, mode)
        try:
            await self.gateway.reload()
        except GatewayError as exc:
            if exc.status:
                await asyncio.to_thread(ssh_config._write, path, raw, mode)
                with contextlib.suppress(GatewayError):
                    await self.gateway.reload()
                result.problems = [_problem(new, exc.message)]
                result.note = "The gateway did not take it, so the file has its old text again."
                return result
            result.note = (
                f"Saved. The gateway did not answer ({exc.message}), so it uses the file when it "
                "starts next."
            )
        result.saved = True
        if self._started_with is None:
            self._started_with = before
        await self.targets(refresh=True)
        return result

    async def set_sessions(self, limits: SessionLimits) -> GatewayConfig:
        """``[sessions]`` in ``config.toml``. The gateway reads it only when it starts."""
        async with self._host_lock, self._config_lock:
            files = self.gateway.files
            found = await asyncio.to_thread(config_files.listing, files)
            if other := await asyncio.to_thread(self._sessions_file, found):
                raise HTTPException(409, f"[sessions] stands in {other}. Change it there.")
            entry, raw, _ = await asyncio.to_thread(self._open_file, found[0].name)
            try:
                new = config_files.set_sessions(raw, limits.model_dump())
            except ValueError as exc:
                raise HTTPException(409, f"{files.config}: {exc}") from exc
            result = await self._write_config(entry, raw, new, save=True)
            if not result.saved:
                raise HTTPException(409, " ".join(p.message for p in result.problems))
        return await self.gateway_config()

    async def restart_gateway(self, confirm: bool) -> GatewayConfig:
        """Restart the gateway's service, for settings it reads only when it starts."""
        async with self._host_lock:
            if not confirm:
                users = sorted(a.name for a in self.services.graph.agents() if a.bridge_targets)
                text = (
                    "Every open bridge closes, commands that run through one end, and containers "
                    "on Docker and Apptainer hosts stop; their files stay. Slurm jobs go on. "
                    "Logins with a one-time code need it again."
                )
                if users:
                    text += f" Open now for {', '.join(users)}."
                raise HTTPException(409, {"message": text, "needs_confirm": True})
            try:
                await asyncio.to_thread(self.host.restart)
            except (SetupError, OSError) as exc:
                raise HTTPException(409, f"Restarting the gateway: {exc}") from exc
            self._started_with = None
            await self._wait_ready()
        self._changed()
        await self._refresh_shown()
        return await self.gateway_config()

    async def topology(self) -> ComputeTopology:
        """What the Compute view draws."""
        info = await self.targets()
        if info.available:
            try:
                await self._route("", max_age_s=5.0)
            except GatewayError:
                pass
        units = await self.bridges()
        offers = self.offers()
        scopes = []
        for scope in offers.lines():
            chain = offers.chain(scope)
            line = ScopeLine(
                scope=offers.ref(scope),
                level=len(chain) - 1,
                parent=chain[1] if len(chain) > 1 else None,
            )
            node = offers.state.nodes.get(scope.partition(":")[2])
            if isinstance(node, AgentNode):
                line.state, line.runtime = node.state, node.runtime
            scopes.append(line)
        entries = [
            OfferEntry(unit=unit, scope=scope, offered=offered)
            for unit, rules in sorted(offers.entries.items())
            for scope, offered in rules.items()
        ]
        jobs = await self.jobs(units) if info.available else []
        configs = self._configs()
        machines = [c for c in configs.values() if c.multijob and not c.environment_of]
        kinds = [await asyncio.to_thread(self._read_kinds, c, configs) for c in machines]
        try:
            folders = await self.folders.shared() if info.available else []
        except GatewayError as exc:  # a computeMCP that knows none
            log.debug("folders: %s", exc)
            folders = []
        return ComputeTopology(
            gateway=await self.targets(),
            units=units,
            scopes=scopes,
            entries=entries,
            jobs=jobs,
            job_kinds=kinds,
            mandates=self.mandates.shown(),
            folder_requests=self.folders.pending(),
            folders=folders,
        )

    # ------------------------------------------------------------------ registry

    def offers(self, state: GraphState | None = None) -> Offers:
        """What is offered where: the user's entries, and what mandates add to them."""
        graph = state or self.services.graph.load()
        offers = self.registry.offers(graph, self.services.projects.names())
        return self.mandates.apply(offers)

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
        """Every unit of the gateway (machines and environments), and those only tasks or
        scopes still name."""
        info, configs = await self._target_info()
        offers, names = self.offers(), self.registry.names()
        open_tasks = self._open_tasks(offers)
        own_files: dict[str, bool] = {}

        def own_file(machine: str) -> bool:
            if machine not in own_files:
                own_files[machine] = self._own_file(machine)
            return own_files[machine]

        items = []
        for bridge in {*configs, *offers.entries, *open_tasks}:
            cfg = configs.get(bridge)
            route = self._routes.get(bridge, {}) if info.available else {}
            host = cfg.host if cfg else ""
            if cfg is not None:
                parent = cfg.environment_of
            else:
                # A unit only the registry still names: an environment if its machine is known.
                head = bridge.rpartition(".")[0]
                parent = head if head in configs and not configs[head].environment_of else None
            machine = parent or bridge
            items.append(
                Bridge(
                    id=bridge,
                    name=names.get(bridge, bridge),
                    parent=parent,
                    env=bridge[len(parent) + 1 :] if parent else "",
                    editable=bool(cfg and parent and info.environments and own_file(parent)),
                    can_have_environments=bool(
                        cfg and not parent and cfg.can_have_environments and own_file(bridge)
                    ),
                    idle_stop=cfg.idle_stop if cfg else 0,
                    second_factor=bool(cfg and cfg.interactive_auth),
                    login=self._login(machine, configs) if info.available and cfg else "",
                    server=server_name(bridge),
                    host=ssh_config.typed_host(self.gateway.files, host) or host,
                    image=cfg.image if cfg else "",
                    gpus=list(cfg.gpus) if cfg else [],
                    runtime=cfg.runtime if cfg else "",
                    configured=cfg is not None,
                    route=str(route.get("state") or ""),
                    error=str(route.get("last_error") or "")
                    if route.get("state") == "failed"
                    else "",
                    connected_since=str(route["connected_since"])
                    if route.get("state") == "connected" and route.get("connected_since")
                    else None,
                    sessions=int(route.get("clients") or 0),
                    storage=cfg.storage if cfg else "",
                    home=cfg.home if cfg else "",
                    own_file=bool(cfg and not parent and own_file(bridge)),
                    jobs=bool(cfg and cfg.multijob),
                    cpus=cfg.cpus if cfg else None,
                    memory=cfg.memory if cfg else None,
                    own=_own_options(cfg) if cfg else EnvironmentOptions(),
                    setup_lines=list(cfg.setup_lines) if cfg and not parent else [],
                    apptainer=self._searches.get(bridge),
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
                        by_mandate=offers.by_mandate(bridge, agent.id),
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
                    parent=bridge.parent,
                    host=bridge.host,
                    image=bridge.image,
                    configured=bridge.configured,
                    offered=offers.by_entries(bridge.id, scope),
                    by_mandate=not offers.by_entries(bridge.id, scope)
                    and offers.offered(bridge.id, scope),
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
            if offers.by_entries(bridge, scope) != (bridge in bridges):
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
        """Answer 409 with ``needs_confirm`` when moving nodes would close bridges or end the
        user's approval that an agent manages some."""
        before = self.offers()
        mandates = self.mandates.active(before.state)
        if not mandates and not any(
            getattr(n, "bridge_targets", None) for n in before.state.nodes.values()
        ):
            return
        state = before.state.copy()
        change(state)
        state.cleanup()
        kept = {m.id for m in self.mandates.active(state)}
        text = []
        if lost := before.lost(self.offers(state)):
            text.append(_closes(lost, self.registry.names()))
        text += [
            f"It ends your approval for {m.agent_name} to manage the bridges of {m.machine_name}."
            for m in mandates
            if m.id not in kept
        ]
        if text:
            raise HTTPException(409, {"message": " ".join(text), "needs_confirm": True})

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
        scopes, a close the gateway missed), and bring the access of agents that manage bridges
        up to date."""
        machines = None
        if self.mandates.active():
            info, configs = await self._target_info()
            if info.available:
                machines = {name for name, cfg in configs.items() if not cfg.environment_of}
        self.mandates.check(machines)
        self.mandates.trim()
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
        self.mandates.soon()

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
            needs_factor = state != "connected" and self._needs_factor(name, configs)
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
        configs = self._configs()
        offers = self.offers()
        for name in sorted(set(names) | set(agent.bridge_targets)):
            t = track.targets.get(name, Track())
            route = self._routes.get(name, {})
            items.append(
                TargetState(
                    name=name,
                    label=labels.get(name, name),
                    parent=configs[name].environment_of if name in configs else None,
                    state=t.state,  # type: ignore[arg-type]
                    observed=t.observed,  # type: ignore[arg-type]
                    confirmed_at=_iso(t.confirmed),
                    wanted=name in agent.bridge_targets,
                    by_mandate=offers.by_mandate(name, agent.id),
                    enrolled=self._active(agent.id, name),
                    needs_restart=bool(self.unseen(agent.id, [name])),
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

    def unseen(self, agent_id: str, units: list[str]) -> list[str]:
        """Those of ``units`` that were offered after the agent's running session started."""
        session = self._sessions.get(agent_id)
        if session is None or not self.services.sessions.is_running(agent_id):
            return []
        return [u for u in units if u not in session]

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
            if await asyncio.to_thread(self._old_format):
                raise GatewayError(0, UPDATE_FIRST)
            # Marked first: whatever fails below, a later close cleans up.
            self.store.set_active(record.client_id, True)
            try:
                access = await asyncio.to_thread(self._access_of, cfg, agent.id)
                await asyncio.to_thread(
                    activate,
                    files.config,
                    record,
                    f"agentDashboard: {agent.name} ({target})",
                    access,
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

    def _access_of(self, cfg: TargetConfig, agent_id: str) -> dict[str, Any]:
        configs = self.gateway.files.targets()
        return self._access(cfg, agent_id, self._read_kinds(configs[machine_of(cfg)], configs))

    async def _connect(self, target: str, factor: str | None = None) -> dict[str, Any]:
        lock = self._target_locks.setdefault(target, asyncio.Lock())

        async def connect() -> dict[str, Any]:
            async with lock:
                return await self.gateway.connect(target, factor)

        try:
            return await self._with_apptainer(target, connect, factor)
        finally:
            self._routes_at = 0.0  # read the route again, also after a failed connect

    # ------------------------------------------------------------------ Apptainer on the host

    async def _with_apptainer(
        self, target: str, work: Callable[[], Awaitable[Any]], factor: str | None
    ) -> Any:
        """``work`` (a connect), and once more when it failed because the host has no Apptainer
        and the machine got other settings meanwhile: the setup lines of the search."""
        _, configs = await self._target_info()
        machine = machine_of(configs[target]) if target in configs else target
        before = await asyncio.to_thread(self._settings_of, machine)
        try:
            return await work()
        except GatewayError as exc:
            if NO_APPTAINER not in exc.message.lower() or target not in configs:
                raise
            self._changed()
            await self.find_apptainer(machine, again=False)
            if await asyncio.to_thread(self._settings_of, machine) == before:
                raise
            if factor:
                raise GatewayError(
                    exc.status,
                    "Apptainer was not found at first; the dashboard found it and saved the setup "
                    "lines. Connect once more, with a new code.",
                ) from exc
        return await work()

    def _settings_of(self, machine: str) -> str:
        """The machine's configuration, to see whether it changed."""
        try:
            raw = (_load_merged(self.gateway.files.config).get("targets") or {}).get(machine)
        except (OSError, ValueError):
            return ""
        return json.dumps(raw, sort_keys=True, default=str)

    def _start_search(self, machine: str) -> asyncio.Task[RuntimeSearch]:
        """The running search of the machine, or a new one."""
        task = self._search_tasks.get(machine)
        if task is None or task.done():
            self._searches[machine] = RuntimeSearch(running=True)
            task = asyncio.create_task(self._search(machine))
            self._search_tasks[machine] = task
        return task

    async def find_apptainer(self, machine: str, again: bool = True) -> RuntimeSearch:
        """Search on the machine's host and write the setup lines when it has none. ``again``
        false: not for settings that were searched with already."""
        _, configs = await self._target_info()
        self._machine(machine, configs)
        running = (task := self._search_tasks.get(machine)) is not None and not task.done()
        settings = await asyncio.to_thread(self._settings_of, machine)
        if not running and not again and self._searched.get(machine) == settings:
            return self._searches.get(machine) or RuntimeSearch()
        return await asyncio.shield(self._start_search(machine))

    async def _search(self, machine: str) -> RuntimeSearch:
        self._changed()
        try:
            _, configs = await self._target_info()
            result = await self.search_host(self.gateway.files, self._machine(machine, configs))
            if result.lines:
                await self._write_found(machine, result)
        except HTTPException as exc:
            result = RuntimeSearch(problem=str(exc.detail))
        except Exception:
            log.exception("searching Apptainer on %s failed", machine)
            result = RuntimeSearch(problem="The search failed; the dashboard's log says why.")
        self._searches[machine] = result
        self._searched[machine] = await asyncio.to_thread(self._settings_of, machine)
        self._changed()
        return result

    async def _write_found(self, machine: str, result: RuntimeSearch) -> None:
        """Write the found lines into the machine's own file; lines it has stay as they are."""
        files = self.gateway.files
        async with self._host_lock, self._config_lock:
            _, configs = await self._target_info(refresh=True)
            if self._machine(machine, configs).setup_lines:
                return
            try:
                old = await asyncio.to_thread(
                    self.host.set_setup_lines, files, machine, result.lines
                )
                await self._reload_or_restore(machine, old, "Saving the setup lines")
            except (SetupError, OSError) as exc:
                result.problem = str(exc)
                return
            except HTTPException as exc:
                result.problem = str(exc.detail)
                return
            result.written = True
            await self._target_info(refresh=True)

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
        if not self._active(agent_id, target) and await asyncio.to_thread(self._old_format):
            raise HTTPException(409, UPDATE_FIRST)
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
        try:
            route = await self._route(target, max_age_s=0)
            if self._needs_factor(target, configs):
                return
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
        await self.folders.closed(record.client_id)
        log.info("closed %s", record.client_id)

    async def _withdraw(self, record: ClientRecord) -> GatewayError | None:
        """End the client's sessions and jobs and take it out of the gateway's files, the latter
        also when the former fails (the error is returned). The caller reloads the gateway."""
        files, failed = self.gateway.files, None
        try:
            await self.gateway.close_sessions(record.client_id)
            for job in await self.gateway.jobs_of(record.client_id):
                if job.get("state") not in ("terminal", "stopping"):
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
            if wanted:
                self.mandates.use.opened(agent_id, target)
            else:
                self.mandates.use.closed(agent_id, target)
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
                if self._needs_factor(target, configs):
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
                "name": server_name(target),
                "command": mounts.LAUNCHER,
                "args": [],
                "env": {**way, "COMPUTEMCP_TOKEN": self.store.ensure(agent.id, target).token},
            }
            for target in offered
        ]

    async def instructions(self, agent: AgentNode) -> str | None:
        """What an agent must know about the bridges it sees but may not be able to use, whom it
        asks for them, for holders of ``bridges.spawn`` what their options allow, and what it may
        do about folders of a cluster."""
        held = effective_capabilities(agent)
        spawn = SPAWN_CAPABILITY in held
        decides = "folders.approve" in held
        if agent.runtime != "terok" and not spawn and not decides:
            return None
        _, configs = await self._target_info()
        names = self.registry.names()
        lines, shared, slurm_units = [], False, False
        managers: dict[str, list[str]] = {}
        others: list[str] = []
        offered = self.offers().to_agent(agent.id) if agent.runtime == "terok" else []
        for b in offered:
            if b not in configs:
                continue
            cfg = configs[b]
            line = f"- `{server_name(b)}`: {names.get(b, b)} (bridge id `{b}`"
            details = [f"image {cfg.image}"] if cfg.image else []
            if cfg.multijob:
                details.append(f"Slurm jobs: {self._job_words(cfg, configs)}")
                slurm_units = True
            elif cfg.environment_of:
                machine = names.get(cfg.environment_of, cfg.environment_of)
                details.append(f"an environment on the machine {machine}")
                shared = True
            lines.append(line + "".join(f", {d}" for d in details) + ")")
            manager = None if spawn else self.mandates.manager_of(agent, machine_of(cfg))
            if manager is None:
                others.append(server_name(b))
            else:
                managers.setdefault(manager.name, []).append(server_name(b))
        if not lines and not spawn and not decides:
            return None
        text = "## Compute bridges"
        if lines:
            ask = (
                "open it or ask for it with `bridges.open` (below)"
                if spawn
                else instructions.how_to_open(managers, others)
            )
            who = (
                "The user, or an agent the user lets manage them, opens"
                if managers or "bridges.manage" in held
                else "Only the user opens"
            )
            text += (
                "\n\nThese MCP servers run commands on other machines:\n\n"
                + "\n".join(lines)
                + f"\n\n{who} a bridge, for each task, and may close it at any time. "
                "While it is closed every call to its server fails: do not retry and do not look "
                f"for a way around it. If you need it, {ask}. Once open it works at once, without "
                "a restart."
            )
        if slurm_units:
            text += instructions.SLURM
            approver = self.folders.approver_of(agent)
            text += instructions.for_folders(
                "folders.request" in held, approver.name if approver else ""
            )
        if shared:
            text += (
                "\n\nThe environments of one machine are separate containers on the same host: "
                "they share its CPUs and GPUs with each other and with the machine's default "
                "container. Keep that in mind for benchmarks and timings."
            )
        if spawn:
            machines = [m.machine for m in self.mandates.active() if m.agent == agent.id]
            text += instructions.for_holder(
                "bridges.manage" in held, "bridges.inspect" in held, machines
            )
        if decides:
            text += instructions.FOLDERS_DECIDE
        return text

    def _job_words(self, cfg: TargetConfig, configs: dict[str, TargetConfig]) -> str:
        """What an agent names in a job of this unit: target, environment and the queues."""
        kinds = self._read_kinds(configs[machine_of(cfg)], configs)
        words = f"target `{cfg.gateway_target}`, environment `{cfg.environment}`"
        here = []
        for k in kinds.kinds:
            if cfg.name not in k.units:
                continue
            size = f"up to {k.max_gpus} GPUs, " if k.max_gpus else ""
            text = f"`{k.name}` ({size}{k.max_cpus} CPUs, {k.max_memory_mib} MiB, {k.max_time}"
            if k.name == kinds.shared and k.default_unit == cfg.name:
                text += "; the shared job is one of these"
            here.append(text + ")")
        return f"{words}, queue " + " or ".join(here) if here else f"{words}, no queue yet"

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
        self.mandates.use.forget(agent_id)

    def task_stopped(self, agent_id: str) -> None:
        track = self._tracks.get(agent_id)
        if track:
            track.refreshed = 0.0

    async def poll_once(self) -> None:
        await self.reconcile()
        await self.folders.sync()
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


def refused_field(text: str) -> str:
    """The what-if field a gateway refusal is about ("" when none): its text is the only hint."""
    lower = text.lower()
    for words, name in (
        (("gpu", "gres"), "gpus_per_node"),
        (("cpu",), "cpus_per_node"),
        (("mem",), "mem_per_node"),
        (("nodes", "node count"), "nodes"),
        (("mode", "exclusive", "full"), "mode"),
    ):
        if any(w in lower for w in words):
            return name
    return ""


def _epoch(value: Any) -> str | None:
    ok = isinstance(value, int | float) and not isinstance(value, bool)
    return _iso(float(value)) if ok else None


def _job(raw: dict[str, Any], unit: str, owners: dict[str, tuple[str, str]]) -> SlurmJob:
    owner = str(raw.get("owner") or "")
    task, task_name = owners.get(owner, ("", ""))
    params = raw.get("parameters") if isinstance(raw.get("parameters"), dict) else {}
    request = params.get("set") if isinstance(params.get("set"), dict) else {}
    return SlurmJob(
        id=str(raw.get("job_id") or ""),
        unit=unit,
        kind="shared" if raw.get("kind") == "shared" else "private",
        state=str(raw.get("state") or ""),
        scheduler_state=str(raw.get("scheduler_state") or ""),
        slurm_id=str(raw.get("slurm_job_id") or ""),
        node=str(raw.get("node") or ""),
        created=_epoch(raw.get("created_at")),
        ready=_epoch(raw.get("ready_at")),
        ended=_epoch(raw.get("terminal_at")),
        reason=str(raw.get("terminal_reason") or ""),
        task=task,
        task_name=task_name,
        owner=owner,
        job_kind=str(raw.get("queue") or ""),
        request={
            str(k): v
            for k, v in request.items()
            if isinstance(v, int | str) and not isinstance(v, bool)
        },
    )
