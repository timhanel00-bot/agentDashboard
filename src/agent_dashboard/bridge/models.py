"""Models of the bridge API (PLAN.md 7.2 and 8)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from agent_dashboard.domain.base import DomainModel

BridgeState = Literal["Open", "Closed", "Unavailable", "Unknown"]

# Why the panel cannot (fully) work for an agent; "ok" when it can.
BridgeStatus = Literal[
    "ok",
    "not_installed",
    "no_targets",
    "not_terok",
    "no_runtime",
    "no_task",
    "not_running",
    "not_provisioned",
    "error",
]


def clean_name(value: str) -> str:
    name = " ".join(value.split())
    if not name or not name.isprintable():
        raise ValueError("give the bridge a name")
    return name


class ScopeRef(DomainModel):
    """A place a bridge can be offered at: ``dashboard``, ``project:<id>`` or ``node:<id>``."""

    scope: str
    kind: Literal["dashboard", "project", "group", "task"]
    name: str
    # Name of the project a group or task belongs to.
    project: str = ""


class ScopeOffer(DomainModel):
    scope: ScopeRef
    # Scopes inside it that are left out, highest first.
    excluded: list[ScopeRef] = Field(default_factory=list)


class ScopeState(DomainModel):
    """One line of the scope tree: whether a bridge is offered there."""

    scope: ScopeRef
    # Depth in the tree: the dashboard is 0, projects 1, what is in them 2 and more.
    level: int
    offered: bool


class OpenTask(DomainModel):
    """A task the user opened a bridge for."""

    agent: str
    name: str
    project: str = ""
    state: BridgeState = "Unknown"
    # Whether the gateway accepts the task now; else it does once the task runs.
    active: bool = False


class Bridge(DomainModel):
    """One unit of the registry: a machine (its default environment, ``parent`` null) or one of
    its environments. Each is a target of the gateway and is offered and opened on its own."""

    # Fixed: the gateway's target name, and the name of its folder and container on the host.
    id: str
    name: str
    # The machine of an environment; null for a machine.
    parent: str | None = None
    # The environment's short name ("" for a machine's default environment).
    env: str = ""
    # The dashboard may change and remove this environment (it stands in its machine's own file).
    editable: bool = False
    # A machine that can get environments from the dashboard (own file, container and bundle).
    can_have_environments: bool = False
    # Seconds without use after which the gateway stops the container (0: never).
    idle_stop: int = 0
    # The machine's login needs a second factor (when none of its units is connected).
    second_factor: bool = False
    # The shared login of the machine: connected when any of its units is; else connecting,
    # waiting (for a second factor), failed, disconnected, or "" when unknown.
    login: str = ""
    # The MCP server name agents see for this unit.
    server: str = ""
    host: str = ""
    image: str = ""
    gpus: list[str] = Field(default_factory=list)
    runtime: str = ""
    # False: offered or opened somewhere, but the gateway has no such target (any more).
    configured: bool = True
    # The gateway's route state (disconnected, connecting, connected, failed), "" if unknown.
    route: str = ""
    error: str = ""
    # When the gateway's route came up (ISO time), null when it is not connected.
    connected_since: str | None = None
    # Sessions using the route now (the gateway's ``clients``).
    sessions: int = 0
    # The container's ``storage-root`` on the host, and its home directory there ("" unknown).
    storage: str = ""
    home: str = ""
    # A machine whose configuration is a file of its own (``systems/<id>.toml``).
    own_file: bool = False
    # A multi-job Slurm target: jobs run in containers built from the image.
    jobs: bool = False
    offers: list[ScopeOffer] = Field(default_factory=list)
    open: list[OpenTask] = Field(default_factory=list)


class ScopeBridge(DomainModel):
    """One bridge as seen from a scope."""

    id: str
    name: str
    parent: str | None = None
    host: str = ""
    image: str = ""
    configured: bool = True
    offered: bool = False
    # The scope this comes from: this one, one above it, or null (offered nowhere above).
    origin: ScopeRef | None = None
    # Tasks inside the scope that have it open.
    open: list[OpenTask] = Field(default_factory=list)


class ScopeBridges(DomainModel):
    scope: ScopeRef
    bridges: list[ScopeBridge] = Field(default_factory=list)


class BridgeName(DomainModel):
    name: str = Field(min_length=1, max_length=60)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return clean_name(value)


class OfferRequest(DomainModel):
    scope: str = Field(max_length=200)
    offered: bool
    # The user agreed to what the 409 answer with ``needs_confirm`` described.
    confirm: bool = False


class ProjectBridgeRequest(DomainModel):
    """Turn the bridge (client kit mount and Shield grant) of a dashboard-provisioned project
    on or off."""

    enabled: bool
    # The agent whose panel was used: its container is recreated now when it runs.
    agent: str | None = None


class ProjectBridgeResult(DomainModel):
    enabled: bool
    # project.yml changed (false when it already was as asked, or not provisioned yet).
    changed: bool = False
    # Agents whose container was recreated now, and those recreated at their next start.
    recreated: list[str] = Field(default_factory=list)
    marked: list[str] = Field(default_factory=list)
    detail: str = ""


class FactorRequest(DomainModel):
    """A second factor (OTP, password) for one target login. Used once, never stored."""

    factor: str = Field(min_length=1, max_length=256)


class BridgeTargets(DomainModel):
    available: bool
    detail: str = ""
    # The computeMCP gateway as this host reaches it, and its configuration file.
    gateway: str = ""
    config: str = ""
    version: str = ""
    # The client kit mounted into tasks is built.
    kit: bool = False
    targets: list[str] = Field(default_factory=list)
    # Files on this host, shown before anything is read or written: the user's SSH
    # configuration as the gateway uses it, the proposed key for target containers, and what
    # the set-up creates.
    ssh_config: str = ""
    container_key: str = ""
    setup_paths: list[str] = Field(default_factory=list)
    # The gateway knows environments (every route entry has ``environment_of``).
    environments: bool = False
    # The dashboard can update the gateway to ``source`` (it runs as the dashboard's service).
    can_update: bool = False
    # The computeMCP the dashboard installs: a pip requirement or a checkout.
    source: str = ""


class UpdateRequest(DomainModel):
    # The user agreed to what the 409 answer with ``needs_confirm`` described.
    confirm: bool = False


GpuKind = Literal["nvidia", "amd", "intel"]
_IMAGE = r"^[A-Za-z0-9][A-Za-z0-9._/:@-]*$"


class NewEnvironment(DomainModel):
    """A further container on a machine, behind the machine's login."""

    # Shown to the user and changeable later; the short name in the id is made from it.
    name: str = Field(min_length=1, max_length=60)
    # Null: as the machine's.
    image: str | None = Field(default=None, max_length=255, pattern=_IMAGE)
    gpus: list[GpuKind] | None = None
    idle_stop: int = Field(default=0, ge=0, le=31_536_000)
    # Where it is offered at once: "like_machine" (where the machine's own entries say), one
    # scope, or null (nowhere yet).
    offer: str | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return clean_name(value)

    @field_validator("image")
    @classmethod
    def _image(cls, value: str | None) -> str | None:
        return value.removeprefix("docker://") if value else None


