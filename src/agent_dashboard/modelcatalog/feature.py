"""Models and effort (PLAN.md 11.11): the catalogue at ``GET /api/models``, learning from live
sessions, and switching a running agent to its stored model and effort."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.modelcatalog import operations  # noqa: F401 - registers the operations
from agent_dashboard.modelcatalog.catalogue import Catalogue, ModelCatalogue, Vendor
from agent_dashboard.runtime.providers import Provider, Providers
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)
router = APIRouter(tags=["models"])

NEXT_START = "applies at the next start"


class ModelService:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.catalogue = Catalogue(
            user_file=services.config.config_dir / "models.yml",
            learned_file=services.config.state_dir / "models-learned.json",
        )
        self.providers = Providers(services.config.config_dir / "providers.json")

    def learn(self, agent: AgentNode) -> None:
        session = self.services.sessions.session(agent.id)
        report = session.model_report() if session is not None else None
        if report is None or agent.session_cli != agent.agent_cli:
            return
        try:
            self.catalogue.learn(agent.agent_cli, report, agent.model)
            self.services.bus.publish("models.updated", {"provider": agent.agent_cli})
        except OSError:
            log.exception("could not remember the models of %s", agent.agent_cli)

    async def on_started(self, agent: AgentNode) -> None:
        self.learn(agent)
        # The stages it reported may fit a thinking level better (at the next start).
        from agent_dashboard.settings import inherit  # noqa: PLC0415

        inherit.reapply(self.services, agent.project)

    async def apply(self, agent_id: str) -> ModelApplyResult:
        """Switch the running session of ``agent_id`` to the agent's stored model and effort."""
        agent = self.services.graph.get_agent(agent_id)
        session = self.services.sessions.session(agent_id)
        if session is None:
            return ModelApplyResult(applied=False, detail=f"not running; {NEXT_START}")
        if agent.session_cli != agent.agent_cli:
            await self.services.sessions.switch_provider(agent_id)
            return ModelApplyResult(
                applied=True, detail=f"Started a new {agent.agent_cli} session."
            )
        try:
            applied = await session.set_model(agent.model, agent.effort)
        except Exception as exc:  # noqa: BLE001 - a failed switch leaves the session as it was
            log.warning("switching the model of %s failed: %s", agent_id, exc)
            applied = False
        self.learn(agent)
        if applied:
            return ModelApplyResult(applied=True, detail="applied to the running session")
        return ModelApplyResult(
            applied=False, detail=f"the running session cannot switch; {NEXT_START}"
        )


class ModelApplyResult(DomainModel):
    applied: bool
    detail: str


def register(services: Services) -> None:
    models = ModelService(services)
    services.provide("models", models)
    services.sessions.on_started.append(models.on_started)


@router.get("/api/models", response_model=ModelCatalogue)
async def get_models(services: ServicesDep) -> ModelCatalogue:
    """Per vendor (agent CLI): its models and the effort stages each accepts. The CLI default
    is not listed; clients offer it, and free text for a model the list lacks."""
    models: ModelService = services.get("models")
    catalogue = models.catalogue.get()
    existing = {vendor.id: vendor for vendor in catalogue.vendors}
    for provider in models.providers.all().values():
        vendor = existing.get(provider.id)
        if vendor is None:
            catalogue.vendors.append(Vendor(id=provider.id, name=provider.name))
        elif vendor.name == vendor.id:  # known only from what its sessions reported
            vendor.name = provider.name
    return catalogue


@router.get("/api/providers", response_model=list[Provider])
async def list_providers(services: ServicesDep) -> list[Provider]:
    return list(services.get("models").providers.all().values())


@router.post("/api/providers", response_model=Provider, status_code=201)
async def add_provider(provider: Provider, services: ServicesDep) -> Provider:
    try:
        services.get("models").providers.add(provider)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return provider


@router.post("/api/agents/{agent_id}/model/apply", response_model=ModelApplyResult)
async def apply_model(agent_id: str, services: ServicesDep) -> ModelApplyResult:
    """Apply the saved provider, model and effort to a running agent."""
    return await services.get("models").apply(agent_id)
