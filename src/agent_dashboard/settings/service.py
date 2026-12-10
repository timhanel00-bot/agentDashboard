"""``services.settings``: the dashboard-wide settings (one row) and what a project gets."""

from __future__ import annotations

from typing import Any

from agent_dashboard.config import Config
from agent_dashboard.domain.projects import Project
from agent_dashboard.domain.settings import Settings
from agent_dashboard.events import EventBus
from agent_dashboard.store import Store, dumps

GENERAL = "general"


class SettingsService:
    def __init__(self, store: Store, bus: EventBus, config: Config) -> None:
        self.store = store
        self.bus = bus
        self.config = config

    def general(self) -> Settings:
        """The stored settings, or the defaults of ``config.yml`` until the user saved some."""
        row = self.store.query_one("SELECT data FROM settings WHERE key=?", [GENERAL])
        if row is not None:
            return Settings.model_validate_json(row["data"])
        return Settings(
            autocompact_tokens=self.config.context_cap_tokens,
            unrestricted=self.config.default_unrestricted,
        )

    def save(self, settings: Settings) -> Settings:
        self.store.execute(
            "INSERT OR REPLACE INTO settings(key, data) VALUES(?, ?)",
            [GENERAL, dumps(settings.model_dump(mode="json"))],
        )
        self.bus.publish("settings.updated", settings)
        return settings

    def of(self, project: Project) -> Settings:
        return project.settings.apply(self.general())

    def for_project(self, project_id: str) -> Settings:
        row = self.store.query_one("SELECT data FROM projects WHERE id=?", [project_id])
        if row is None:
            return self.general()
        return self.of(Project.model_validate_json(row["data"]))

    def agent_defaults(self, project_id: str, runtime: str) -> dict[str, Any]:
        """``agent_cli``, ``model`` and ``effort`` of a new agent that names none of them."""
        settings = self.for_project(project_id)
        if settings.agent_cli == "claude-api" and runtime != "terok":
            return {"agent_cli": "claude", "model": None, "effort": None}  # needs terok
        return settings.model_dump(include={"agent_cli", "model", "effort"})
