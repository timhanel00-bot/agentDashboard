"""Dashboard projects (PLAN.md 11.3): one dashboard each, shown as tabs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.settings import Settings, SettingsOverrides

BindingMode = Literal["provisioned", "adopted"]
BindingStatus = Literal["none", "provisioning", "ready", "failed"]


class RuntimeBinding(DomainModel):
    """Where the agents of a project run, for runtimes that need a backend object per project
    (terok: one terok project). Empty until the runtime provisions one or the user adopts one."""

    # The backend object (terok: the terok project name), or null before provisioning.
    target: str | None = None
    # ``provisioned`` (created by the dashboard, deleted with the project) or ``adopted``
    # (an existing one the user chose, never deleted by the dashboard).
    mode: BindingMode | None = None
    status: BindingStatus = "none"
    # Latest progress line while provisioning, the reason after a failure.
    detail: str = ""
    # The compute bridge's read-only mounts are in the provisioned terok project's
    # ``run.podman_args`` (PLAN.md 7.2, WP-E2); kept when the project is provisioned again.
    bridge: bool = False


class Project(DomainModel):
    id: str
    name: str
    order: int = 0
    # Runtime of the project's agents; null means the dashboard default (terok when available,
    # else the fake runtime). An agent may still be put on another runtime kind (advanced).
    runtime: str | None = None
    runtime_binding: RuntimeBinding = Field(default_factory=RuntimeBinding)
    created_at: str = ""
    # The project's own values for dashboard-wide settings; null ones are inherited.
    settings: SettingsOverrides = Field(default_factory=SettingsOverrides)

    @model_validator(mode="before")
    @classmethod
    def _migrate_bridge_targets(cls, data: Any) -> Any:
        """Projects stored before the dashboard-wide value had ``bridge_targets`` of their own;
        an empty list meant "nothing chosen", so it inherits now."""
        if isinstance(data, dict) and "bridge_targets" in data:
            data = dict(data)
            old = data.pop("bridge_targets")
            settings = data.get("settings") or {}
            if old and isinstance(settings, dict) and settings.get("bridge_targets") is None:
                data["settings"] = {**settings, "bridge_targets": old}
        return data


class ProjectView(Project):
    """A project as the API returns it, with what is derived."""

    # The runtime the project's new agents get (``runtime`` or the dashboard default).
    effective_runtime: str
    # The dashboard-wide settings with the project's overrides applied.
    effective_settings: Settings
    agents: int
    nodes: int


class ProjectCreate(DomainModel):
    name: str | None = None
    runtime: str | None = None
    # Overrides to start with; by default the project inherits every dashboard-wide setting.
    settings: SettingsOverrides = Field(default_factory=SettingsOverrides)


class ProjectPatch(DomainModel):
    name: str | None = None
    order: int | None = None
    # "" resets to the dashboard default.
    runtime: str | None = None
    # Replaces all overrides.
    settings: SettingsOverrides | None = None


class ProjectOrder(DomainModel):
    ids: list[str]


class BindingRequest(DomainModel):
    """Adopt an existing backend object (terok project) instead of a provisioned one, or go
    back to a provisioned one (``target`` null)."""

    target: str | None = None
    # The user confirmed the change the preview described.
    confirm: bool = False


class BindingPreview(DomainModel):
    # True when nothing changed yet because the user must confirm ``text`` first.
    needs_confirmation: bool
    text: str = ""
    project: ProjectView | None = None


class BindingTarget(DomainModel):
    name: str
    # Created by the dashboard (deleted with its project).
    owned: bool = False


class ProjectDeletePreview(DomainModel):
    agents: int
    nodes: int
    # What deleting would remove outside the dashboard (a provisioned terok project), or "".
    runtime_cleanup: str = ""