class EnvironmentChange(DomainModel):
    """New values of an environment; null fields stay as they are."""

    image: str | None = Field(default=None, max_length=255, pattern=_IMAGE)
    gpus: list[GpuKind] | None = None
    idle_stop: int | None = Field(default=None, ge=0, le=31_536_000)

    @field_validator("image")
    @classmethod
    def _image(cls, value: str | None) -> str | None:
        return value.removeprefix("docker://") if value else None


class EnvironmentChanged(DomainModel):
    unit: Bridge
    # What the user should know about the change ("" when nothing).
    note: str = ""


class ConnectRequest(DomainModel):
    """One connection attempt of a unit; the factor is passed on once and never stored."""

    factor: str | None = Field(default=None, min_length=1, max_length=256)


class StopRequest(DomainModel):
    confirm: bool = False


class ScopeLine(DomainModel):
    """One scope of the tree, in tree order (parents before their children)."""

    scope: ScopeRef
    level: int
    # The scope this one inherits from first; null for the dashboard.
    parent: str | None = None
    # For a task: its agent's state and runtime.
    state: str = ""
    runtime: str = ""


class OfferEntry(DomainModel):
    """A stored offer rule: ``unit`` is offered at ``scope`` (or, false, left out there)."""

    unit: str
    scope: str
    offered: bool


class SshHosts(DomainModel):
    """``Host`` names of the user's SSH configuration, read because the user asked for it."""

    path: str
    hosts: list[str] = Field(default_factory=list)


# A host in an SSH block: no spaces, options, patterns, %-tokens or variables.
_HOST = r"(?:[A-Za-z0-9][A-Za-z0-9._-]*|[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7})"
_USER = r"[A-Za-z0-9_][A-Za-z0-9_.+-]*"
_JUMP = rf"(?:{_USER}@)?[A-Za-z0-9][A-Za-z0-9._-]*(?::[0-9]{{1,5}})?"
# A local file: absolute or below the home directory, without characters ssh would expand.
_LOCAL_FILE = r"^~?/[\w .@+/-]+$"


class ManualHost(DomainModel):
    """An SSH host typed into the dashboard. Deliberately not free SSH options: these fields can
    neither run a command nor open a port."""

    hostname: str = Field(max_length=253, pattern=rf"^{_HOST}$")
    port: int = Field(default=22, ge=1, le=65535)
    user: str = Field(default="", max_length=64, pattern=rf"^(?:{_USER})?$")
    # The user's private key for the login, by path; the dashboard never opens it.
    identity_file: str = Field(default="", max_length=500, pattern=rf"^$|{_LOCAL_FILE}")
    proxy_jump: str = Field(
        default="", max_length=500, pattern=rf"^(?:{_JUMP}(?:,{_JUMP}){{0,4}})?$"
    )


