"""Models of the bridge API (PLAN.md 7.2 and 8)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import (
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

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
    """A task a bridge is open for."""

    agent: str
    name: str
    project: str = ""
    state: BridgeState = "Unknown"
    # Whether the gateway accepts the task now; else it does once the task runs.
    active: bool = False
    # Access of an agent that manages the machine's bridges (``BridgeMandate``), to look after it.
    by_mandate: bool = False


# Memory in Slurm's units, as computeMCP takes it; "0" is no limit.
_LIMIT_MEMORY = r"^0$|^[1-9][0-9]*[KMGTkmgt]i?B?$"
# Absolute: the helper on the host expands neither "~" nor "$HOME" in it.
_HOME_DIR = r"^$|^/[A-Za-z0-9_./@+-]+$"


class ContainerLimits(DomainModel):
    """What a Docker container may use; null: not set, 0: no limit."""

    cpus: int | None = Field(default=None, ge=0, le=100_000)
    memory: str | None = Field(default=None, max_length=20, pattern=_LIMIT_MEMORY)

    @field_validator("memory")
    @classmethod
    def _enough(cls, value: str | None) -> str | None:
        """A container with less than 256 MiB cannot start the gateway's SSH server."""
        if value and value != "0":
            digits = re.match(r"\d+", value)
            unit = value[len(digits[0]) :][0].upper() if digits else "M"
            mib = int(digits[0]) * {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1024**2}[unit]
            if mib < 256:
                raise ValueError("give the container at least 256M of memory, or 0 for no limit")
        return value


class EnvironmentOptions(ContainerLimits):
    """Rarer settings of an environment; null: not set, so the machine's value or
    computeMCP's default counts."""

    # Directory on the host mounted as the container's home ("" or null: one of its own).
    host_home: str | None = Field(default=None, max_length=500, pattern=_HOME_DIR)
    # Connect when the gateway starts (never for a login that asks for a second factor).
    auto_connect: bool | None = None
    # Apptainer: a writable copy of the image, and where that is built.
    sandbox: bool | None = None
    build_location: Literal["login", "compute"] | None = None


class RuntimeSearch(DomainModel):
    """What the dashboard found when it looked for Apptainer on a machine's host."""

    running: bool = False
    # Where a working Apptainer is; "" when none was found.
    source: Literal["", "path", "folder", "module", "spack"] = ""
    version: str = ""
    # The setup lines that make it available (none when it is on the PATH).
    lines: list[str] = Field(default_factory=list)
    # They were written into the machine's file by this search.
    written: bool = False
    # Names of the Apptainer modules, when it comes from a module.
    modules: list[str] = Field(default_factory=list)
    docker: bool = False
    slurm: bool = False
    # The steps that were gone through without success, and the module systems and Spacks in them.
    searched: list[Literal["path", "module", "spack"]] = Field(default_factory=list)
    tried: list[str] = Field(default_factory=list)
    # Why the search, or writing its result, failed.
    problem: str = ""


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
    # What its container may use (an environment: its own value, else its machine's; null: set
    # nowhere, 0: no limit), and what its own table sets.
    cpus: int | None = None
    memory: str | None = None
    own: EnvironmentOptions = Field(default_factory=EnvironmentOptions)
    # A machine's ``provision-env``: lines the gateway runs on the host before the runtime.
    setup_lines: list[str] = Field(default_factory=list)
    # The last search for Apptainer on a machine's host, since the dashboard started.
    apptainer: RuntimeSearch | None = None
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
    # The task has it only because it manages the machine's bridges; ``offered`` is false.
    by_mandate: bool = False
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
    # The gateway knows limits of a container (its routes have ``container_limits``).
    limits: bool = False
    # The dashboard can update the gateway to ``source`` (it runs as the dashboard's service).
    can_update: bool = False
    # The computeMCP the dashboard installs: a pip requirement or a checkout.
    source: str = ""


