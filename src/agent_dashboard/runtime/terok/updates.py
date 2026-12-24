"""Newer agent programs (Claude Code, Codex, ...) in the images of the dashboard's terok projects.

They are part of each project's container image, so an update is a build: the first project
fetches the current releases, the others share what it built. A task uses the image its container
was made from; with ``move`` the existing ones get a fresh container at their next start.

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

    def start(self, runtime: Any, move: bool) -> UpdateStatus:
        """Begin an update; one that runs already is kept."""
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
            self._task = asyncio.get_running_loop().create_task(self._run(runtime, targets, move))
        return self.current

    async def _run(self, runtime: Any, targets: list[tuple[str, str]], move: bool) -> None:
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
                moved = runtime.move_tasks(target) if move else 0
                self._set(projects=[*self.current.projects, name], moved=self.current.moved + moved)
            self._set(state="done", detail="", finished_at=now_iso())
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.warning("updating the agent programs of %s failed: %s", name, exc)
            self._set(state="failed", detail=f"{name}: {exc}"[:2000], finished_at=now_iso())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
