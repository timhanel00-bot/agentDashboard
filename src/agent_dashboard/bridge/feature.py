"""Bridge API (PLAN.md 7.2 and 8), the state poller that publishes ``bridge.state``, and the
requests of agents holding ``bridges.spawn`` (``requests.py``, event ``bridges.requests``
``{project, id}``) with the mandates some of them ask for (``mandates.py``), and their requests for
folders of Slurm clusters (``folders.py``, event ``folders.requests`` ``{project, id}``)."""

from __future__ import annotations

import asyncio
import logging
import shlex
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException

from agent_dashboard.bridge import (
    mounts,
    operations,  # noqa: F401 - registers the control operations
    relay,
)
from agent_dashboard.bridge.folders import Folders
from agent_dashboard.bridge.mandates import Mandates
from agent_dashboard.bridge.models import (
    AgentBridge,
    AllocationRequest,
    Bridge,
    BridgeApproval,
    BridgeMandate,
    BridgeName,
    BridgeRequest,
    BridgeTargets,
    ComputeTopology,
    ConnectRequest,
    ContainerLimits,
    EnvironmentChange,
    EnvironmentChanged,
    FactorRequest,
    Folder,
    FolderApproval,
    FolderDenial,
    FolderRequest,
    FolderRevoked,
    GatewayConfig,
    GatewayFileEdit,
    GatewayFileResult,
    GatewayFileText,
    JobKinds,
    JobKindsUpdate,
    JobWhy,
    NewEnvironment,
    NewFolder,
    NewTarget,
    OfferRequest,
    Partitions,
    ProjectBridgeRequest,
    ProjectBridgeResult,
    RuntimeSearch,
    ScopeBridges,
    ScopeState,
    SessionLimits,
    SharedJobRequest,
    SharedJobResult,
    SlurmConfig,
    SlurmPreview,
    SlurmSettings,
    SshHosts,
    StopRequest,
    UpdateRequest,
)
from agent_dashboard.bridge.requests import BridgeRequests, Refused, RequestConflict
from agent_dashboard.bridge.service import POLL_S, BridgeService
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.terok.vault import TerminalUnavailable, open_command_terminal
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)

router = APIRouter(tags=["bridge"])


def bridge(services: Services) -> BridgeService:
    return services.get("bridge")