class UpdateRequest(DomainModel):
    # The user agreed to what the 409 answer with ``needs_confirm`` described.
    confirm: bool = False


GpuKind = Literal["nvidia", "amd", "intel"]
_IMAGE = r"^[A-Za-z0-9][A-Za-z0-9._/:@-]*$"


class NewEnvironment(EnvironmentOptions):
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


class EnvironmentChange(EnvironmentOptions):
    """New values of an environment; null ``image``, ``gpus`` and ``idle_stop`` stay as they are.
    The other settings stay when they are left out, and null takes the key out of the file."""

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
    """A new bridge: the gateway logs in to the host (``ssh_host``, a name from the user's SSH
    configuration, or ``manual``) and builds its container there, or with ``slurm`` in Slurm
    jobs of the cluster."""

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
    # A Slurm cluster: its containers run in Slurm jobs; the rest is set in its settings.
    slurm: bool = False
    # What its default container may use (Docker).
    limits: ContainerLimits | None = None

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
    # Access of an agent that manages the machine's bridges (``BridgeMandate``), to look after it.
    by_mandate: bool = False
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
    # The jobs of every multi-job Slurm unit: the active ones and those that ended lately.
    jobs: list[SlurmJob] = Field(default_factory=list)
    # The job kinds of every machine that runs its containers in Slurm jobs.
    job_kinds: list[JobKinds] = Field(default_factory=list)
    # Who manages the bridges of which machine: the current mandates and the last ended ones.
    mandates: list[BridgeMandate] = Field(default_factory=list)
    # Folders of Slurm clusters that agents asked for (those that wait) and those they have.
    folder_requests: list[FolderRequest] = Field(default_factory=list)
    folders: list[Folder] = Field(default_factory=list)


# ---------------------------------------------------------------------- Slurm (computeMCP 11)

AllocationMode = Literal["gpu-proportional", "cpu-proportional", "full", "exclusive"]
MappingKey = Literal["nodes", "gpus-per-node", "cpus-per-node", "memory-per-node", "exclusive"]
# What each calculated field may be passed to Slurm as (computeMCP's mapping vocabulary).
MAPPING_VALUES: dict[str, tuple[str, ...]] = {
    "nodes": ("nodes",),
    "gpus-per-node": ("gres", "gpus-per-node"),
    "cpus-per-node": ("cpus-per-task",),
    "memory-per-node": ("mem",),
    "exclusive": ("exclusive",),
}
# Manual options of the same stage that an enabled mapping conflicts with.
MAPPING_CONFLICTS: dict[str, tuple[str, ...]] = {
    "nodes": ("nodes", "n"),
    "gpus-per-node": ("gres", "gpus", "gpus-per-task", "gpus-per-node"),
    "memory-per-node": ("mem", "mem-per-cpu"),
    "exclusive": ("exclusive",),
}
# The options computeMCP takes for the jobs of a machine. Partition, account, QOS and time are a
# job kind's; the job's name and output are the gateway's.
STAGE_OPTIONS = (
    "constraint",
    "cpu-bind",
    "cpus-per-gpu",
    "cpus-per-task",
    "exclusive",
    "gpus",
    "gpus-per-node",
    "gpus-per-task",
    "gres",
    "mem",
    "mem-per-cpu",
    "mem-per-gpu",
    "mincpus",
    "nodes",
    "ntasks",
    "ntasks-per-core",
    "ntasks-per-node",
    "temporary-disk",
    "threads-per-core",
    "tmp",
)
KIND_OPTIONS = ("partition", "account", "qos", "time")
_OPTION = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
_MEMORY = r"^$|^[0-9]+(?:[KMGTkmgt]i?B?)?$"
_REMOTE_DIR = r"^$|^(/|~/|\$HOME/)[A-Za-z0-9_./${}-]*$"
OptionValue = StrictBool | StrictInt | StrictStr


