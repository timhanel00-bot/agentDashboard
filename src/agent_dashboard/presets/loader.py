"""Preset loading (PLAN.md section 6.2).

A preset is a directory ``<id>/`` with ``preset.yml`` and ``instructions.md``. Built-in presets
live in the project's ``presets/``; user presets in ``<config>/presets/`` override them by id.
A preset that fails to load is skipped and reported in ``PresetLibrary.errors``.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from agent_dashboard.capabilities.registry import CAPABILITIES
from agent_dashboard.config import PROJECT_ROOT
from agent_dashboard.domain.base import DomainModel

log = logging.getLogger(__name__)

BUILTIN_PRESETS = PROJECT_ROOT / "presets"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class PresetFile(BaseModel):
    """The schema of ``preset.yml``."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    icon: str = "bot"
    colour: str = "slate"
    runtime: str | None = None
    runtime_options: dict[str, Any] = Field(default_factory=dict)
    agent_cli: str = "claude"
    model: str | None = None
    # Effort stage of the model (PLAN.md 11.11); null is the CLI default.
    effort: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    # File bundles (PLAN.md 11.7) each agent made from the preset gets at task level.
    bundles: list[str] = Field(default_factory=list)
    wake_interval_s: int = Field(0, ge=0)
    wake_prompt: str = ""
    # Roles of PLAN.md 11.6. ``super_mode`` in older user presets means ``coordinator``.
    coordinator: bool = False
    manager: bool = False
    # Presets an agent made from this one may create with ``tasks.spawn``; null: any (within
    # its capabilities). ``[worker]`` lets a CI fix agent hand work to plain workers only.
    spawns: list[str] | None = None
    order: int = 100

    @model_validator(mode="before")
    @classmethod
    def _migrate_super_mode(cls, data: Any) -> Any:
        if isinstance(data, dict) and "super_mode" in data:
            data = dict(data)
            data.setdefault("coordinator", bool(data.pop("super_mode")))
        return data

    @field_validator("capabilities")
    @classmethod
    def known_capabilities(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - CAPABILITIES.keys())
        if unknown:
            raise ValueError(f"unknown capabilities {unknown}")
        return sorted(set(value))


class Preset(DomainModel):
    id: str
    name: str
    description: str
    # A lucide icon name.
    icon: str
    # A colour name the UI maps to a token (slate, blue, violet, green, amber, red, teal, ...).
    colour: str
    runtime: str | None
    runtime_options: dict[str, Any]
    agent_cli: str
    model: str | None
    effort: str | None = None
    capabilities: list[str]
    skills: list[str]
    bundles: list[str]
    # preset.yml names no CLI, model or effort: new agents get the project's defaults.
    default_cli: bool = False
    wake_interval_s: int
    wake_prompt: str
    coordinator: bool
    manager: bool
    spawns: list[str] | None = None
    order: int
    source: Literal["builtin", "user"]
    # True when a user preset replaces a built-in one with the same id.
    overrides_builtin: bool
    instructions: str
    # What the role (manager, coordinator) brings on top of the preset's own lists (PLAN.md
    # 11.6): capabilities held by the role and skills installed with it. Sorted.
    role_capabilities: list[str] = Field(default_factory=list)
    role_skills: list[str] = Field(default_factory=list)


def role_extras(manager: bool, coordinator: bool) -> tuple[list[str], list[str]]:
    """``(capabilities, skills)`` an agent gets from the role of these flags."""
    from agent_dashboard.capabilities.registry import MANAGER_CAPABILITIES  # noqa: PLC0415
    from agent_dashboard.skills.service import ROLE_SKILLS  # noqa: PLC0415

    role = "manager" if manager else "coordinator" if coordinator else "plain"
    capabilities = sorted(MANAGER_CAPABILITIES) if manager else []
    skills = sorted(ROLE_SKILLS.get(role, ([], ""))[0])
    return capabilities, skills


def load_preset(directory: Path, source: Literal["builtin", "user"]) -> Preset:
    if not ID_RE.match(directory.name):
        raise ValueError(f"invalid preset id {directory.name!r}")
    raw = yaml.safe_load((directory / "preset.yml").read_text("utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("preset.yml must be a mapping")
    data = PresetFile.model_validate(raw)
    role_capabilities, role_skills = role_extras(data.manager, data.coordinator)
    instructions_path = directory / "instructions.md"
    instructions = instructions_path.read_text("utf-8") if instructions_path.is_file() else ""
    return Preset(
        id=directory.name,
        source=source,
        overrides_builtin=False,
        instructions=instructions,
        role_capabilities=role_capabilities,
        role_skills=role_skills,
        default_cli=not data.model_fields_set & {"agent_cli", "model", "effort"},
        **data.model_dump(),
    )


class PresetLibrary:
    """Reads presets from disk on every call, so edits show up without a restart."""

    def __init__(self, user_dir: Path, builtin_dir: Path = BUILTIN_PRESETS) -> None:
        self.user_dir = user_dir
        self.builtin_dir = builtin_dir
        self.errors: dict[str, str] = {}

    def _scan(self, root: Path, source: Literal["builtin", "user"]) -> dict[str, Preset]:
        found: dict[str, Preset] = {}
        if not root.is_dir():
            return found
        for directory in sorted(root.iterdir()):
            if not (directory / "preset.yml").is_file():
                continue
            try:
                found[directory.name] = load_preset(directory, source)
            except (OSError, ValueError, yaml.YAMLError, ValidationError) as exc:
                key = f"{source}:{directory.name}"
                self.errors[key] = str(exc)
                log.warning("preset %s skipped: %s", key, exc)
        return found

    def all(self) -> list[Preset]:
        self.errors = {}
        presets = self._scan(self.builtin_dir, "builtin")
        for preset_id, preset in self._scan(self.user_dir, "user").items():
            preset.overrides_builtin = preset_id in presets
            presets[preset_id] = preset
        return sorted(presets.values(), key=lambda p: (p.order, p.name))

    def get(self, preset_id: str) -> Preset | None:
        return next((p for p in self.all() if p.id == preset_id), None)
