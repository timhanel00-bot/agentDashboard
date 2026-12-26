"""New container images for the dashboard's terok projects.

Agents get current agent programs without this (``programs.py``); an image also brings terok's
own scripts and the system packages up to date. The first project fetches the current releases,
the others share what it built. A task uses the image its container was made from; the agents the
user picks get a fresh container at their next start.

Events: ``terok.update`` (an ``UpdateStatus``) whenever it moves on.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.events import now_iso
from agent_dashboard.runtime.base import RuntimeFailure

log = logging.getLogger(__name__)

EVENT = "terok.update"


class TaskContainer(DomainModel):
    """The container of an agent, and whether a newer image exists for it."""

    running: bool
    # When its image was built.
    image_from: str | None = None
    outdated: bool = False
    # It gets a fresh container at its next start.
    marked: bool = False


class AgentContainer(TaskContainer):
    agent: str
    name: str
    project: str


class UpdateStatus(DomainModel):
    state: Literal["idle", "running", "done", "failed"] = "idle"
    # What it does now, or why it failed.
    detail: str = ""
    # Names of the dashboard's projects whose image is new.
    projects: list[str] = []
    # How many tasks get a fresh container at their next start.
    moved: int = 0
    finished_at: str | None = None


class UpdateService:
    def __init__(self, services: Any) -> None:
        self.services = services
        self.current = UpdateStatus()
        self._task: asyncio.Task | None = None

    def _set(self, **values: Any) -> None:
        self.current = self.current.model_copy(update=values)
        self.services.bus.publish(EVENT, self.current)

    def start(self, runtime: Any, agents: list[Any]) -> UpdateStatus:
        """Build the images, then have ``agents`` move to them; a build that runs is kept."""
        if self._task is None or self._task.done():
            targets = [
                (p.name, p.runtime_binding.target)
                for p in self.services.projects.list()
                if p.runtime_binding.mode == "provisioned" and p.runtime_binding.target
            ]
            if not targets:
                raise RuntimeFailure(
                    "No project has a container image yet. The first start of an agent builds one "
                    "with the current programs."
                )
            self.current = UpdateStatus()
            self._set(state="running", detail="starting")
            self._task = asyncio.get_running_loop().create_task(self._run(runtime, targets, agents))
        return self.current

    async def _run(self, runtime: Any, targets: list[tuple[str, str]], agents: list[Any]) -> None:
        name = ""
        try:
            for n, (name, target) in enumerate(targets):
                head = f"{name} ({n + 1} of {len(targets)})"
                self._set(detail=head)
                await runtime.build_image(
                    target,
                    refresh=n == 0,
                    progress=lambda line, head=head: self._set(detail=f"{head}: {line[:300]}"),
                )
                self._set(projects=[*self.current.projects, name])
            for agent in agents:
                runtime.mark_recreate(agent)
            self._set(moved=len(agents), state="done", detail="", finished_at=now_iso())
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.warning("updating the agent programs of %s failed: %s", name, exc)
            self._set(state="failed", detail=f"{name}: {exc}"[:2000], finished_at=now_iso())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