def _no_breaks(value: object) -> bool:
    return not (isinstance(value, str) and any(c in value for c in "\n\r\0"))


class SlurmOption(DomainModel):
    """One manual option of a stage, without the leading ``--``. A string or number renders as
    ``--key=value`` (an empty string as ``--key``), true as ``--key``, false not at all."""

    key: str = Field(pattern=_OPTION)
    value: OptionValue

    @model_validator(mode="after")
    def _check(self) -> SlurmOption:
        if self.key in KIND_OPTIONS:
            raise ValueError(f"'{self.key}' is set by the job kinds, not for the whole machine")
        if self.key not in STAGE_OPTIONS:
            raise ValueError(f"'{self.key}' is not an option the gateway passes on")
        if not _no_breaks(self.value):
            raise ValueError(f"the value of '{self.key}' has a line break")
        return self


class SlurmStage(DomainModel):
    """What ``sbatch`` (or ``srun`` inside the job) receives besides the calculated request."""

    options: list[SlurmOption] = Field(default_factory=list)
    # Calculated field -> the Slurm option it is passed as; a field without an entry gets the
    # default emission in sbatch and nothing in srun.
    mapping: dict[MappingKey, str] = Field(default_factory=dict)

    def problems(self, stage: str) -> list[str]:
        """computeMCP's same-stage rules, which its loader would refuse."""
        out = []
        keys = [o.key for o in self.options]
        if len(set(keys)) != len(keys):
            out.append(f"{stage}: an option is listed twice")
        for field_, value in self.mapping.items():
            if value not in MAPPING_VALUES[field_]:
                out.append(f"{stage}: '{field_}' cannot be passed as '{value}'")
            clash = [k for k in keys if k in MAPPING_CONFLICTS.get(field_, ())]
            if clash:
                out.append(
                    f"{stage}: the option '{clash[0]}' conflicts with passing '{field_}' "
                    "through the mapping; remove one of them"
                )
        if "cpus-per-node" in self.mapping:
            tasks = {o.key: o.value for o in self.options}
            count = tasks.get("ntasks-per-node", tasks.get("ntasks"))
            if str(count) != "1" or isinstance(count, bool):
                out.append(
                    f"{stage}: passing CPUs as --cpus-per-task needs the option ntasks-per-node = 1"
                )
        return out


class SlurmBundle(DomainModel):
    """Where the gateway deploys its helper on the cluster, and lines run before the runtime."""

    # "" derives it from the container's storage root (<storage-root>/bundle).
    deploy_dir: str = Field(default="", max_length=500, pattern=_REMOTE_DIR)
    provision_env: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("provision_env")
    @classmethod
    def _lines(cls, value: list[str]) -> list[str]:
        if any(not line.strip() or not _no_breaks(line) or len(line) > 1000 for line in value):
            raise ValueError("every provision line is one non-empty line")
        return value


class SlurmSettings(DomainModel):
    """Where a machine's containers run and, for Slurm jobs, what holds for all of them. The
    sizes of the jobs are the job kinds."""

    # True: in Slurm jobs (shared job and private jobs); false: on the login host.
    jobs: bool = False
    sbatch: SlurmStage = Field(default_factory=SlurmStage)
    srun: SlurmStage = Field(default_factory=SlurmStage)
    bundle: SlurmBundle = Field(default_factory=SlurmBundle)
    # The folder of images and container files on the machine ("" leaves it as it is). Slurm
    # needs a full path; "$HOME/..." is looked up on the machine when it can be.
    storage: str = Field(default="", max_length=500, pattern=_REMOTE_DIR)
    # Private jobs each task may hold on each unit of the machine (0: only the shared job).
    job_limit: int = Field(default=1, ge=0, le=16)

    @model_validator(mode="after")
    def _rules(self) -> SlurmSettings:
        problems = [*self.sbatch.problems("sbatch"), *self.srun.problems("srun")]
        if problems:
            raise ValueError("; ".join(problems))
        return self


