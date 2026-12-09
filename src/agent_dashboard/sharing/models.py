"""Models of host-file sharing by level, and of bundles (PLAN.md 11.7)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_dashboard.domain.base import DomainModel

# shared: every agent of every project; project: every agent of one project; group: every
# member of a group, recursively; task: one agent.
Level = Literal["shared", "project", "group", "task"]
# mirror: hard-linked mirror in the shared folder, refreshed (default for links).
# mount: a read-only container mount (terok: added to the project's config; present in
#        containers created afterwards). A runtime without containers uses a symlink.
# copy: a snapshot copied once into the shared folder (frozen, never refreshed).
ShareMode = Literal["mirror", "mount", "copy"]
ShareStatus = Literal["ready", "pending", "failed"]
# repo: a repo of the repos feature (PLAN.md 11.10), made by that feature only, never through
# ShareCreate; the host writes the source itself (a checkout or the bare mirror).
SourceKind = Literal["path", "upload", "repo"]


class Share(DomainModel):
    id: str
    level: Level
    # Project id (project), group id (group), agent id (task), "" (shared).
    target: str
    # The project the share belongs to; "" for the shared level.
    project: str
    # Display name of the target (project, group or agent name; "every project").
    target_name: str = ""
    name: str
    source_kind: SourceKind
    # Host path (path) or the uploaded name (upload).
    source: str
    mode: ShareMode
    # The bundle it came from, if any.
    bundle: str | None = None
    created_at: str
    status: ShareStatus = "pending"
    detail: str = ""
    # How the mirror was made: hardlink, copy, mixed, mount, symlink; "" before the first run.
    method: str = ""
    # Path below the shared folder (``links/<level>/...``); mounts list their own paths.
    path: str = ""
    is_dir: bool = False
    files: int = 0
    bytes: int = 0
    linked: int = 0
    copied: int = 0
    copied_bytes: int = 0
    copy_reasons: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    refreshed_at: str = ""


class EffectiveShare(Share):
    """A share as one agent sees it."""

    # Where the agent finds it (container path for terok, host path for local runtimes).
    agent_path: str = ""


class ShareCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: Level
    # Project id for level project, group id for group, agent id for task; ignored for shared.
    target: str = ""
    source_kind: SourceKind = "path"
    # Absolute host path, or an upload id from ``POST /api/uploads``.
    source: str
    mode: ShareMode = "mirror"
    # The name it gets (default: the source's name).
    name: str | None = None
    # Consequence ids (``POST /api/shares/preview``) the user confirmed (mounts on terok).
    confirm: list[str] = Field(default_factory=list)


class SharePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Switch between mirror and mount (a copy stays a copy).
    mode: ShareMode | None = None
    confirm: list[str] = Field(default_factory=list)


class ShareEstimate(DomainModel):
    files: int
    bytes: int
    # Files and bytes the mirror would have to copy instead of hard-linking, and why.
    copy_files: int
    copy_bytes: int
    copy_reasons: list[str]
    # True when the walk stopped at the entry limit.
    truncated: bool


class Consequence(DomainModel):
    id: str
    text: str
    confirm: bool = True


class SharePreview(DomainModel):
    level: Level
    target: str
    target_name: str
    name: str
    source: str
    is_dir: bool
    agents: list[str]
    # Where agents will find it.
    agent_path: str
    estimate: ShareEstimate | None = None
    consequences: list[Consequence] = Field(default_factory=list)
    # Plain-language summary of what will happen (shown in the dialog).
    summary: str = ""


class ShareLimits(DomainModel):
    max_entries: int
    max_copy_bytes: int
    max_depth: int
    poll_interval_s: float


# --------------------------------------------------------------------------- bundles


def _repo_fields_optional(schema: dict, _cls: object) -> None:
    # Added for repos (PLAN.md 11.10): optional in the generated types too, so path entries
    # written by the UI need not name them.
    schema["required"] = [f for f in schema.get("required", []) if f not in ("repo", "as", "ref")]


class BundleEntry(DomainModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_serialization_defaults_required=True,
        populate_by_name=True,
        json_schema_extra=_repo_fields_optional,
    )

    # A host path, or "" when the entry names a repo.
    path: str = ""
    # link: live and read-only (mirror or mount); copy: a frozen snapshot.
    mode: Literal["link", "copy"] = "link"
    # For links: mirror (default) or mount.
    via: Literal["mirror", "mount"] = "mirror"
    # The name it gets (default: the path's last component).
    name: str | None = None
    # A repo of the project instead of a path (PLAN.md 11.10): shared as ``as`` (mirror or
    # checkout) of ``ref`` (default: the default branch).
    repo: str | None = None
    as_: Literal["mirror", "checkout"] | None = Field(None, alias="as")
    ref: str | None = None

    @model_validator(mode="after")
    def _path_or_repo(self) -> BundleEntry:
        if bool(self.path) == bool(self.repo):
            raise ValueError("a bundle entry names either a path or a repo")
        return self


class BundleBody(DomainModel):
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)

    name: str
    description: str = ""
    entries: list[BundleEntry] = Field(default_factory=list)
    # "repos": made by `anet repo bundle`; agents holding repos.manage may change it. Bundles
    # without the mark (the user's) are never changed by an agent.
    managed_by: Literal["repos"] | None = None


class Bundle(BundleBody):
    id: str
    # The file it is stored in (edit it by hand if you like).
    file: str
    # Problems found when reading it (an entry with a refused path still loads).
    errors: list[str] = Field(default_factory=list)


class BundleApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: Level
    target: str = ""
    confirm: list[str] = Field(default_factory=list)


class BundleApplyResult(DomainModel):
    shares: list[Share]
    # Entries not applied, with the reason.
    errors: list[str]
