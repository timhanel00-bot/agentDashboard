"""Registers ``TerokRuntime`` (PLAN.md 5, 9) when terok is installed. Without terok the runtime
is not registered and ``GET /api/health`` lists the reason under ``failed["runtime.terok"]``.
Set ``TEROK_PATH`` to the ``terok`` command (or ``TEROK_PYTHON`` to its interpreter) to
override discovery; an empty ``TEROK_PYTHON`` disables terok.

Events: ``runtime.progress`` ``{agent, runtime, text}`` carries terok's progress lines while a
long operation (create, start, stop, delete) runs; ``terok.vault`` the vault state (``vault.py``).
"""

from __future__ import annotations

import asyncio
import logging
import shlex
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agent_dashboard import features as features_mod
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.runtime.terok.cli import TerokCli, find_terok_python
from agent_dashboard.runtime.terok.runtime import TerokRuntime
from agent_dashboard.runtime.terok.vault import POLL_S as VAULT_POLL_S
from agent_dashboard.runtime.terok.vault import (
    TerminalUnavailable,
    VaultService,
    VaultStatus,
    open_command_terminal,
    open_terok_terminal,
)
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)
router = APIRouter(tags=["runtimes"])
NOT_INSTALLED = (
    "terok runtime unavailable: switched off (TEROK_PYTHON= or --fake), or not installed"
)


def build_runtime(services: Services) -> TerokRuntime | None:
    python = find_terok_python()
    if python is None:
        return None

    def progress(agent_id: str, text: str) -> None:
        data = {"agent": agent_id, "runtime": "terok", "text": text}
        services.bus.publish("runtime.progress", data)

    runtime = TerokRuntime(services.config, TerokCli(python), on_progress=progress)
    runtime.binding_of = services.projects.binding

    def remember_headless_session(agent_id: str, session_id: str) -> None:
        if agent_id in services.graph.load().nodes:
            services.graph.update_agent(agent_id, session_id=session_id)

    runtime.on_headless_session_id = remember_headless_session

    async def mcp_servers_of(agent) -> list[dict]:
        # The compute bridge's MCP servers for what is offered to the agent (PLAN.md 7.2).
        try:
            bridge = services.get("bridge")
        except LookupError:
            return []
        return await bridge.mcp_servers(agent)

    runtime.mcp_servers_of = mcp_servers_of
    return runtime


def vault(services: Services) -> VaultService:
    return services.get("terok_vault")


def register(services: Services) -> None:
    service = VaultService(services)
    services.provide("terok_vault", service)

    async def on_start_failed(agent_id: str, message: str) -> None:
        service.note_locked(message)

    services.sessions.on_start_failed.append(on_start_failed)
    runtime = build_runtime(services)
    if runtime is None:
        log.info(NOT_INSTALLED)
        features_mod.FAILED["runtime.terok"] = NOT_INSTALLED
        return
    services.runtimes.register(runtime)


def _runtime(services: Services) -> TerokRuntime | None:
    try:
        runtime = services.runtimes.get("terok")
    except KeyError:
        return None
    return runtime if isinstance(runtime, TerokRuntime) else None


async def startup(services: Services) -> None:
    runtime = _runtime(services)
    if runtime is not None and runtime.cli is not None:
        # Fill the project list for describe() without delaying app startup.
        asyncio.get_running_loop().create_task(runtime.refresh_projects(force=True))


async def refresh_projects(services: Services) -> None:
    while True:
        await asyncio.sleep(60)
        runtime = _runtime(services)
        if runtime is not None:
            try:
                await runtime.refresh_projects(force=True)
            except Exception:
                log.exception("refreshing terok projects failed")


async def poll_vault(services: Services) -> None:
    """While the vault is known locked, notice an unlock done in the user's own terminal."""
    while True:
        await asyncio.sleep(VAULT_POLL_S)
        if _runtime(services) is None:
            continue
        try:
            await vault(services).poll_once()
        except Exception:
            log.exception("checking the terok vault failed")


async def shutdown(services: Services) -> None:
    vault(services).stop()


