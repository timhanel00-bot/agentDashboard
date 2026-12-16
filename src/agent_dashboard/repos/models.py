"""Models of the repos feature (PLAN.md 11.10, HTTP contract table)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_dashboard.domain.base import DomainModel

RepoStatus = Literal["cloning", "ready", "error"]
PublishStatus = Literal["pending", "published", "rejected", "failed"]


ShareForm = Literal["mirror", "checkout"]


class ShareLevel(DomainModel):
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)

    kind: Literal["project", "group", "agent"]
    # Project id, group id or agent id.
    id: str


class RepoShare(DomainModel):
    """A repo shared at a level other than its home (PLAN.md 11.10). The id is the id of the
    share entry in the sharing service (``/api/shares``), which shows it like any file share."""

    id: str
    repo_id: str
    level: ShareLevel
    # mirror: the bare repo (agents there also see it in `anet repo list`); checkout: a
    # read-only working tree of ``ref``.
    form: ShareForm
    # Branch of the mirror (checkout only; default: the default branch).
    ref: str | None = None
    # Folder name at ``/agentdash/links/<level>/<name>``.
    name: str
    # Agent id, or null for the user.
    created_by: str | None = None
    # Path below the shared folder.
    path: str = ""
    # The commit the checkout shows; null for a mirror.
    sha: str | None = None


class RepoShareCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: ShareLevel
    form: ShareForm = "checkout"
    ref: str | None = None
    name: str | None = None


class Repo(DomainModel):
    id: str
    project_id: str
    # Slug, unique in the project; the mirror is ``<shared>/repos/<name>.git``.
    name: str
    url: str
    default_branch: str
    # A group id, or null for the top level of the project.
    level: str | None = None
    # Branch globs a publish request is marked with, so the user sees what it would change.
    protected: list[str] = Field(default_factory=list)
    status: RepoStatus = "cloning"
    error: str | None = None
    last_fetch_at: str | None = None
    # The user's own checkout on this machine: branches are exported into it, and it opens in
    # the IDE (localdev feature). Null: not set.
    local_path: str | None = None
    # Project (``owner/name``, same host and forge as ``url``) whose CI runs ``anet repo ci``
    # reads: the upstream of a fork. Null: the project of ``url``.
    ci_project: str | None = None
    # Project (``owner/name``, same host and forge) merge or pull requests are opened in and read
    # from. Null: ``ci_project``, else the project of ``url``. A fork whose changes stay in the
    # fork sets it to its own project.
    change_project: str | None = None
    # Login the host uses for pull and merge requests; null: whichever the token on this
    # machine belongs to. A different login is refused.
    forge_account: str | None = None
    # Where else it is shared (PLAN.md 11.10).
    shares: list[RepoShare] = Field(default_factory=list)


class RepoCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    url: str
    # Default: derived from the URL.
    name: str | None = None
    # Default: the remote's HEAD.
    default_branch: str | None = None
    level: str | None = None
    # Default: the default branch.
    protected: list[str] | None = None


class RepoPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_branch: str | None = None
    # Absent: unchanged; null: the top level.
    level: str | None = None
    protected: list[str] | None = None
    # Absent: unchanged; null or "": not set.
    local_path: str | None = None
    # Absent: unchanged; null or "": the project of the URL.
    ci_project: str | None = None
    # Absent: unchanged; null or "": the CI project.
    change_project: str | None = None
    # Absent: unchanged; null or "": the token's own account.
    forge_account: str | None = None


ChangeAction = Literal["open", "edit", "close", "comment", "approve", "automerge", "merge"]
MergeMethod = Literal["merge", "squash", "rebase"]
ChangeStatus = Literal["pending", "running", "done", "rejected", "failed"]
ForgeRepoAction = Literal["create", "archive", "unarchive", "delete"]


class ForgeRepoRequest(DomainModel):
    """An agent asks to create, archive or delete a repository on a forge, with the token of
    this machine for that host. Waits for the user like a change request."""

    id: str
    project_id: str
    requested_by: str | None = None
    action: ForgeRepoAction
    host: str
    forge: str
    account: str
    # owner/name (GitLab: group/subgroup/name).
    path: str
    private: bool = True
    description: str = ""
    reason: str = ""
    # What the forge showed when the agent asked: refused on approval when it moved.
    before: dict | None = None
    status: ChangeStatus = "pending"
    error: str | None = None
    url: str = ""
    created_at: str
    attention: str | None = None
    decided_at: str | None = None


class ChangeState(DomainModel):
    """A pull request (GitHub) or merge request (GitLab) as the forge shows it."""

    number: int
    title: str
    body: str = ""
    # open, closed or merged.
    state: str
    draft: bool = False
    author: str = ""
    source: str
    target: str
    # Its head commit.
    sha: str
    web_url: str = ""


class ChangeRequest(DomainModel):
    """Something an agent asks to write on the forge; always decided by the user."""

    id: str
    repo_id: str
    requested_by: str | None = None
    action: ChangeAction
    # github or gitlab.
    forge: str
    # Login on the forge it is done as.
    account: str
    # Project of the pull or merge request, and the one of the source branch (a fork).
    project: str
    source_project: str
    # The project ``project`` is a fork of, "" when it is none (shown so a pull request that
    # stays in a fork is not mistaken for one upstream).
    project_fork_of: str = ""
    number: int | None = None
    source: str = ""
    # Null (as for title and body): an edit leaves it as it is.
    target: str | None = None
    title: str | None = None
    body: str | None = None
    draft: bool = False
    method: MergeMethod | None = None
    # Head commit the request was made for, and the change as it was then.
    sha: str = ""
    before: ChangeState | None = None
    reason: str = ""
    status: ChangeStatus = "pending"
    error: str | None = None
    url: str = ""
    created_at: str
    attention: str | None = None
    decided_at: str | None = None


class Branch(DomainModel):
    # Full ref, ``refs/heads/...``.
    ref: str
    # Below ``refs/heads/``: ``main``, or ``agents/<slug>/<branch>`` for handed-in work.
    name: str
    # Agent id for agent branches, null for upstream ones.
    agent: str | None = None
    sha: str
    subject: str = ""
    at: str | None = None


class Branches(DomainModel):
    upstream: list[Branch]
    agents: list[Branch]


class PublishCommit(DomainModel):
    sha: str
    subject: str


class PublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A branch name of the mirror (``Branch.name``); a leading ``refs/heads/`` is accepted.
    branch: str
    # Default: the branch name without the ``agents/<slug>/`` prefix.
    target: str | None = None
    force: bool = False


class PublishRequest(DomainModel):
    id: str
    repo_id: str
    # Agent id, or null when the user started it.
    requested_by: str | None = None
    # Full ref in the mirror.
    source: str
    # Branch on the forge.
    target: str
    force: bool = False
    commits: list[PublishCommit] = Field(default_factory=list)
    status: PublishStatus = "pending"
    error: str | None = None
    # What the forge printed on push (``remote:`` lines), "" when nothing.
    output: str = ""
    created_at: str
    # Additions to the contract (PLAN.md 11.10, decisions made in WP-R1):
    # the commit that is pushed (fixed when the request is made),
    sha: str = ""
    # the reason the requester gave,
    reason: str = ""
    # the attention item of a pending request,
    attention: str | None = None
    # and when it was decided.
    decided_at: str | None = None
    # What the push does to the target, as of the last fetch: ``new`` branch, ``fast_forward``,
    # ``force`` (overwrites ``overwrites``) or ``diverged`` (refused unless forced); "" for
    # requests made before this was recorded.
    push: Literal["", "new", "fast_forward", "force", "diverged"] = ""
    # Commits on the forge's target that a forced push removes (at most ``MAX_COMMITS``).
    overwrites: list[PublishCommit] = Field(default_factory=list)
    # ``owner/name`` of the repo's URL on its forge, "" when it has none (a local path).
    forge_project: str = ""


class ForgeStatus(DomainModel):
    """A forge host the repos are on, and the token the dashboard would use there."""

    host: str
    kind: Literal["github", "gitlab"]
    # Names of the repos on this host.
    repos: list[str] = Field(default_factory=list)
    # A token was entered in the dashboard for this host.
    token_set: bool = False
    # Where the token in use comes from ("dashboard", "environment (NAME)", "GitHub CLI");
    # null: none found.
    source: str | None = None
    # Login the token belongs to; null when it may not read it (see ``problem``).
    login: str | None = None
    # What does not work, in one line; null: nothing found.
    problem: str | None = None


class ForgeToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Empty: remove the token entered for this host.
    token: str = Field(max_length=400)