_KIND = r"^[a-z0-9][a-z0-9-]{0,30}$"
_NAME = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$"
_TIME = r"^(\d+-)?\d+(:\d{1,2}){0,2}$"


class JobKind(DomainModel):
    """One kind of job a machine's environments can run: a Slurm partition with the size of a
    job and the most it may ask for (a computeMCP queue profile).

    computeMCP fixes what a job starts with: a kind with GPUs starts with one GPU and its share
    of the node's CPUs and memory, and may ask for up to ``max_gpus``; a kind without GPUs
    starts with all of ``node_cpus`` and ``node_memory_mib``, so these name the slice of a real
    node a job gets, and a task may ask for less."""

    name: str = Field(pattern=_KIND)
    partition: str = Field(pattern=_NAME)
    # '': the site's default (``use-site-account`` / ``use-site-qos``).
    account: str = Field(default="", max_length=100, pattern=r"^$|" + _NAME[1:])
    qos: str = Field(default="", max_length=100, pattern=r"^$|" + _NAME[1:])
    # With GPUs: one node of the partition. Without: what one job gets.
    node_cpus: int = Field(ge=1, le=100_000)
    node_gpus: int = Field(default=0, ge=0, le=1_000)
    node_memory_mib: int = Field(ge=1, le=100_000_000)
    # The most one job may ask for.
    max_cpus: int = Field(ge=1, le=100_000)
    max_gpus: int = Field(default=0, ge=0, le=1_000)
    max_memory_mib: int = Field(ge=1, le=100_000_000)
    start_time: str = Field(default="01:00:00", max_length=20, pattern=_TIME)
    max_time: str = Field(default="04:00:00", max_length=20, pattern=_TIME)
    # The units (the machine or its environments) whose jobs may be of this kind: at least one.
    units: list[str] = Field(min_length=1, max_length=100)
    # The unit of a job that names none ('': the first). The shared job runs in it.
    default_unit: str = Field(default="", max_length=100)
    # Private jobs of this kind one task may hold at a time (null: the machine's limit).
    job_limit: int | None = Field(default=None, ge=0, le=16)

    @model_validator(mode="after")
    def _fits(self) -> JobKind:
        problems = []
        for what, most, node in (
            ("CPUs", self.max_cpus, self.node_cpus),
            ("GPUs", self.max_gpus, self.node_gpus),
            ("memory", self.max_memory_mib, self.node_memory_mib),
        ):
            if most > node:
                problems.append(f"at most {most} {what} is more than a node has")
        if self.node_gpus and not self.max_gpus:
            problems.append("a kind on nodes with GPUs gives a job at least one GPU")
        elif self.node_gpus:
            # One GPU's share is what a job starts with.
            if self.node_cpus // self.node_gpus > self.max_cpus:
                problems.append("one GPU's share of the CPUs is more than a job may have")
            if self.node_memory_mib // self.node_gpus > self.max_memory_mib:
                problems.append("one GPU's share of the memory is more than a job may have")
            if self.node_cpus < self.node_gpus:
                problems.append("a node needs at least one CPU per GPU")
        elif (self.max_cpus, self.max_memory_mib) != (self.node_cpus, self.node_memory_mib):
            problems.append("a job without GPUs starts with all the CPUs and memory of its kind")
        if self.default_unit and self.default_unit not in self.units:
            problems.append(f"{self.default_unit} does not run this kind")
        if minutes(self.start_time) > minutes(self.max_time):
            problems.append("it starts with more time than it may have")
        if minutes(self.start_time) < 1:
            problems.append("a job needs at least a minute")
        if problems:
            raise ValueError(f"{self.name}: " + "; ".join(problems))
        return self


