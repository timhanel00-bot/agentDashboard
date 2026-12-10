"""The services container every feature package receives.

In a route::

    from agent_dashboard.services import ServicesDep

    @router.get("/api/things")
    async def list_things(services: ServicesDep): ...

In hooks: ``register(services)``, ``startup(services)``, background tasks ``task(services)``.

A package that offers a service to other packages publishes it with
``services.provide("messaging", obj)``; consumers call ``services.get("messaging")`` at request
or hook time (never at import time, the provider may register later).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, Request, WebSocket

from agent_dashboard.config import Config
from agent_dashboard.events import EventBus
from agent_dashboard.graph.service import GraphService
from agent_dashboard.projects.service import ProjectService
from agent_dashboard.runtime import RuntimeRegistry
from agent_dashboard.sessions.service import SessionService
from agent_dashboard.settings.service import SettingsService
from agent_dashboard.store import Store


@dataclass
class Services:
    config: Config
    store: Store
    bus: EventBus
    graph: GraphService
    runtimes: RuntimeRegistry
    sessions: SessionService
    projects: ProjectService
    settings: SettingsService
    extras: dict[str, Any] = field(default_factory=dict)

    def provide(self, name: str, service: Any) -> None:
        if name in self.extras:
            raise ValueError(f"service {name!r} already provided")
        self.extras[name] = service

    def get(self, name: str) -> Any:
        try:
            return self.extras[name]
        except KeyError:
            raise LookupError(f"service {name!r} is not provided (package missing?)") from None


def build_services(config: Config) -> Services:
    config.ensure_dirs()
    store = Store(config.db_path)
    store.migrate()
    bus = EventBus()
    graph = GraphService(store, bus)
    runtimes = RuntimeRegistry(default=config.default_runtime)
    settings = SettingsService(store, bus, config)
    sessions = SessionService(store, bus, graph, runtimes)
    projects = ProjectService(store, bus, graph, runtimes, settings)
    projects.ensure_ready()  # the user is always in a project; older data moves into one
    sessions.projects = projects
    return Services(
        config=config,
        store=store,
        bus=bus,
        graph=graph,
        runtimes=runtimes,
        sessions=sessions,
        projects=projects,
        settings=settings,
    )


def get_services(request: Request) -> Services:
    return request.app.state.services


def get_services_ws(websocket: WebSocket) -> Services:
    return websocket.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]
