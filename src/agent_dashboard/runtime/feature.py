"""Registers the FakeRuntime and serves ``GET /api/runtimes`` and the runtime setup steps.

Other runtimes register from their own ``runtime/<name>/feature.py``::

    def register(services):
        services.runtimes.register(TerokRuntime(services.config))

Setup steps (PLAN.md 7.1): before an agent can start, its runtime may need a change outside
the agent that the user confirms first (for terok: the shared folder mount in the project's
``run.podman_args``). ``GET /api/agents/{id}/runtime-setup`` lists them, ``POST`` applies the
confirmed ones and returns what is still pending. Starting an agent with pending steps fails.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from agent_dashboard.runtime.base import RuntimeInfo, SetupStep
from agent_dashboard.runtime.fake import FakeRuntime
from agent_dashboard.services import Services, ServicesDep

router = APIRouter(tags=["runtimes"])


class SetupConfirm(BaseModel):
    # Step ids, plus ``second_confirmation`` ids for projects the dashboard did not create.
    confirm: list[str] = Field(default_factory=list, max_length=20)


def register(services: Services) -> None:
    services.runtimes.register(FakeRuntime(services.config))


@router.get("/api/runtimes", response_model=list[RuntimeInfo])
async def list_runtimes(services: ServicesDep) -> list[RuntimeInfo]:
    return services.runtimes.describe()


@router.get("/api/agents/{agent_id}/runtime-setup", response_model=list[SetupStep])
async def runtime_setup(agent_id: str, services: ServicesDep) -> list[SetupStep]:
    agent = services.graph.get_agent(agent_id)
    return await services.runtimes.get(agent.runtime).pending_setup(agent)


@router.post("/api/agents/{agent_id}/runtime-setup", response_model=list[SetupStep])
async def apply_runtime_setup(
    agent_id: str, body: SetupConfirm, services: ServicesDep
) -> list[SetupStep]:
    agent = services.graph.get_agent(agent_id)
    return await services.runtimes.get(agent.runtime).apply_setup(agent, body.confirm)