def minutes(text: str) -> int:
    """A Slurm time (``D-HH:MM:SS``, ``HH:MM:SS``, ``MM:SS`` or minutes) in whole minutes."""
    days, _, rest = text.rpartition("-")
    parts = [int(p) for p in rest.split(":")]
    if len(parts) == 1:
        total = parts[0]
    elif len(parts) == 2:
        total = parts[0] + (1 if parts[1] else 0)
    else:
        total = parts[0] * 60 + parts[1] + (1 if parts[2] else 0)
    return int(days or 0) * 1440 + total


class JobKindsUpdate(DomainModel):
    """The job kinds of a machine as the user sets them."""

    kinds: list[JobKind] = Field(default_factory=list, max_length=32)
    # The kind of a job that names none, and the kind of the shared job ('': no shared job).
    default: str = Field(default="", pattern=r"^$|" + _KIND[1:])
    shared: str = Field(default="", pattern=r"^$|" + _KIND[1:])
    # Jobs of the machine that may be queued or running at once, over all tasks.
    max_jobs: int = Field(default=8, ge=1, le=1000)

    @model_validator(mode="after")
    def _known(self) -> JobKindsUpdate:
        names = [k.name for k in self.kinds]
        if len(set(names)) != len(names):
            raise ValueError("two job kinds have the same name")
        for label, value in (("default", self.default), ("shared job's", self.shared)):
            if value and value not in names:
                raise ValueError(f"the {label} kind {value} is not one of the job kinds")
        if self.kinds and not self.default:
            raise ValueError("one job kind must be the default")
        return self


class JobKinds(JobKindsUpdate):
    """A machine's job kinds with what the dashboard can do about them."""

    machine: str
    editable: bool = False
    reason: str = ""
    # The machine and its environments, in the order of the map.
    units: list[str] = Field(default_factory=list)


class NodeShape(DomainModel):
    cpus: int = 0
    gpus: int = 0
    gpu_type: str = ""
    memory_mib: int = 0
    count: int = 0


class Partition(DomainModel):
    """One Slurm partition as the cluster reports it now."""

    name: str
    up: bool = True
    # Minutes; null: no limit.
    time_limit: int | None = None
    nodes: int = 0
    idle: int = 0
    mixed: int = 0
    allocated: int = 0
    shapes: list[NodeShape] = Field(default_factory=list)
    # The Slurm account a job must name here, "" when the user's default one will do; not
    # ``allowed``: none of the user's accounts may use it.
    account: str = ""
    allowed: bool = True
    # The job kinds of the machine that use it.
    kinds: list[str] = Field(default_factory=list)


class Partitions(DomainModel):
    partitions: list[Partition] = Field(default_factory=list)
    # Why there are none: the machine cannot be asked, or it has no Slurm.
    problem: str = ""
    # The home directory on the machine, "" when it is not known.
    home: str = ""
    observed: str | None = None


class SlurmCheck(DomainModel):
    """One thing that must be true before jobs work."""

    id: str
    label: str
    # ok: checked and fine; missing: checked and not there; unknown: cannot be checked from
    # here; info: worth knowing, nothing is wrong.
    state: Literal["ok", "missing", "unknown", "info"]
    detail: str = ""


class SlurmConfig(DomainModel):
    machine: str
    settings: SlurmSettings
    # The dashboard may write the settings (the machine's own file, with [container] and
    # [bundle]); else ``reason`` says why not.
    editable: bool = False
    reason: str = ""
    file: str = ""
    checks: list[SlurmCheck] = Field(default_factory=list)


class AllocationRequest(DomainModel):
    """What-if values for one allocation (computeMCP's ``--set``); null: the defaults."""

    nodes: int | None = Field(default=None, ge=1, le=10_000)
    gpus_per_node: int | None = Field(default=None, ge=1, le=1_000)
    cpus_per_node: int | None = Field(default=None, ge=1, le=100_000)
    mem_per_node: str | None = Field(default=None, max_length=20, pattern=_MEMORY)
    mode: AllocationMode | None = None
    # The job kind to ask for (null: the machine's default, or the shared job's for that one).
    job_kind: str | None = Field(default=None, pattern=_KIND)

    def overrides(self) -> dict[str, int | str]:
        out: dict[str, int | str] = {}
        for key, value in self.model_dump(exclude={"job_kind"}).items():
            if value not in (None, ""):
                out[key.replace("_", "-")] = value
        return out


