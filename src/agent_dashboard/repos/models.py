"""Models of the repos feature (PLAN.md 11.10, HTTP contract table)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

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


RepoRole = Literal["unclassified", "fork", "upstream", "owned"]
ApprovalScope = Literal["once", "route"]


class PublishRoute(DomainModel):
    agent: str
    source: str
    target: str
    sha: str


class Repo(DomainModel):
    role: RepoRole = "unclassified"
    mirror_name: str | None = None
    routes: list[PublishRoute] = Field(default_factory=list)

    @property
    def storage_name(self) -> str:
        return self.mirror_name or self.name

    @property
    def destination(self) -> tuple[str, str]:
        from agent_dashboard.repos.ci import CiError, forge_project

        try:
            return forge_project(self.url)
        except CiError:
            return "", ""

    @computed_field
    @property
    def push_project(self) -> str:
        return self.destination[1]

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
    # a terminal (localdev feature). Null: not set.
    local_path: str | None = None
    # Project (``owner/name``, same host and forge as ``url``) whose CI runs ``anet repo ci``
    # reads: the upstream of a fork. Null: the project of ``url``.
    ci_project: str | None = None
    # Project (``owner/name``, same host and forge) merge or pull requests are opened in and read
    # from. Null: ``ci_project``, else the project of ``url``. A fork whose changes stay in the
    # fork sets it to its own project.
    change_project: str | None = None
    # Login the host acts as: for CI, pull and merge requests, and for git over https; null:
    # whichever the token below belongs to. Writes as another login are refused. Never for git
    # over SSH, where the key decides.
    forge_account: str | None = None
    # The dashboard token this repo uses (``forges.tokens``), for the forge's API and for git
    # over https; null: the host's default token for the API, the host's git credentials.
    # Never for git over SSH.
    forge_token: str | None = None
    # Over SSH: the public half of the one key of the user's SSH agent git logs in with
    # (``sshkeys``); null: what plain ssh offers, the agent's keys in order.
    ssh_key: str | None = None
    # Where else it is shared (PLAN.md 11.10).
    shares: list[RepoShare] = Field(default_factory=list)


class RepoNewToken(BaseModel):
    """A token entered with a repo: stored under the forge tokens of the URL's host (not as its
    default) and used by that repo."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)
    token: str = Field(max_length=400)


class RepoCreate(BaseModel):
    role: RepoRole = "unclassified"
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
    # A stored forge token of the URL's host for this repo; null: the host's default.
    forge_token: str | None = None
    # Or a new one, stored with the forge tokens; not with ``forge_token``.
    new_token: RepoNewToken | None = None
    # For an SSH URL: the public half of the key to log in with; null: the agent's keys in order.
    ssh_key: str | None = Field(default=None, max_length=2000)
    # The login to act as (``Repo.forge_account``); null: the one its token belongs to.
    forge_account: str | None = Field(default=None, max_length=100)


class RepoPatch(BaseModel):
    name: str | None = None
    role: RepoRole | None = None
    revoke_routes: bool = False
    model_config = ConfigDict(extra="forbid")

    # Another URL for the same repo (e.g. ssh instead of https). A token of another host and an
    # SSH key for a URL that is no longer SSH are dropped.
    url: str | None = Field(default=None, max_length=2000)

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
    # Absent: unchanged; null or "": the host's default token.
    forge_token: str | None = None
    # A new token for this repo, stored with the forge tokens; not with ``forge_token``.
    new_token: RepoNewToken | None = None
    # Absent: unchanged; null or "": the agent's keys in order. Only for an SSH URL.
    ssh_key: str | None = Field(default=None, max_length=2000)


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
    host: str = ""
    target_override: bool = False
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
    scope: ApprovalScope = "once"
    forge_host: str = ""
    role: RepoRole = "unclassified"
    expected_sha: str | None = None
    destination_key: str = ""
    delete: bool = False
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
    # The login the push is made as (the repo's account or the one of its token), "" when it is
    # not known or an SSH key or this machine's git credentials decide.
    account: str = ""


