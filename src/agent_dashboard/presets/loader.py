"""Preset loading (PLAN.md section 6.2).

A preset is a directory ``<id>/`` with ``preset.yml``, ``instructions.md`` and, if it has one,
``logo.svg`` or ``logo.png``. Built-in presets live in the project's ``presets/``; user presets in
``<config>/presets/`` override them by id.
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
from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.graph import RankName
from agent_dashboard.domain.thinking import Thinking, level_of
from agent_dashboard.presets.logo import logo_file
from agent_dashboard.resources import resource

log = logging.getLogger(__name__)

BUILTIN_PRESETS = resource("presets")
# The user's order of the palette, in the directory of the user presets. ``BLANK`` is the entry
# for an agent without a preset; no preset can have that id.
ORDER_FILE = "order.yml"
BLANK = ":blank"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class PresetFileEntry(BaseModel):
    """One host file or folder of a preset, placed into each new agent like an embed of the
    Files tab (PLAN.md 7.1, 11.19)."""

    model_config = ConfigDict(extra="forbid")

    # Absolute host path (``~/...`` allowed); checked by the path policy when it is placed.
    path: str = Field(min_length=1, max_length=1000)
    # copy: a copy of the file or folder; clone: a git clone of a repository.
    mode: Literal["copy", "clone"] = "copy"
    # Where it lands (``~/...`` or ``/workspace/...``); null: ``/workspace/embedded/<name>``.
    destination: str | None = Field(None, max_length=1000)
    # Read the host path anew for each agent (a clone you update reaches new agents).
    fresh: bool = True
    # Command run where it landed, e.g. ``./install.sh``.
    run: str = Field("", max_length=2000)

    @field_validator("path")
    @classmethod
    def absolute(cls, value: str) -> str:
        value = value.strip()
        if not (value.startswith("/") or value.startswith("~/")):
            raise ValueError("give an absolute host path or ~/...")
        return value

    @field_validator("destination")
    @classmethod
    def known_destination(cls, value: str | None) -> str | None:
        from agent_dashboard.files.destination import normalise  # noqa: PLC0415

        return normalise(value) if value and value.strip() else None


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
    # Thinking level, the same for every vendor (``domain.thinking``); null: the CLI default.
    # ``effort`` in older files is read as it.
    thinking: Thinking | None = None
    capabilities: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    # File bundles (PLAN.md 11.7) each agent made from the preset gets at task level.
    bundles: list[str] = Field(default_factory=list)
    # Host files and folders each agent made from the preset gets in its own environment
    # (``EmbedService.apply_preset_files``).
    files: list[PresetFileEntry] = Field(default_factory=list, max_length=100)
    wake_interval_s: int = Field(0, ge=0)
    wake_prompt: str = ""
    wake_for_bridges: bool = False
    # Roles of PLAN.md 11.6. ``super_mode`` in older user presets means ``coordinator``.
    coordinator: bool = False
    manager: bool = False
    # Starting values of ``AgentOptions.rank`` and ``AgentOptions.spawns``.
    rank: RankName | None = None
    spawns: list[str] | None = None
    # Starting value of ``AgentOptions.plan_mode``.
    plan_mode: bool = False
    order: int = 100

    @model_validator(mode="before")
    @classmethod
    def _migrate_super_mode(cls, data: Any) -> Any:
        if isinstance(data, dict) and "super_mode" in data:
            data = dict(data)
            data.setdefault("coordinator", bool(data.pop("super_mode")))
        if isinstance(data, dict) and "effort" in data:
            data = dict(data)
            effort = data.pop("effort")
            if level_of(effort):
                data.setdefault("thinking", level_of(effort))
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
    files: list[PresetFileEntry] = Field(default_factory=list)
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
    thinking: Thinking | None = None
    capabilities: list[str]
    skills: list[str]
    bundles: list[str]
    # preset.yml names no CLI or model: new agents inherit them (groups, project, dashboard).
    default_cli: bool = False
    # preset.yml names no thinking level: new agents inherit it.
    default_thinking: bool = False
    wake_interval_s: int
    wake_prompt: str
    wake_for_bridges: bool = False
    coordinator: bool
    manager: bool
    rank: RankName | None = None
    spawns: list[str] | None = None
    plan_mode: bool = False
    order: int
    source: Literal["builtin", "user"]
    # True when a user preset replaces a built-in one with the same id.
    overrides_builtin: bool
    instructions: str
    # Where the logo is served, shown instead of the icon; another URL once the file changes.
    logo: str | None = None
    # What the role (manager, coordinator) brings on top of the preset's own lists (PLAN.md
    # 11.6): capabilities held by the role and skills installed with it. Sorted.
    role_capabilities: list[str] = Field(default_factory=list)
    role_skills: list[str] = Field(default_factory=list)


def role_extras(manager: bool, coordinator: bool) -> tuple[list[str], list[str]]:
    """``(capabilities, skills)`` an agent gets from the role of these flags."""
    from agent_dashboard.capabilities.registry import (  # noqa: PLC0415
        COORDINATOR_CAPABILITIES,
        MANAGER_CAPABILITIES,
    )
    from agent_dashboard.skills.service import ROLE_SKILLS  # noqa: PLC0415

    role = "manager" if manager else "coordinator" if coordinator else "plain"
    held = {"manager": MANAGER_CAPABILITIES, "coordinator": COORDINATOR_CAPABILITIES}
    capabilities = sorted(held.get(role, ()))
    skills = sorted(ROLE_SKILLS.get(role, ([], ""))[0])
    return capabilities, skills


def logo_url(directory: Path, preset_id: str, project: str | None) -> str | None:
    path = logo_file(directory)
    if path is None:
        return None
    stat = path.stat()
    url = f"/api/presets/{preset_id}/logo?v={stat.st_mtime_ns:x}-{stat.st_size:x}"
    return f"{url}&project={project}" if project else url


def load_preset(
    directory: Path, source: Literal["builtin", "user"], project: str | None = None
) -> Preset:
    if not ID_RE.match(directory.name):
        raise ValueError(f"invalid preset id {directory.name!r}")
    raw = yaml.safe_load((directory / "preset.yml").read_text("utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("preset.yml must be a mapping")
    data = PresetFile.model_validate(raw)
    role_capabilities, role_skills = role_extras(data.manager, data.coordinator)
    instructions_path = directory / "instructions.md"
    instructions = instructions_path.read_text("utf-8") if instructions_path.is_file() else ""
    preset_id = f"{project}:{directory.name}" if project else directory.name
    return Preset(
        id=preset_id,
        source=source,
        overrides_builtin=False,
        instructions=instructions,
        logo=logo_url(directory, preset_id, project),
        role_capabilities=role_capabilities,
        role_skills=role_skills,
        default_cli=not data.model_fields_set & {"agent_cli", "model"},
        default_thinking="thinking" not in data.model_fields_set,
        **data.model_dump(),
    )


class PresetLibrary:
    """Reads presets from disk on every call, so edits show up without a restart."""

    def __init__(
        self, user_dir: Path, builtin_dir: Path = BUILTIN_PRESETS, *, project: str | None = None
    ) -> None:
        self.project = project
        # A project preset keeps a distinct id even when its name matches a general preset.
        self.prefix = f"{project}:" if project else ""
        self.user_dir = user_dir
        self.builtin_dir = builtin_dir
        self.errors: dict[str, str] = {}

    def _scan(self, root: Path, source: Literal["builtin", "user"]) -> dict[str, Preset]:
        found: dict[str, Preset] = {}
        if not root.is_dir():
            return found
        for directory in sorted(root.iterdir()):
            # A dot: half written or half deleted (writer.py).
            if directory.name.startswith(".") or not (directory / "preset.yml").is_file():
                continue
            try:
                preset = load_preset(directory, source, self.project)
                found[preset.id] = preset
            except (OSError, ValueError, yaml.YAMLError, ValidationError) as exc:
                key = f"{source}:{directory.name}"
                self.errors[key] = str(exc)
                log.warning("preset %s skipped: %s", key, exc)
        return found

    def all(self) -> list[Preset]:
        self.errors = {}
        presets = {} if self.project else self._scan(self.builtin_dir, "builtin")
        for preset_id, preset in self._scan(self.user_dir, "user").items():
            preset.overrides_builtin = preset_id in presets
            presets[preset_id] = preset
        place = {preset_id: n for n, preset_id in enumerate(self._saved_order())}
        last = len(place)
        return sorted(presets.values(), key=lambda p: (place.get(p.id, last), p.order, p.name))

    def _saved_order(self) -> list[str]:
        try:
            saved = yaml.safe_load((self.user_dir / ORDER_FILE).read_text("utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError, yaml.YAMLError) as exc:
            log.warning("the saved order of the presets is not used: %s", exc)
            return []
        return [str(entry) for entry in saved] if isinstance(saved, list) else []

    def order(self) -> list[str]:
        """The palette's entries from top to bottom. Presets the saved order does not name come
        last; without a saved one the blank agent is second."""
        ids, saved = [p.id for p in self.all()], self._saved_order()
        if self.project:
            return ids
        before = saved[: saved.index(BLANK)] if BLANK in saved else ids[:1]
        ids.insert(len([i for i in before if i in ids]), BLANK)
        return ids

    def get(self, preset_id: str) -> Preset | None:
        return next((p for p in self.all() if p.id == preset_id), None)

    def directory(self, preset: Preset) -> Path:
        root = self.user_dir if preset.source == "user" else self.builtin_dir
        return root / preset.id.removeprefix(self.prefix)

    def ids(self) -> set[str]:
        """Every id in use, also by presets that fail to load."""
        return {
            directory.name
            for root in ([self.user_dir] if self.project else [self.builtin_dir, self.user_dir])
            if root.is_dir()
            for directory in root.iterdir()
        }