class SlurmPlan(DomainModel):
    nodes: int = 1
    cpus_per_node: int | None = None
    gpus_per_node: int | None = None
    memory_per_node_mib: int | None = None
    exclusive: bool = False
    mode: str = ""


class SlurmPreview(DomainModel):
    """What sbatch and srun receive, as the gateway renders it."""

    unit: str
    plan: SlurmPlan
    sbatch: list[str] = Field(default_factory=list)
    srun: list[str] = Field(default_factory=list)
    connected: bool = False
    # The active shared job, which a start would reuse (null: none).
    shared_reuse: str | None = None
    settings_conflict: bool = False
    # A task could submit a private job now; null where there are none.
    quota_available: bool | None = None
    warning: str = ""


class SlurmJob(DomainModel):
    """A job of a multi-job unit: the shared one or a task's private one."""

    id: str
    unit: str
    kind: Literal["shared", "private"]
    # submitting, pending, starting, ready, stopping, terminal, submission_unknown
    state: str
    scheduler_state: str = ""
    slurm_id: str = ""
    node: str = ""
    # ISO times; ready: when its container answered.
    created: str | None = None
    ready: str | None = None
    ended: str | None = None
    reason: str = ""
    # The task (agent id) whose client owns a private job, and its name; "" if not known.
    task: str = ""
    task_name: str = ""
    owner: str = ""
    request: dict[str, int | str] = Field(default_factory=dict)
    # The machine's job kind it was submitted as ('' on a machine without kinds).
    job_kind: str = ""


class JobWhy(DomainModel):
    """Why a job waits or never started, as far as anyone can tell."""

    text: str = ""
    # What to do about it; "" when there is nothing to do but wait.
    fix: str = ""
    # Slurm's own word for it, and when it expects to start the job.
    reason: str = ""
    estimated_start: str | None = None


class SharedJobRequest(DomainModel):
    """The shared job has the size of the machine's shared kind; only the login may need more."""

    factor: str | None = Field(default=None, min_length=1, max_length=256)


class SharedJobResult(DomainModel):
    job: SlurmJob | None = None
    # Why an existing shared job was kept as it is ("" when nothing to say).
    note: str = ""


# ---------------------------------------------------------------------- the gateway's files


class GatewayFile(DomainModel):
    # As the editor names it: relative to the configuration directory.
    name: str
    path: str
    # Why it cannot be opened here ("": it can).
    reason: str = ""
    # The machines it defines.
    targets: list[str] = Field(default_factory=list)


class SessionLimits(DomainModel):
    """``[sessions]``: the terminal sessions agents hold in containers."""

    # Open at a time per client; every task has one client per unit.
    max_per_client: int = Field(default=16, ge=1, le=1000)
    # Seconds without input or output after which a session is closed.
    idle_timeout: int = Field(default=3600, ge=60, le=31_536_000)


class GatewayConfig(DomainModel):
    """The gateway's configuration as the Compute view edits it."""

    directory: str
    files: list[GatewayFile] = Field(default_factory=list)
    sessions: SessionLimits = Field(default_factory=SessionLimits)
    # Where [sessions] stands when it is not ``config.toml``: it is changed there.
    sessions_file: str = ""
    # Saved settings the running gateway does not use before a restart.
    restart: list[str] = Field(default_factory=list)
    # The dashboard can restart the gateway (it runs as a service).
    can_restart: bool = False


class GatewayFileText(DomainModel):
    name: str
    path: str
    text: str
    # Of ``text``: sent back when saving, which is refused when the file changed meanwhile.
    hash: str
    # Clients of the dashboard's tasks that stand in the file and are left out of ``text``.
    clients: int = 0
    # Tokens and hashes replaced by a placeholder.
    hidden: int = 0