class ForgeTokenInfo(DomainModel):
    """A token entered in the dashboard, without the token itself."""

    id: str
    label: str
    host: str
    # Used by the host's repos that name no token of their own.
    default: bool = False
    # Login it belongs to; null when it may not read it (see ``problem``).
    login: str | None = None
    problem: str | None = None


class RepoAccess(DomainModel):
    """Which token one repo uses on its forge, and as whom."""

    repo_id: str
    name: str
    project_id: str
    # Its own token (``Repo.forge_token``); null: it takes the host's.
    token: str | None = None
    # Its own account (``Repo.forge_account``); null: the one its token belongs to.
    account: str | None = None
    # "dashboard token NAME", "dashboard token NAME (host default)", "environment (VAR)",
    # "GitHub CLI"; null: none found.
    source: str | None = None
    login: str | None = None


class ForgeStatus(DomainModel):
    """A forge host the repos are on, its tokens and what each repo uses there."""

    host: str
    kind: Literal["github", "gitlab"]
    # Names of the repos on this host.
    repos: list[str] = Field(default_factory=list)
    # A default token was entered in the dashboard for this host.
    token_set: bool = False
    tokens: list[ForgeTokenInfo] = Field(default_factory=list)
    access: list[RepoAccess] = Field(default_factory=list)
    # Logins of this machine a repo or the host's default can act as (GitHub CLI accounts).
    accounts: list[str] = Field(default_factory=list)
    # The host's default when it is one of ``accounts`` and not a token.
    default_account: str | None = None
    # Without dashboard tokens: where the token would come from, and its login.
    fallback_source: str | None = None
    fallback_login: str | None = None
    # Where the token in use comes from ("dashboard", "environment (NAME)", "GitHub CLI");
    # null: none found.
    source: str | None = None
    # Login the token belongs to; null when it may not read it (see ``problem``).
    login: str | None = None
    # What does not work, in one line; null: nothing found.
    problem: str | None = None


class ForgeAccounts(DomainModel):
    """What a repo on a host can act as, without asking the forge."""

    host: str
    # The stored tokens, with the logins known so far.
    tokens: list[ForgeTokenInfo] = Field(default_factory=list)
    # Logins of this machine (GitHub CLI accounts).
    accounts: list[str] = Field(default_factory=list)
    default_account: str | None = None
    # Whom a repo without a choice of its own acts as; null: not known without asking.
    default_login: str | None = None


class SshKeyInfo(DomainModel):
    """A key of the user's SSH agent and the account a forge logs it in as."""

    public_key: str
    fingerprint: str
    comment: str = ""
    # Login on the URL's host; null when the host knows no account with it (see ``problem``).
    login: str | None = None
    problem: str | None = None


class SshKeys(DomainModel):
    """What an SSH URL can log in with on this machine."""

    host: str
    keys: list[SshKeyInfo] = Field(default_factory=list)
    # Without a chosen key: the account plain ssh ends up as (the agent's keys in order).
    default_login: str | None = None
    default_problem: str | None = None
    # No agent, an empty one, or one that cannot be asked.
    agent_problem: str | None = None


class ForgeToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Empty: remove the token entered for this host.
    token: str = Field(max_length=400)


class ForgeDefault(BaseModel):
    """The host's default: a stored token, an account of this machine, or (neither) whatever
    the machine has."""

    model_config = ConfigDict(extra="forbid")

    token: str | None = None
    account: str | None = Field(default=None, max_length=100)


class ForgeTokenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)
    token: str = Field(max_length=400)
    # Null: the host's first token becomes its default.
    default: bool | None = None
    # Repos (ids) that use it from now on; each must be on the token's host.
    repos: list[str] = Field(default_factory=list, max_length=500)


class ForgeTokenPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1, max_length=80)
    # A new secret for the same token entry.
    token: str | None = Field(default=None, max_length=400)
    default: bool | None = None
