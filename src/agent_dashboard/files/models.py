"""Models of the embed API (PLAN.md 7.1 and 8)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from agent_dashboard.domain.base import DomainModel

SourceKind = Literal["upload", "path", "repo"]
EmbedMode = Literal["copy", "link", "clone"]
PlacementStatus = Literal["pending", "placed", "failed"]


class Placement(DomainModel):
    """The embed as placed into one agent's workspace."""

    agent: str
    status: PlacementStatus = "pending"
    target_path: str = ""
    detail: str = ""


class Embed(DomainModel):
    id: str
    # The node the user embedded into: an agent, or a group (applies to every member).
    target: str
    target_kind: Literal["agent", "group"]
    source_kind: SourceKind
    # Host path (path, repo) or the uploaded name (upload).
    source: str
    name: str
    # Links are always read-only (PLAN.md 7.1).
    mode: EmbedMode
    created_at: str
    files: int = 0
    bytes: int = 0
    skipped: list[str] = Field(default_factory=list)
    placements: list[Placement] = Field(default_factory=list)


class AgentEmbed(Embed):
    """An embed as seen from one agent: its own placement and where it came from."""

    # Group id when the embed belongs to an enclosing group, else null.
    inherited_from: str | None = None


class EmbedCreate(BaseModel):
    source_kind: SourceKind
    # ``upload``: an upload id from ``POST /api/uploads``. ``path``/``repo``: an absolute host path.
    source: str
    mode: EmbedMode = "copy"
    # Ids of the consequences (``POST /api/embeds/preview``) the user has confirmed.
    confirm: list[str] = Field(default_factory=list)


class EmbedPreviewRequest(BaseModel):
    target: str
    source_kind: SourceKind
    source: str
    mode: EmbedMode = "copy"


class Consequence(DomainModel):
    id: str
    text: str
    # True when the request must list this id in ``confirm``.
    confirm: bool = True


class EmbedPreview(DomainModel):
    target_kind: Literal["agent", "group"]
    agents: list[str]
    source: str
    name: str
    is_dir: bool
    is_repo: bool
    consequences: list[Consequence]


class UploadInfo(DomainModel):
    id: str
    name: str
    is_dir: bool
    files: int
    bytes: int
    created_at: str


class FsEntry(DomainModel):
    name: str
    path: str
    kind: Literal["dir", "file", "other"]
    symlink: bool = False
    is_repo: bool = False
    size: int | None = None


class FsListing(DomainModel):
    path: str
    parent: str | None
    roots: list[str]
    entries: list[FsEntry]
    truncated: bool = False


class FsLimits(DomainModel):
    upload_max_request_bytes: int
    upload_max_file_bytes: int
    upload_max_files: int
    copy_max_bytes: int
    copy_max_files: int