background_tasks = [refresh_projects, poll_vault]


@router.get("/api/runtimes/terok/vault", response_model=VaultStatus)
async def vault_status(services: ServicesDep) -> VaultStatus:
    """The vault's lock state, from ``terok vault status --json`` (read only)."""
    if _runtime(services) is None:
        return VaultStatus(state="unknown", detail="terok is not available")
    return await vault(services).status()


@router.post("/api/runtimes/terok/vault/unlock", response_model=VaultStatus)
async def vault_unlock(services: ServicesDep) -> VaultStatus:
    """Open a terminal window on the desktop running ``terok vault unlock``; the user types
    the passphrase there, never into the dashboard. No parameters; 409 when no terminal can be
    opened (the message names the command to run)."""
    if _runtime(services) is None:
        raise HTTPException(400, "terok is not available")
    return await vault(services).unlock()


class ProviderAuthRequest(BaseModel):
    project_id: str | None = None
    agent_id: str | None = None


@router.post("/api/runtimes/terok/auth/{provider}", status_code=204)
async def authenticate_provider(
    provider: Literal["claude", "codex", "opencode", "blablador", "kisski", "openrouter", "opper"],
    body: ProviderAuthRequest,
    services: ServicesDep,
) -> None:
    """Open Terok's own interactive sign-in with the chosen credential scope."""
    runtime = _runtime(services)
    if runtime is None:
        raise HTTPException(400, "terok is not available")
    if provider == "opencode":
        if body.agent_id is None:
            raise HTTPException(422, "Select a running Terok agent for OpenCode sign-in.")
        agent = services.graph.get_agent(body.agent_id)
        if agent.runtime != "terok" or (body.project_id and body.project_id != agent.project):
            raise HTTPException(409, "Select a Terok agent in the current project.")
        command = await runtime.opencode_login_command(agent)
        try:
            await open_command_terminal("Sign in to OpenCode", "Sign-in failed.", *command)
        except TerminalUnavailable as exc:
            raise HTTPException(
                409, f"Could not open a terminal: {exc}. Run {shlex.join(command)!r} in a terminal."
            ) from exc
        return
    args = ["auth", provider]
    if body.project_id is not None:
        binding = services.projects.get(body.project_id).runtime_binding
        if binding.status != "ready" or not binding.target:
            raise HTTPException(409, "Connect the dashboard project to Terok before signing in.")
        args.extend(("--project", binding.target))
    title = shlex.join(["terok", *args])
    try:
        await open_terok_terminal(title, "Sign-in failed.", *args)
    except TerminalUnavailable as exc:
        raise HTTPException(
            409, f"Could not open a terminal: {exc}. Run {title!r} in a terminal."
        ) from exc


@router.post("/api/agents/{agent_id}/open-terminal", status_code=204)
async def open_agent_terminal(agent_id: str, services: ServicesDep) -> None:
    """A shell in the agent's workspace, inside its container, in a terminal window on this
    computer."""
    agent = services.graph.get_agent(agent_id)
    runtime = _runtime(services)
    if runtime is None or agent.runtime != "terok":
        raise HTTPException(409, "Only terok agents have a container to open a terminal in.")
    try:
        command = await runtime.shell_command(agent)
    except RuntimeFailure as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        await open_command_terminal(agent.name, "The shell ended with an error.", *command)
    except TerminalUnavailable as exc:
        raise HTTPException(
            409, f"Could not open a terminal: {exc}. Run {shlex.join(command)!r} in a terminal."
        ) from exc


class LinkPreviewRequest(BaseModel):
    source: str


@router.post("/api/runtimes/terok/agents/{agent_id}/link-preview")
async def link_preview(agent_id: str, body: LinkPreviewRequest, services: ServicesDep) -> dict:
    """What a link embed would change in the agent's terok project (PLAN.md 9.5)."""
    from pathlib import Path

    runtime = _runtime(services)
    agent = services.graph.get_agent(agent_id)
    if runtime is None or agent.runtime != "terok":
        raise HTTPException(400, "agent does not run on terok")
    return runtime.link_preview(agent, Path(body.source))