class NewTarget(DomainModel):
    """A new bridge to a host without a scheduler: the gateway logs in to the host (``ssh_host``, a
    name from the user's SSH configuration, or ``manual``) and builds its container there.
    Slurm targets are configured in the gateway's files."""

    # Shown to the user and changeable later; the gateway gets a fixed id made from it.
    name: str = Field(min_length=1, max_length=60)
    # Where the bridge is offered at once (``bridge/registry.py``); null: nowhere yet.
    scope: str | None = Field(default=None, max_length=200)
    ssh_host: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,252}$")
    manual: ManualHost | None = None
    # The host's key. The gateway (0.2.0) does not look into known_hosts: without this it logs
    # in whatever key the host shows, so a manual host must have one.
    host_key_sha256: str = Field(default="", pattern=r"^(?:SHA256:[A-Za-z0-9+/]{43}=?)?$")
    runtime: Literal["docker", "apptainer"] = "docker"
    # The base image of the container, from a registry; computeMCP needs one with apt.
    image: str = Field(
        default="ubuntu:24.04", max_length=255, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/:@-]*$"
    )
    # Devices the container gets access to; the image brings the software for them.
    gpus: list[Literal["nvidia", "amd", "intel"]] = Field(default_factory=list)
    # Remote directory for the container's files; $HOME is expanded on the target.
    storage: str = Field(default="$HOME/computemcp", pattern=r"^(/|~/|\$HOME/)[A-Za-z0-9_./-]+$")
    second_factor: bool = False
    # The gateway's key for the container it builds ('' = the proposed path); created when it
    # does not exist.
    container_key: str = Field(default="", max_length=500, pattern=rf"^$|{_LOCAL_FILE}")
    # The user agreed to restart the gateway, which the first manual host needs.
    restart_gateway: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return clean_name(value)

    @field_validator("image")
    @classmethod
    def _image(cls, value: str) -> str:
        return value.removeprefix("docker://")

    @model_validator(mode="after")
    def _one_host(self) -> NewTarget:
        if (self.ssh_host is None) == (self.manual is None):
            raise ValueError("give either ssh_host or manual")
        if self.manual is not None and not self.host_key_sha256:
            raise ValueError("a host entered by hand needs its host key fingerprint")
        return self


class TargetState(DomainModel):
    # The bridge's id, and the name the user gave it.
    name: str
    label: str = ""
    # The machine of an environment; null for a machine.
    parent: str | None = None
    # Shown state: the last reliable observation (flapping readings are held back).
    state: BridgeState = "Unknown"
    # The latest raw reading, which may differ from ``state`` while a reading is held back.
    observed: BridgeState = "Unknown"
    # When ``state`` was last confirmed by a reading, and its age in seconds at response time.
    confirmed_at: str | None = None
    age_s: float | None = None
    # Opened by the user (the agent's ``bridge_targets``): kept open while the task runs.
    wanted: bool = False
    # The gateway lets the agent's computeMCP client use this target (since it was opened).
    enrolled: bool = False
    # Offered after the running session started, which therefore has no MCP server for it.
    needs_restart: bool = False
    # The gateway's route state (disconnected, connecting, connected, failed).
    route: str = ""
    # The target needs a second factor before it connects; ``prompt`` says for what.
    login: bool = False
    prompt: str = ""
    # The last error of the route or of opening it.
    error: str = ""


class AgentBridge(DomainModel):
    agent: str
    status: BridgeStatus
    detail: str = ""
    # A command or instruction for the user when the status asks for one.
    hint: str = ""
    project: str | None = None
    task_id: str | None = None
    container: str | None = None
    targets: list[TargetState] = Field(default_factory=list)
    checked_at: str | None = None
    # The agent's dashboard project, and whether the dashboard may set the bridge up for it
    # (a terok project it provisioned itself; an adopted one gets ``hint`` instead).
    project_id: str | None = None
    can_set_up: bool = False
    # The project's bridge switch is on (its terok project has the kit mount and the Shield
    # grant); with status ``not_provisioned`` this agent's container predates them.
    project_bridge: bool = False


class ComputeTopology(DomainModel):
    """Everything the Compute view draws: the gateway, the units, the scopes and the stored
    offer rules. What is effective where (nearest entry decides) is derived from these."""

    gateway: BridgeTargets
    units: list[Bridge] = Field(default_factory=list)
    scopes: list[ScopeLine] = Field(default_factory=list)
    entries: list[OfferEntry] = Field(default_factory=list)
