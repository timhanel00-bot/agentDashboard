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
    # Where a copy or clone lands in the agent's environment (``~/...``, ``/home/dev/...`` or
    # ``/workspace/...``): a tree is merged into that folder, a file replaces that file. Null:
    # ``/workspace/embedded/<name>``. Links ignore it.
    destination: str | None = None
    # Part of the node's setup (its template): copies of the node and presets made from it
    # take it along. Off: it stays with this node.
    setup: bool = True
    # A host path copied or cloned anew for each agent it is placed into (a clone the user
    # updates reaches the agents created afterwards); off: the snapshot taken when it was made.
    fresh: bool = False
    # Shell command run in the agent's environment after the copy, in the folder it landed in
    # (or the file's folder), as the agent's user; e.g. ``./install.sh``.
    run: str = ""
    # Made from the agent's preset when the agent was created (a copy of the agent gets it from
    # the preset again, not from this record).
    from_preset: bool = False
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
    destination: str | None = Field(None, max_length=1000)
    setup: bool = True
    fresh: bool = False
    run: str = Field("", max_length=2000)


class EmbedPatch(BaseModel):
    """What can change on an existing embed: whether it belongs to the node's setup, and for
    new placements where it lands, whether the source is read anew and what runs after it."""

    setup: bool | None = None
    destination: str | None = Field(None, max_length=1000)
    fresh: bool | None = None
    run: str | None = Field(None, max_length=2000)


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
