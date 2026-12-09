"""Skill API models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from agent_dashboard.domain.base import DomainModel


class Skill(DomainModel):
    name: str
    description: str
    # Paths relative to the skill directory, SKILL.md first.
    files: list[str]
    # Time of the last recorded change, null for a skill that was never changed here.
    updated_at: str | None
    revisions: int
    # Size (PLAN.md 11.3): words of the SKILL.md body, the soft limit, and whether it is above.
    words: int
    soft_limit: int
    over_limit: bool


class SkillDetail(Skill):
    content: str


class SkillFile(DomainModel):
    name: str
    path: str
    content: str


class SkillRevision(DomainModel):
    id: str
    created_at: str
    author: str
    why: str
    # What the change did: create, write, delete, revert, import.
    action: str
    # False when the skill did not exist before this change (reverting to it deletes the skill).
    existed: bool
    # Words of the SKILL.md body in the version this change replaced (null when none existed).
    words: int | None


class SkillSource(DomainModel):
    # "network": a skill every agent gets, whatever its preset (BASE_SKILLS in the service).
    # "role": comes with options.manager or options.coordinator (ROLE_SKILLS, PLAN.md 11.6).
    # "project": assigned to every agent of the project; "shared": every agent of every project
    # (PLAN.md 11.3, skill levels).
    kind: Literal["agent", "group", "preset", "role", "network", "project", "shared"]
    id: str
    name: str


class EffectiveSkill(DomainModel):
    name: str
    description: str
    sources: list[SkillSource]
    # Assigned but not in the repository.
    missing: bool


class SkillUser(DomainModel):
    kind: Literal["agent", "group", "preset", "project", "shared"]
    id: str
    name: str
    # True when assigned to this node or preset directly; False when inherited.
    direct: bool


class SkillCreate(BaseModel):
    name: str
    # Full SKILL.md text (frontmatter with name and description). Defaults to a stub.
    content: str | None = None
    description: str = ""
    files: dict[str, str] = Field(default_factory=dict)
    why: str = ""


class SkillUpdate(BaseModel):
    # path -> new text content; other files stay.
    files: dict[str, str] = Field(default_factory=dict)
    delete: list[str] = Field(default_factory=list)
    why: str = ""


class RevertRequest(BaseModel):
    revision: str
    why: str = ""


class ImportRequest(BaseModel):
    # A host directory that holds skill directories (like ~/skripts/skills), or one skill dir.
    path: str
    # Only these skills; empty means all found.
    names: list[str] = Field(default_factory=list)
    overwrite: bool = False


class ImportCandidate(DomainModel):
    name: str
    path: str
    description: str
    valid: bool
    error: str
    # True when a skill of this name is already in the repository.
    exists: bool
    # True when the repository copy is identical.
    identical: bool


class ImportOutcome(DomainModel):
    name: str
    # imported, updated, unchanged, exists, error
    outcome: str
    detail: str


class LevelSkills(BaseModel):
    """Skills assigned at the project level or the shared level (every project)."""

    skills: list[str] = Field(default_factory=list)
