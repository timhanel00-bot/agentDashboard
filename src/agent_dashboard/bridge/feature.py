"""Bridge API (PLAN.md 7.2 and 8) and the state poller that publishes ``bridge.state``."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter

from agent_dashboard.bridge.models import (
    AgentBridge,
    BridgeTargets,
    FactorRequest,
    NewTarget,
    ProjectBridgeRequest,
    ProjectBridgeResult,
    SshHosts,
)
from agent_dashboard.bridge.service import POLL_S, BridgeService
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)

router = APIRouter(tags=["bridge"])


def bridge(services: Services) -> BridgeService:
    return services.get("bridge")


def register(services: Services) -> None:
    service = BridgeService(services)
    services.provide("bridge", service)

    async def on_started(agent: AgentNode) -> None:
        service.task_stopped(agent.id)  # a new start may open the stored targets again
        if agent.runtime == "terok":
            await service.refresh(agent.id)

    async def on_stopped(agent: AgentNode) -> None:
        service.task_stopped(agent.id)

    def on_deleted(event) -> None:  # revoke the deleted agent's clients
        agent_id = (event.data or {}).get("id", "")
        service.forget(agent_id)
        if agent_id:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            task = loop.create_task(service.end_sessions(agent_id))
            pending.add(task)
            task.add_done_callback(pending.discard)

    def on_created(event) -> None:
        # "Open for new agents" (PLAN.md 7.2, WP-E2): agents made by any route other than
        # POST /api/nodes (which applies the project's targets itself), e.g. a preset drop.
        data = event.data if isinstance(event.data, dict) else {}
        if data.get("kind") == "agent":
            service.apply_new_agent_defaults(str(data.get("id", "")))

    pending: set[asyncio.Task] = set()
    services.sessions.on_started.append(on_started)
    services.sessions.on_stopped.append(on_stopped)
    services.bus.subscribe("node.deleted", on_deleted)
    services.bus.subscribe("node.created", on_created)


async def poll_bridges(services: Services) -> None:
    while True:
        await asyncio.sleep(POLL_S)
        try:
            await bridge(services).poll_once()
        except Exception:
            log.exception("bridge poll failed")


background_tasks = [poll_bridges]


@router.get("/api/bridge/targets", response_model=BridgeTargets)
async def bridge_targets(services: ServicesDep, refresh: bool = False) -> BridgeTargets:
    return await bridge(services).targets(refresh=refresh)


@router.post("/api/bridge/setup", response_model=BridgeTargets)
async def set_up_gateway(services: ServicesDep) -> BridgeTargets:
    """Install, configure and start the computeMCP gateway on this host (once per host)."""
    return await bridge(services).set_up_gateway()


@router.post("/api/bridge/targets", response_model=BridgeTargets)
async def add_bridge_target(body: NewTarget, services: ServicesDep) -> BridgeTargets:
    """Add a compute target to the gateway's configuration. It connects when it is ticked. The
    first ``manual`` host answers 409 with ``needs_restart`` unless ``restart_gateway`` is set."""
    return await bridge(services).add_target(body)


@router.delete("/api/bridge/targets/{target}", response_model=BridgeTargets)
async def remove_bridge_target(target: str, services: ServicesDep) -> BridgeTargets:
    """Revoke every agent's client for a target and take it out of the gateway's
    configuration."""
    return await bridge(services).remove_target(target)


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
    """Tick a target. In a dashboard-made project without the bridge mounts this answers 409
    with ``needs_setup``; ``setup`` (the user confirmed) sets the project up first and
    recreates the agent's container (now when it runs), then the target opens."""
    return await bridge(services).open(agent_id, target, setup=setup)


@router.post("/api/agents/{agent_id}/bridge/{target}/factor", response_model=AgentBridge)
async def bridge_factor(
    agent_id: str, target: str, body: FactorRequest, services: ServicesDep
) -> AgentBridge:
    """Log a ticked target with a second factor in (OTP or password typed into the panel). The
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
    """Untick a target: end the agent's sessions and private jobs there and revoke its
    computeMCP client. The target's route stays for other agents."""
    return await bridge(services).close(agent_id, target)
