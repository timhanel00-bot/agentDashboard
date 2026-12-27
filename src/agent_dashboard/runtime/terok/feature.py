"""Registers ``TerokRuntime`` (PLAN.md 5, 9) when terok is installed. Without terok the runtime
is not registered and ``GET /api/health`` lists the reason under ``failed["runtime.terok"]``.
Set ``TEROK_PATH`` to the ``terok`` command (or ``TEROK_PYTHON`` to its interpreter) to
override discovery; an empty ``TEROK_PYTHON`` disables terok.

Events: ``runtime.progress`` ``{agent, runtime, text}`` carries terok's progress lines while a
long operation (create, start, stop, delete) runs; ``terok.vault`` the vault state (``vault.py``);
``terok.update`` a build of new images (``updates.py``); ``terok.programs`` the agent programs
and their updates (``programs.py``).
"""

from __future__ import annotations

import asyncio
import logging
import shlex
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agent_dashboard import features as features_mod
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.runtime.terok.cli import TerokCli, find_terok_python, terok_command
from agent_dashboard.runtime.terok.programs import ProgramService, ProgramStatus
from agent_dashboard.runtime.terok.runtime import TerokRuntime
from agent_dashboard.runtime.terok.updates import AgentContainer, UpdateService, UpdateStatus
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
SIGN_IN = "signin"  # the attention kind
SIGN_IN_WATCH_S = 2
SIGN_IN_LIMIT_S = 3600  # a sign-in window that stays open longer is not watched any more
NO_VAULT = "terok's sign-in service did not start"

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
    runtime.programs_of = services.get("terok_programs").for_session
    return runtime


def vault(services: Services) -> VaultService:
    return services.get("terok_vault")


def register(services: Services) -> None:
    service = VaultService(services)
    services.provide("terok_vault", service)

    async def on_start_failed(agent_id: str, message: str) -> None:
        service.note_locked(message)

    async def on_turn_result(agent_id: str, message: str) -> None:
        """An expired sign-in stops every agent of the provider: say so where the user looks."""
        agent = services.graph.get_agent(agent_id)
        try:
            attention = services.get("attention")
        except LookupError:
            return
        if not message:
            attention.resolve_for_agent(agent_id, SIGN_IN)
        elif agent.runtime == "terok" and "authentication required" in message.lower():
            attention.raise_item(
                agent_id,
                SIGN_IN,
                f"The sign-in of {agent.agent_cli} is missing or has expired. Every agent that "
                "uses it stops until you sign in again; then send the prompt once more.",
            )

    async def check_services(agent: AgentNode) -> None:
        """terok only warns on its console when its sign-in service did not start; without it
        the agent waits for an answer that never comes."""
        runtime = _runtime(services)
        if runtime is None:
            return
        try:
            found = await runtime.missing_services(agent)
            attention = services.get("attention")
        except (RuntimeFailure, LookupError) as exc:
            log.info("the services of %s were not checked: %s", agent.id, exc)
            return
        for item in attention.list(agent=agent.id):
            if item.kind == "error" and item.summary.startswith(NO_VAULT):
                attention.resolve(item.id)
        if "vault" in (found.get("missing") or []):
            why = f" {found['why']}" if found.get("why") else ""
            more = f" (more in {found['log']})" if found.get("log") else ""
            attention.raise_item(
                agent.id,
                "error",
                f"{NO_VAULT}, so accounts and API keys that terok keeps do not work for this "
                f"agent.{why}{more}",
            )

    async def on_started(agent: AgentNode) -> None:
        if agent.runtime == "terok":
            task = asyncio.create_task(check_services(agent))  # it may wait for the services
            checks.add(task)
            task.add_done_callback(checks.discard)

    checks: set[asyncio.Task] = set()
    services.sessions.on_started.append(on_started)
    services.sessions.on_start_failed.append(on_start_failed)
    services.sessions.on_turn_result.append(on_turn_result)
    services.provide("terok_updates", UpdateService(services))
    programs = ProgramService(services)
    services.provide("terok_programs", programs)
    for kind in ("node.created", "node.updated", "node.deleted"):
        services.bus.subscribe(kind, programs.on_node)
    services.provide("terok_sign_in", SignInWatch(services))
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


async def look_for_programs(services: Services) -> None:
    """Check once at startup without delaying the dashboard."""
    if _runtime(services) is None:
        return
    try:
        await services.get("terok_programs").check()
    except RuntimeFailure as exc:
        log.warning("%s", exc)
    except Exception:
        log.exception("looking for new agent programs failed")


async def shutdown(services: Services) -> None:
    vault(services).stop()
    services.get("terok_programs").stop()
    services.get("terok_sign_in").stop()
    services.get("terok_updates").stop()


background_tasks = [refresh_projects, poll_vault, look_for_programs]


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


@router.post("/api/runtimes/terok/setup", status_code=204)
async def set_up_terok(services: ServicesDep) -> None:
    """Open a terminal window running ``terok setup``, which repairs terok's own files (after a
    terok update, or when another terok changed them)."""
    if _runtime(services) is None:
        raise HTTPException(400, "terok is not available")
    try:
        await open_terok_terminal("terok setup", "The setup failed.", "setup")
    except TerminalUnavailable as exc:
        raise HTTPException(
            409, f"Could not open a terminal: {exc}. Run `{terok_command()} setup` in a terminal."
        ) from exc