class GatewayFileEdit(DomainModel):
    name: str = Field(max_length=500)
    text: str = Field(max_length=1_048_576)
    hash: str = Field(max_length=64)


class ConfigProblem(DomainModel):
    message: str
    # Counted from 1; null when it is not about one line of this file.
    line: int | None = None


class GatewayFileResult(DomainModel):
    """What a check found or a save did."""

    saved: bool = False
    # Why it was not saved, or could not be.
    problems: list[ConfigProblem] = Field(default_factory=list)
    # Changed settings that need a restart of the gateway instead of a reload.
    restart: list[str] = Field(default_factory=list)
    # Connected units that use their changed settings only when they connect again.
    reconnect: list[str] = Field(default_factory=list)
    # New or changed values that run a command, in words.
    commands: list[str] = Field(default_factory=list)
    note: str = ""
    # The file as it is now, after saving.
    file: GatewayFileText | None = None


# ---------------------------------------------------------------------- requests of agents

BridgeRequestAction = Literal["open", "create", "delete", "manage"]
# ``approved``: taken by the user's approval and being carried out; ``stale``: the world changed
# between the request and the approval, so nothing was done.
BridgeRequestState = Literal["pending", "approved", "done", "failed", "rejected", "stale"]


class EnvironmentSpec(DomainModel):
    """What a request for a new environment asks for: the checked fields of ``NewEnvironment``
    and nothing else (no host, no SSH option, no free text that reaches a command)."""

    name: str
    image: str | None = None
    gpus: list[GpuKind] | None = None
    idle_stop: int = 0


class BridgeRequest(DomainModel):
    """An agent's request to open, create or delete a bridge, or to manage the bridges of a
    machine; carried out only after the user approved exactly this (PLAN.md 7.2)."""

    id: str
    project: str
    # The agent that asked (holds ``bridges.spawn``) and the one the bridge is for.
    requested_by: str
    for_agent: str
    action: BridgeRequestAction
    # The unit opened, made (``<machine>.<env>``) or removed, and its machine (manage: both).
    target: str
    target_name: str = ""
    machine: str
    machine_name: str = ""
    # create: the new environment.
    environment: EnvironmentSpec | None = None
    # delete: the tasks that had the unit open when asked. More of them at approval: stale.
    closes: list[str] = Field(default_factory=list)
    # A unit that runs in Slurm jobs: the private jobs a task may submit there (the machine's
    # limit when asked; another one at approval: stale). Null on the login host.
    slurm_jobs: int | None = None
    # manage: the scope the agent serves (``BridgeMandate.scope``), and what the mandate covers
    # when asked: units offered to the agents ``covers``. Later offers and agents count as well.
    scope: str = ""
    scope_name: str = ""
    units: list[str] = Field(default_factory=list)
    covers: list[str] = Field(default_factory=list)
    # The agent's own words, clipped.
    reason: str = ""
    state: BridgeRequestState = "pending"
    created_at: str
    decided_at: str | None = None
    # What was done (done), or why not (failed, stale, rejected).
    result: str = ""
    error: str | None = None
    attention: str | None = None
    # Pending open and create requests: connecting needs the user's second factor now.
    needs_factor: bool = False


class BridgeAction(DomainModel):
    """One thing done under a mandate."""

    at: str
    # ``decline``: a waiting request of the agent was answered with no.
    action: Literal["open", "close", "decline"]
    agent: str
    agent_name: str = ""
    unit: str
    unit_name: str = ""
    # The acting agent's words; the host's for the access of the agent itself.
    reason: str = ""
    # close: running work was ended on purpose.
    forced: bool = False
    # The agent's own access, opened or closed by the host.
    own: bool = False
    # Why opening failed.
    error: str = ""


