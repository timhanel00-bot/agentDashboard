"""Provides the ``shared`` service (``SharedFolders``: which shared folder an agent sees,
PLAN.md 7.1) and installs ``bin/anet`` in each folder.

The skills package publishes the skill repository into it; runtimes create link embeds in it.
"""

from __future__ import annotations

from pathlib import Path

from agent_dashboard.events import Event
from agent_dashboard.services import Services
from agent_dashboard.shared.folder import SharedFolders

ANET_SOURCE = Path(__file__).resolve().parent.parent / "agentside" / "anet.py"


def register(services: Services) -> None:
    folders = SharedFolders(services.config)
    for project in services.projects.list():
        folders.prepare(project.id, ANET_SOURCE)
    services.provide("shared", folders)

    def on_project(event: Event) -> None:
        project_id = (event.data or {}).get("id") if isinstance(event.data, dict) else None
        if project_id is None and hasattr(event.data, "id"):
            project_id = event.data.id
        if not project_id:
            return
        if event.type == "project.created":
            folders.prepare(project_id, ANET_SOURCE)
            skills = services.extras.get("skills")
            if skills is not None:
                try:
                    skills.publish()
                except Exception:  # noqa: BLE001 - published again at every agent start
                    pass
        elif event.type == "project.deleted":
            folders.remove_project(project_id)

    services.bus.subscribe("project", on_project)