def register(services: Services) -> None:
    service = BridgeService(services)
    service.requests = BridgeRequests(services, service)
    service.mandates = Mandates(services, service)
    service.folders = Folders(services, service)
    services.provide("bridge", service)

    async def on_started(agent: AgentNode) -> None:
        service.task_stopped(agent.id)  # a new start may connect the opened bridges again
        if agent.runtime == "terok":
            await service.refresh(agent.id)

    async def on_stopped(agent: AgentNode) -> None:
        service.task_stopped(agent.id)

    pending: set[asyncio.Task] = set()

    def soon(work: Callable[[], Coroutine[Any, Any, None]]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no server is running; the poll catches up
            return
        task = loop.create_task(work())
        pending.add(task)
        task.add_done_callback(pending.discard)

    service.folders.soon = soon

    parents: dict[str, tuple] = {}

    def place_of(data: dict[str, Any]) -> tuple:
        held = [c for c in data.get("capabilities") or [] if c.startswith("bridges.")]
        return (data.get("parent"), data.get("project"), *sorted(held))

    folder_rights: dict[str, set[str]] = {}

    def on_folder_rights(event) -> None:
        """An agent whose capabilities for folders changed reads what it may do now."""
        data = event.data if isinstance(event.data, dict) else {}
        node_id = str(data.get("id", ""))
        if event.type == "node.deleted":
            folder_rights.pop(node_id, None)
            return
        held = {c for c in data.get("capabilities") or [] if c.startswith("folders.")}
        if folder_rights.get(node_id, held) != held and services.sessions.is_running(node_id):
            soon(lambda: services.sessions.reinstall_instructions(node_id))
        folder_rights[node_id] = held

    def on_node(event) -> None:
        """Moved and deleted nodes may lose bridges or a mandate, and so may agents whose
        capabilities for bridges changed; new ones may be in a project without client kit."""
        data = event.data if isinstance(event.data, dict) else {}
        node_id = str(data.get("id", ""))
        if event.type == "node.deleted":
            parents.pop(node_id, None)
            service.forget(node_id)
            service.mandates.check()
            soon(service.reconcile)
            return
        place = place_of(data)
        moved = parents.get(node_id, place) != place
        parents[node_id] = place
        if event.type == "node.created":
            soon(service.give_client)
        elif moved:
            service.mandates.check()  # at once: moving back must not revive one
            soon(service.reconcile)

    services.sessions.on_started.append(on_started)
    services.sessions.on_stopped.append(on_stopped)
    services.sessions.instruction_providers.append(service.instructions)
    for node in services.graph.load().nodes.values():
        data = node.model_dump(include={"parent", "project", "capabilities"})
        parents[node.id] = place_of(data)
        folder_rights[node.id] = {
            c for c in data.get("capabilities") or [] if c.startswith("folders.")
        }
    for kind in ("node.created", "node.updated", "node.deleted"):
        services.bus.subscribe(kind, on_node)
        services.bus.subscribe(kind, on_folder_rights)
    services.bus.subscribe("session.event", lambda event: service.mandates.use.on_event(event))
    services.bus.subscribe("session.event", lambda event: service.folders.on_event(event))
    services.extras.setdefault("wake_skip", []).append(
        lambda agent: service.mandates.nothing_to_do(agent)
    )
    service.registry.migrate(services.graph.load(), services.projects.names())


async def startup(services: Services) -> None:
    try:
        bridge(services).mandates.resume()
        bridge(services).requests.resume()
    except Exception:  # never block the app's startup over housekeeping
        log.exception("bridge requests startup failed")


async def poll_bridges(services: Services) -> None:
    while True:
        await asyncio.sleep(POLL_S)
        try:
            await bridge(services).poll_once()
        except Exception:
            log.exception("bridge poll failed")


async def connect_containers(services: Services) -> None:
    """The gateway's socket for the containers, and the programs that use it."""
    kit = bridge(services).kit
    if mounts.kit_ready(kit):
        try:
            mounts.write_scripts(kit)
        except OSError as exc:
            log.warning("the client kit at %s: %s", kit, exc)
    await relay.serve(kit / mounts.SOCKET)


background_tasks = [poll_bridges, connect_containers]


@router.get("/api/bridge/targets", response_model=BridgeTargets)
async def bridge_targets(services: ServicesDep, refresh: bool = False) -> BridgeTargets:
    return await bridge(services).targets(refresh=refresh)


@router.post("/api/bridge/setup", response_model=BridgeTargets)
async def set_up_gateway(services: ServicesDep) -> BridgeTargets:
    """Install, configure and start the computeMCP gateway on this host (once per host)."""
    return await bridge(services).set_up_gateway()


@router.post("/api/bridge/update", response_model=BridgeTargets)
async def update_gateway(body: UpdateRequest, services: ServicesDep) -> BridgeTargets:
    """Install the computeMCP the dashboard is tested with into the gateway it set up, and
    restart it. Answers 409 with ``needs_confirm`` first (open bridges close, containers stop);
    a gateway the user runs by hand gets a 409 with the pip command."""
    return await bridge(services).update_gateway(body.confirm)


@router.get("/api/compute/topology", response_model=ComputeTopology)
async def compute_topology(services: ServicesDep) -> ComputeTopology:
    """The gateway, every unit (machines and their environments), the scope tree and the stored
    offer rules: what the Compute view draws."""
    return await bridge(services).topology()


@router.post("/api/bridges/{machine}/environments", response_model=Bridge, status_code=201)
async def add_environment(machine: str, body: NewEnvironment, services: ServicesDep) -> Bridge:
    """A further container on a machine, behind its login (``<machine>.<env>``). Refused (409)
    unless the gateway knows environments and the machine has a file of its own."""
    return await bridge(services).add_environment(machine, body)


@router.patch("/api/bridges/{bridge_id}/environment", response_model=EnvironmentChanged)
async def change_environment(
    bridge_id: str, body: EnvironmentChange, services: ServicesDep
) -> EnvironmentChanged:
    """Change the settings of an environment the dashboard may edit."""
    return await bridge(services).change_environment(bridge_id, body)


@router.patch("/api/bridges/{machine}/limits", response_model=EnvironmentChanged)
async def change_limits(
    machine: str, body: ContainerLimits, services: ServicesDep
) -> EnvironmentChanged:
    """CPUs and memory of a machine's default container (0: no limit, null: not set). A running
    container gets them at its next start."""
    return await bridge(services).set_limits(machine, body)


# The gateway's configuration files. They can hold commands the machines run, so nothing but the
# page may reach these routes, like every other route here (``security.LoopbackGuard``); a file
# is one of ``gateway_config`` and never a path of the request (``config_files``).


@router.get("/api/compute/config", response_model=GatewayConfig)
async def gateway_config(services: ServicesDep) -> GatewayConfig:
    """The files of the gateway's configuration, its session limits, and what waits for a
    restart."""
    return await bridge(services).gateway_config()


@router.get("/api/compute/config/file", response_model=GatewayFileText)
async def gateway_file(name: str, services: ServicesDep) -> GatewayFileText:
    """One file's text, without the clients of the dashboard's tasks and with tokens hidden."""
    return await bridge(services).gateway_file(name)


@router.post("/api/compute/config/check", response_model=GatewayFileResult)
async def check_gateway_file(body: GatewayFileEdit, services: ServicesDep) -> GatewayFileResult:
    """What the gateway's own loader says about an edited file. Changes nothing."""
    return await bridge(services).edit_gateway_file(body, save=False)


@router.put("/api/compute/config/file", response_model=GatewayFileResult)
async def save_gateway_file(body: GatewayFileEdit, services: ServicesDep) -> GatewayFileResult:
    """Check an edited file, write it and reload the gateway; the old text comes back when the
    gateway refuses. Answers 409 with ``changed`` when the file changed since it was opened."""
    return await bridge(services).edit_gateway_file(body, save=True)


@router.put("/api/compute/config/sessions", response_model=GatewayConfig)
async def save_session_limits(body: SessionLimits, services: ServicesDep) -> GatewayConfig:
    """Write ``[sessions]``; it counts from the gateway's next start."""
    return await bridge(services).set_sessions(body)


@router.post("/api/compute/gateway/restart", response_model=GatewayConfig)
async def restart_gateway(body: UpdateRequest, services: ServicesDep) -> GatewayConfig:
    """Restart the gateway's service. Answers 409 with ``needs_confirm`` first."""
    return await bridge(services).restart_gateway(body.confirm)


@router.get("/api/bridges/{machine}/slurm", response_model=SlurmConfig)
async def slurm_settings(machine: str, services: ServicesDep) -> SlurmConfig:
    """Where the machine's containers run, its Slurm settings and what must be true before
    jobs work."""
    return await bridge(services).slurm_config(machine)


@router.put("/api/bridges/{machine}/slurm", response_model=SlurmConfig)
async def save_slurm_settings(
    machine: str, body: SlurmSettings, services: ServicesDep, confirm: bool = False
) -> SlurmConfig:
    """Write them into the machine's own file and reload the gateway; refused (409) for a
    machine without one, and the file is put back when the gateway refuses the result. Moving a
    connected machine between the login host and Slurm jobs answers 409 with
    ``needs_confirm`` first."""
    return await bridge(services).set_slurm(machine, body, confirm)


@router.get("/api/bridges/{machine}/job-kinds", response_model=JobKinds)
async def job_kinds(machine: str, services: ServicesDep) -> JobKinds:
    """The machine's job kinds: a partition each, with the size a job starts with and the most
    it may ask for, and the units whose jobs may be of that kind."""
    return await bridge(services).job_kinds(machine)


@router.put("/api/bridges/{machine}/job-kinds", response_model=JobKinds)
async def save_job_kinds(machine: str, body: JobKindsUpdate, services: ServicesDep) -> JobKinds:
    """Write them into the machine's own file and grant every client the kinds of its unit;
    refused (409), with both files as they were, when the gateway does not take the result."""
    return await bridge(services).set_job_kinds(machine, body)


@router.get("/api/bridges/{machine}/partitions", response_model=Partitions)
async def partitions(machine: str, services: ServicesDep) -> Partitions:
    """The cluster's partitions with their nodes, asked on its login host over SSH (up to a
    minute)."""
    return await bridge(services).partitions(machine)


@router.post("/api/bridges/{machine}/apptainer", response_model=RuntimeSearch)
async def search_apptainer(machine: str, services: ServicesDep) -> RuntimeSearch:
    """Look for Apptainer on the machine's host (up to a minute) and write the setup lines it
    needs, unless the machine has some already."""
    return await bridge(services).find_apptainer(machine)


@router.post("/api/bridges/{bridge_id}/preview", response_model=SlurmPreview)
async def preview_allocation(
    bridge_id: str, body: AllocationRequest, services: ServicesDep
) -> SlurmPreview:
    """What sbatch and srun receive for a request, rendered by the gateway from the saved
    settings. A refusal answers 409 with ``message`` and the ``field`` it is about."""
    return await bridge(services).preview(bridge_id, body)


@router.post("/api/bridges/{bridge_id}/login", response_model=Bridge)
async def open_login(bridge_id: str, body: ConnectRequest, services: ServicesDep) -> Bridge:
    """Log in to a multi-job unit's machine without starting a job."""
    return await bridge(services).open_login(bridge_id, body.factor)


@router.post("/api/bridges/{bridge_id}/shared", response_model=SharedJobResult)
async def start_shared_job(
    bridge_id: str, body: SharedJobRequest, services: ServicesDep
) -> SharedJobResult:
    """Start the unit's shared job with the request (a running one is kept)."""
    return await bridge(services).start_shared(bridge_id, body)


@router.post("/api/compute/jobs/{job_id}/cancel", status_code=204)
async def cancel_job(job_id: str, services: ServicesDep) -> None:
    """Cancel a Slurm job (scancel) of a multi-job unit."""
    await bridge(services).cancel_job(job_id)


@router.get("/api/compute/jobs/{job_id}/why", response_model=JobWhy)
async def job_why(job_id: str, services: ServicesDep) -> JobWhy:
    """Why a job waits (asked in Slurm) or why it never started."""
    return await bridge(services).job_why(job_id)


@router.post("/api/bridges/{bridge_id}/connect", response_model=Bridge)
async def connect_unit(bridge_id: str, body: ConnectRequest, services: ServicesDep) -> Bridge:
    """One connection attempt of a unit. The factor goes to the gateway for this one login and
    is never stored."""
    return await bridge(services).connect_unit(bridge_id, body.factor)


@router.post("/api/bridges/{bridge_id}/stop", response_model=Bridge)
async def stop_unit(bridge_id: str, body: StopRequest, services: ServicesDep) -> Bridge:
    """Stop a unit's container (files stay). Answers 409 with ``needs_confirm`` first, naming
    the tasks that have it open."""
    return await bridge(services).stop_unit(bridge_id, body.confirm)


@router.get("/api/bridges", response_model=list[Bridge])
async def list_bridges(services: ServicesDep) -> list[Bridge]:
    """The registry: every bridge, the scopes it is offered at and the tasks that have it open."""
    return await bridge(services).bridges()


@router.post("/api/bridges", response_model=Bridge, status_code=201)
async def add_bridge(body: NewTarget, services: ServicesDep) -> Bridge:
    """Add a bridge to the gateway's configuration, offered at ``scope`` if given. It connects
    when it is opened for a task. The first ``manual`` host answers 409 with ``needs_restart``
    unless ``restart_gateway`` is set."""
    return await bridge(services).add_bridge(body)


@router.patch("/api/bridges/{bridge_id}", response_model=list[Bridge])
async def rename_bridge(bridge_id: str, body: BridgeName, services: ServicesDep) -> list[Bridge]:
    """Change the display name. The gateway's name for it and its container stay."""
    await bridge(services).rename(bridge_id, body.name)
    return await bridge(services).bridges()


@router.delete("/api/bridges/{bridge_id}", response_model=list[Bridge])
async def remove_bridge(bridge_id: str, services: ServicesDep) -> list[Bridge]:
    """Close a unit for every task and take it out of the gateway's configuration. A machine
    takes its environments with it."""
    await bridge(services).remove_bridge(bridge_id)
    return await bridge(services).bridges()


@router.put("/api/bridges/{bridge_id}/offer", response_model=ScopeBridges)
async def offer_bridge(bridge_id: str, body: OfferRequest, services: ServicesDep) -> ScopeBridges:
    """Offer a bridge at a scope or leave the scope out. Opening stays a step of its own for
    each task. Answers 409 with ``needs_confirm`` when this closes bridges or changes containers;
    ``confirm`` goes ahead."""
    await bridge(services).set_offer(bridge_id, body.scope, body.offered, body.confirm)
    return await bridge(services).scope_bridges(body.scope)


@router.get("/api/bridges/{bridge_id}/scopes", response_model=list[ScopeState])
async def bridge_scopes(bridge_id: str, services: ServicesDep) -> list[ScopeState]:
    """The tree of all scopes with whether the bridge is offered there."""
    return bridge(services).offers().tree(bridge_id)


@router.get("/api/bridge/scope", response_model=ScopeBridges)
async def scope_bridges(scope: str, services: ServicesDep) -> ScopeBridges:
    """Every bridge as seen from ``dashboard``, ``project:<id>`` or ``node:<id>``."""
    return await bridge(services).scope_bridges(scope)


@router.post("/api/bridges/{bridge_id}/open-terminal", status_code=204)
async def open_bridge_terminal(bridge_id: str, services: ServicesDep) -> None:
    """A shell in the bridge's container, in a terminal window on this computer."""
    command = await bridge(services).terminal_command(bridge_id)
    try:
        await open_command_terminal(
            f"Bridge {bridge_id}", "The connection ended with an error.", *command
        )
    except TerminalUnavailable as exc:
        raise HTTPException(409, f"{exc}. Command: {shlex.join(command)}") from None


@router.post("/api/bridge/ssh-hosts", response_model=SshHosts)
async def read_ssh_hosts(services: ServicesDep) -> SshHosts:
    """Read the ``Host`` names of the user's SSH configuration, once, because the user asked
    for it. Nothing else of the file is returned, and nothing is stored."""
    return await bridge(services).read_ssh_hosts()


@router.get("/api/agents/{agent_id}/bridge", response_model=AgentBridge)
async def agent_bridge(agent_id: str, services: ServicesDep) -> AgentBridge:
    return await bridge(services).status(agent_id)


@router.post("/api/agents/{agent_id}/bridge/{target}/open", response_model=AgentBridge)
async def open_bridge(
    agent_id: str, target: str, services: ServicesDep, setup: bool = False
) -> AgentBridge:
    """Open a bridge for this agent; refused (409) when it is not offered to it. In a
    dashboard-made project without the bridge mounts this answers 409 with ``needs_setup``;
    ``setup`` (the user confirmed) sets the project up first and recreates the agent's container
    (now when it runs), then the bridge opens."""
    return await bridge(services).open(agent_id, target, setup=setup)


@router.post("/api/agents/{agent_id}/bridge/{target}/factor", response_model=AgentBridge)
async def bridge_factor(
    agent_id: str, target: str, body: FactorRequest, services: ServicesDep
) -> AgentBridge:
    """Log an opened bridge with a second factor in (OTP or password typed into the panel). The
    factor goes to the computeMCP gateway for this one login and is never stored."""
    return await bridge(services).submit_factor(agent_id, target, body.factor)


@router.post("/api/projects/{project_id}/bridge", response_model=ProjectBridgeResult)
async def set_project_bridge(
    project_id: str, body: ProjectBridgeRequest, services: ServicesDep
) -> ProjectBridgeResult:
    """Add (``enabled``) or remove the computeMCP client kit mount (``run.podman_args``) and the
    Shield grant for the gateway (``shield.allow``) in the terok project the dashboard
    provisioned for this project; every other option is kept. Refused (409) for an adopted
    terok project. Existing containers get the change when they are recreated: ``agent`` (the
    panel's agent) is restarted with a fresh container now when it runs, the others at their
    next start."""
    return await bridge(services).set_project_bridge(project_id, body.enabled, body.agent)


@router.post("/api/agents/{agent_id}/bridge/{target}/close", response_model=AgentBridge)
async def close_bridge(agent_id: str, target: str, services: ServicesDep) -> AgentBridge:
    """Close a bridge for this agent: end its sessions and private jobs there and have the
    gateway refuse its token. The target's route stays for other agents."""
    return await bridge(services).close(agent_id, target)


# ---------------------------------------------------------------------- requests of agents


def _requests(services: Services) -> BridgeRequests:
    return bridge(services).requests


@router.get("/api/bridge/requests", response_model=list[BridgeRequest])
async def list_bridge_requests(
    services: ServicesDep, project: str | None = None, limit: int = 200
) -> list[BridgeRequest]:
    """Requests of agents to open, create or delete bridges, newest first; one project's when
    ``project`` is given."""
    if project:
        project = services.projects.resolve(project)
    return await _requests(services).list(project, limit)


@router.post("/api/bridge/requests/{request_id}/approve", response_model=BridgeRequest)
async def approve_bridge_request(
    request_id: str, body: BridgeApproval, services: ServicesDep
) -> BridgeRequest:
    """The user's approval, the second factor: the host checks again and does exactly what the
    request says, or marks it stale. ``factor`` goes once to the gateway's login and is never
    stored. Answers 409 when the request is no longer pending."""
    try:
        return await _requests(services).approve(request_id, body.factor)
    except RequestConflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/api/bridge/requests/{request_id}/reject", response_model=BridgeRequest)
async def reject_bridge_request(request_id: str, services: ServicesDep) -> BridgeRequest:
    try:
        return await _requests(services).reject(request_id)
    except RequestConflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/api/bridge/mandates/{mandate_id}/revoke", response_model=BridgeMandate)
async def revoke_mandate(mandate_id: str, services: ServicesDep) -> BridgeMandate:
    """End the user's approval that an agent manages the bridges of a machine. Its own access
    closes; the bridges it opened for other agents stay open."""
    return await bridge(services).mandates.revoke(mandate_id)


# ---------------------------------------------------------------------- folders of a cluster


@router.get("/api/compute/folders/requests", response_model=list[FolderRequest])
async def list_folder_requests(
    services: ServicesDep, project: str | None = None
) -> list[FolderRequest]:
    """The requests of agents for folders of a Slurm cluster that wait, newest first."""
    if project:
        project = services.projects.resolve(project)
    return bridge(services).folders.pending(project)


@router.post("/api/compute/folders/requests/{request_id}/approve", response_model=FolderRequest)
async def approve_folder_request(
    request_id: str, body: FolderApproval, services: ServicesDep
) -> FolderRequest:
    """The user gives the folder, as asked or only to read. 409 when the request no longer waits,
    or when the gateway cannot look at the folder (then it goes on waiting)."""
    try:
        return await bridge(services).folders.approve(request_id, body.access)
    except (Refused, RequestConflict) as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/api/compute/folders/requests/{request_id}/deny", response_model=FolderRequest)
async def deny_folder_request(
    request_id: str, body: FolderDenial, services: ServicesDep
) -> FolderRequest:
    try:
        return await bridge(services).folders.deny(request_id, body.reason)
    except (Refused, RequestConflict) as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/api/compute/folders", response_model=Folder, status_code=201)
async def share_folder(body: NewFolder, services: ServicesDep) -> Folder:
    """The user gives an agent that has the bridge open a folder it did not ask for."""
    return await bridge(services).folders.share(body)


@router.post("/api/compute/folders/{folder_id}/revoke", response_model=FolderRevoked)
async def revoke_folder(folder_id: str, services: ServicesDep) -> FolderRevoked:
    """Take a folder back; ``running``: the jobs that keep it until they end."""
    return await bridge(services).folders.revoke(folder_id)