class UpdateRequest(BaseModel):
    # Agents that get a fresh container from the new image at their next start.
    agents: list[str] = []


@router.get("/api/runtimes/terok/update", response_model=UpdateStatus)
async def update_status(services: ServicesDep) -> UpdateStatus:
    return services.get("terok_updates").current


@router.post("/api/runtimes/terok/update", response_model=UpdateStatus, status_code=202)
async def rebuild_images(body: UpdateRequest, services: ServicesDep) -> UpdateStatus:
    """Build the images of the dashboard's terok projects again with everything in them current;
    takes minutes and goes on in the background."""
    runtime = _runtime(services)
    if runtime is None:
        raise HTTPException(400, "terok is not available")
    try:
        agents = [services.graph.get_agent(i) for i in dict.fromkeys(body.agents)]
        known = await runtime.containers(agents)
        if missing := [a.name for a in agents if a.id not in known]:
            raise RuntimeFailure(f"no container of the dashboard's: {', '.join(missing)}")
        return services.get("terok_updates").start(runtime, agents)
    except RuntimeFailure as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/runtimes/terok/containers", response_model=list[AgentContainer])
async def agent_containers(services: ServicesDep) -> list[AgentContainer]:
    """The containers of all agents, and which of them have a newer image."""
    runtime = _runtime(services)
    if runtime is None:
        raise HTTPException(400, "terok is not available")
    nodes = services.graph.load().nodes.values()
    agents = {n.id: n for n in nodes if isinstance(n, AgentNode) and n.runtime == "terok"}
    found = await runtime.containers(list(agents.values()))
    return [
        AgentContainer(agent=i, name=agents[i].name, project=agents[i].project, **c.model_dump())
        for i, c in found.items()
    ]


@router.get("/api/runtimes/terok/containers/{agent_id}/files", response_model=list[str])
async def agent_container_files(agent_id: str, services: ServicesDep) -> list[str]:
    """Files and folders the agent keeps only in its container; they are copied into its
    workspace before it gets a fresh one. Can take a minute."""
    runtime = _runtime(services)
    if runtime is None:
        raise HTTPException(400, "terok is not available")
    try:
        return await runtime.own_files(services.graph.get_agent(agent_id))
    except RuntimeFailure as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/runtimes/terok/programs", response_model=list[ProgramStatus])
async def agent_programs(services: ServicesDep) -> list[ProgramStatus]:
    """Agent programs the dashboard can update: what agents use and the newest release."""
    return services.get("terok_programs").status() if _runtime(services) else []


@router.post("/api/runtimes/terok/programs/check", response_model=list[ProgramStatus])
async def check_agent_programs(services: ServicesDep) -> list[ProgramStatus]:
    """Look for new releases now."""
    if _runtime(services) is None:
        raise HTTPException(400, "terok is not available")
    try:
        return await services.get("terok_programs").check()
    except RuntimeFailure as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/api/runtimes/terok/programs/{provider}/{action}", response_model=list[ProgramStatus])
async def change_agent_program(
    provider: str, action: Literal["update", "discard", "previous"], services: ServicesDep
) -> list[ProgramStatus]:
    """``update``: fetch the newest release in the background; agents use it from their next
    start on. ``discard``: do not ask about this release again. ``previous``: go back to the
    release before the current one."""
    runtime, programs = _runtime(services), services.get("terok_programs")
    if runtime is None:
        raise HTTPException(400, "terok is not available")
    try:
        if action == "discard":
            return programs.discard(provider)
        if action == "previous":
            return programs.go_back(provider)
        return programs.update(provider, await runtime.any_image())
    except RuntimeFailure as exc:
        raise HTTPException(409, str(exc)) from exc


class SignInWatch:
    """Notices when a sign-in window ended well and closes what asked for that sign-in."""

    def __init__(self, services: Services) -> None:
        self.services = services
        self._tasks: dict[str, asyncio.Task] = {}

    def begin(self, provider: str) -> Path:
        """The file that the window has to create at the end."""
        self.stop(provider)
        done = self.services.config.state_dir / f"signed-in-{provider}"
        done.unlink(missing_ok=True)
        self._tasks[provider] = asyncio.get_running_loop().create_task(self._wait(provider, done))
        return done

    async def _wait(self, provider: str, done: Path) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SIGN_IN_LIMIT_S
        while loop.time() < deadline:
            await asyncio.sleep(SIGN_IN_WATCH_S)
            if done.exists():
                done.unlink(missing_ok=True)
                self.clear(provider)
                return

    def clear(self, provider: str) -> None:
        attention = self.services.get("attention")
        for node in self.services.graph.load().nodes.values():
            if isinstance(node, AgentNode) and node.agent_cli == provider:
                attention.resolve_for_agent(node.id, SIGN_IN)

    def stop(self, provider: str | None = None) -> None:
        for name in [provider] if provider else list(self._tasks):
            if task := self._tasks.pop(name, None):
                task.cancel()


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
            done = services.get("terok_sign_in").begin(provider)
            await open_command_terminal(
                "Sign in to OpenCode", "Sign-in failed.", *command, done=done
            )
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
        done = services.get("terok_sign_in").begin(provider)
        await open_terok_terminal(title, "Sign-in failed.", *args, done=done)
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
    runtime = _runtime(services)
    agent = services.graph.get_agent(agent_id)
    if runtime is None or agent.runtime != "terok":
        raise HTTPException(400, "agent does not run on terok")
    return runtime.link_preview(agent, Path(body.source))