class BridgeMandate(DomainModel):
    """The user's one approval for an agent holding ``bridges.spawn`` to manage the bridges of
    one machine: open and close what the user offers to the agents in its scope (PLAN.md 7.2)."""

    id: str
    agent: str
    agent_name: str = ""
    project: str
    machine: str
    machine_name: str = ""
    # Where the agent was when the user approved: ``project:<id>`` or ``node:<group>``. Its
    # scope is everything there; in another place the mandate ends.
    scope: str
    scope_name: str = ""
    reason: str = ""
    request: str
    approved_at: str
    state: Literal["active", "ended"] = "active"
    ended_at: str | None = None
    end_reason: str = ""
    # The units its own access was tried for, each once, so a connection that dropped or was
    # closed is not opened again by itself. True: the host opened it and closes it at the end.
    own: dict[str, bool] = Field(default_factory=dict)
    # Read live: the units its own access covers now, those its running session does not see
    # before a restart, and the newest actions (newest first).
    access: list[str] = Field(default_factory=list)
    needs_restart: list[str] = Field(default_factory=list)
    actions: list[BridgeAction] = Field(default_factory=list)


class BridgeApproval(DomainModel):
    """The user's approval; ``factor`` goes once to the gateway's login and is never stored."""

    factor: str | None = Field(default=None, min_length=1, max_length=256)


# ---------------------------------------------------------------------- folders of a cluster

FolderAccess = Literal["ro", "rw"]
# An absolute path as computeMCP takes it; the gateway checks the folder itself.
_FOLDER = r"^/[^\x00-\x1f\x7f]*$"


class FolderRequest(DomainModel):
    """An agent's request for a folder of a Slurm cluster (computeMCP's data requests). The
    gateway keeps the request and what follows from it; this is who asked, for the user and the
    agents that decide, and who decided."""

    id: str
    project: str
    agent: str
    agent_name: str = ""
    # The unit whose jobs would see it, and its machine.
    unit: str
    unit_name: str = ""
    machine: str
    client: str
    path: str
    access: FolderAccess
    # The agent's own words, clipped.
    reason: str = ""
    # ``ended``: nobody decided, the bridge closed or the agent is gone.
    state: Literal["pending", "approved", "denied", "cancelled", "ended"] = "pending"
    created_at: str
    decided_at: str | None = None
    # ``user`` or the agent that decided.
    decided_by: str = ""
    decided_by_name: str = ""
    # Why it was denied, or ended.
    note: str = ""
    # Approved: the folder without symbolic links, and what the agent may do there.
    approved_path: str = ""
    approved_access: FolderAccess | None = None
    handle: str = ""
    grant: str = ""
    attention: str | None = None


class Folder(DomainModel):
    """A folder of a cluster an agent may name in its jobs (computeMCP's data grants). It ends
    when it is revoked or the agent's bridge closes."""

    id: str
    handle: str = ""
    agent: str
    agent_name: str = ""
    unit: str
    unit_name: str = ""
    machine: str
    path: str
    # Where the jobs see it.
    mount_path: str = ""
    access: FolderAccess
    approved_at: str | None = None
    # ``user`` or the agent that approved it.
    approved_by: str = ""
    approved_by_name: str = ""


class FolderApproval(DomainModel):
    """``access``: ``ro`` gives reading only although writing was asked for; null: as asked."""

    access: FolderAccess | None = None


class FolderDenial(DomainModel):
    reason: str = Field(default="", max_length=600)


class NewFolder(DomainModel):
    """A folder the user gives an agent that has the bridge open."""

    agent: str = Field(min_length=1, max_length=200)
    unit: str = Field(min_length=1, max_length=80)
    path: str = Field(min_length=2, max_length=1000, pattern=_FOLDER)
    access: FolderAccess = "ro"


class FolderRevoked(DomainModel):
    """What ``revoke`` could not end: jobs that run keep the folder until they are over."""

    running: int = 0


ComputeTopology.model_rebuild()
