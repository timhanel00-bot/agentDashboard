"""App factory. Feature packages are discovered (``features.py``); do not add them here."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from agent_dashboard import features as features_mod
from agent_dashboard import ws
from agent_dashboard.config import Config, load_config
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.runtime import RuntimeFailure, UnknownRuntime
from agent_dashboard.security import LoopbackGuard
from agent_dashboard.services import Services, build_services
from agent_dashboard.sessions.service import SessionError

log = logging.getLogger(__name__)


def create_app(config: Config | None = None, exclude_features: set[str] | None = None) -> FastAPI:
    config = config or load_config()
    services = build_services(config)
    features = features_mod.discover_features(exclude_features)
    for feature in features:
        register = feature.hook("register")
        if register:
            register(services)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        tasks: list[asyncio.Task] = []
        started = []
        try:
            for feature in features:
                hook = feature.hook("startup")
                if hook:
                    await hook(services)
                started.append(feature)
            for feature in features:
                for fn in feature.background_tasks:
                    tasks.append(asyncio.create_task(fn(services), name=f"{feature.name}:{fn}"))
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for feature in reversed(started):
                hook = feature.hook("shutdown")
                if hook:
                    try:
                        await hook(services)
                    except Exception:
                        log.exception("shutdown of %s failed", feature.name)
            await services.sessions.shutdown()
            services.store.close()

    app = FastAPI(
        title="agentDashboard",
        version="0.1.0",
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.services = services
    app.state.features = [f.name for f in features]
    app.add_middleware(LoopbackGuard)
    _add_error_handlers(app)

    @app.get("/api/health", tags=["core"])
    async def health() -> dict:
        return {"ok": True, "features": app.state.features, "failed": features_mod.FAILED}

    app.include_router(ws.router)
    for feature in features:
        if feature.router is not None:
            app.include_router(feature.router)
    _mount_frontend(app, config.frontend_dist)
    return app


def get_services(app: FastAPI) -> Services:
    return app.state.services


def _add_error_handlers(app: FastAPI) -> None:
    def handler(status: int):
        async def respond(request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc).strip("'\"")}, status_code=status)

        return respond

    app.add_exception_handler(NotFound, handler(404))
    app.add_exception_handler(GraphError, handler(400))
    app.add_exception_handler(SessionError, handler(409))
    app.add_exception_handler(RuntimeFailure, handler(409))
    app.add_exception_handler(UnknownRuntime, handler(400))


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    """Serve the built frontend with an SPA fallback, if it was built."""
    index = dist / "index.html"
    if not index.is_file():

        @app.get("/", include_in_schema=False)
        async def no_frontend() -> JSONResponse:
            return JSONResponse(
                {"detail": "frontend not built: run `make build` (or use `npm run dev`)"},
                status_code=503,
            )

        return
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.startswith(("api/", "ws")):
            return JSONResponse({"detail": "Not Found"}, status_code=404)  # type: ignore[return-value]
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            return FileResponse(candidate)
        # Always revalidate the page: it names the hashed asset files of the current build, so
        # a cached copy keeps an old frontend after a rebuild.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
