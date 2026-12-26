"""``TerokRuntime``: each agent is a CLI-mode terok task (PLAN.md sections 5 and 9)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import posixpath
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from agent_dashboard.config import Config
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.projects import Project, RuntimeBinding
from agent_dashboard.files import destination as dest
from agent_dashboard.messaging.mailbox import Mailbox
from agent_dashboard.runtime.base import (
    AgentPaths,
    AgentRuntime,
    AgentSession,
    EmbedResult,
    RuntimeFailure,
    RuntimeInfo,
    RuntimeStatus,
    SetupRequired,
    SetupStep,
)
from agent_dashboard.runtime.claude_api.runtime import (
    CHECK_ROUTE,
    CLAUDE_ISOLATION_ENV,
    CLAUDE_SESSION_META,
    headless_launch,
)
from agent_dashboard.runtime.claude_api.session import ClaudeApiSession
from agent_dashboard.runtime.providers import OPENCODE_PROVIDERS, Providers
from agent_dashboard.runtime.terok import ownfiles
from agent_dashboard.runtime.terok.cli import TerokCli, TerokError
from agent_dashboard.runtime.terok.container import ContainerFiles, candidates
from agent_dashboard.runtime.terok.session import TerokSession
from agent_dashboard.runtime.terok.updates import TaskContainer
from agent_dashboard.shared.folder import CONTAINER_PATH, SharedFolder, SharedFolders, link_slot

CONTAINER_HOME = "/home/dev"
CONTAINER_CONFIG = f"{CONTAINER_HOME}/.terok"
CONTAINER_MAILBOX = f"{CONTAINER_CONFIG}/network"
CONTAINER_WORKSPACE = "/workspace"
SHARED_TARGET = CONTAINER_PATH  # the shared folder, mounted read-only (PLAN.md 7.1)
LINK_ROOT = f"{SHARED_TARGET}/links"
EMBED_ROOT = f"{CONTAINER_WORKSPACE}/embedded"
SETUP_MOUNT = "terok-shared-mount:"
SETUP_FOREIGN = "terok-foreign-project:"
MARK_BEGIN = "<!-- agentDashboard:begin (managed by agentDashboard; edits here are replaced) -->"
MARK_END = "<!-- agentDashboard:end -->"
# Projects the dashboard created; link embeds into other projects need a second confirmation.
OWNED_PROJECTS = {"agent-dashboard-test"}
# terok projects the dashboard provisions for its projects are named PREFIX + project id
# (PLAN.md 11.3); only those are ever deleted by the dashboard.
PROVISION_PREFIX = "agentdash-"
# Projects whose L2 image a provisioned project may reuse (identical build context), besides
# other provisioned ones. ``AGENT_DASHBOARD_TEROK_IMAGE_FROM`` adds one.
IMAGE_SOURCES = ("agent-dashboard-test",)
PROJECT_CACHE_TTL = 60.0

ProgressSink = Callable[[str, str], None]
log = logging.getLogger(__name__)

# terok's effective_status (PLAN.md 9.2) mapped onto RuntimeStatus.state.
STATUS_MAP: dict[str, str] = {
    "running": "running",
    "init": "starting",
    "starting": "starting",
    "created": "stopped",
    "stopped": "stopped",
    "completed": "stopped",
    "failed": "error",
    "deleting": "stopped",
    "not found": "missing",
}


VAULT_LOCKED = (
    "terok's credential vault is locked, so no task can start. Run `terok vault unlock` in a "
    "terminal (`terok vault status` shows the state), then start the agent again."
)


def explain_terok_error(command: str, text: str) -> str:
    """terok's error text, or a plain explanation for failures with a known remedy."""
    lowered = text.lower()
    if "vault" in lowered and any(w in lowered for w in ("locked", "unavailable", "passphrase")):
        return f"{VAULT_LOCKED} (terok {command}: {text})"
    return f"terok {command}: {text}"


def outdated_image(error: str) -> bool:
    """terok refused an image or container built before its read-only task-input protocol."""
    lowered = error.lower()
    return "input protocol" in lowered and "rebuild the agent and project images" in lowered


def task_slug(agent: AgentNode) -> str:
    """terok task name: lowercase letters, digits, ``-`` and ``_``."""
    base = re.sub(r"[^a-z0-9_-]+", "-", agent.name.lower()).strip("-_")[:32] or "agent"
    return f"{base}-{agent.id.lower()}"[:48].strip("-")


def replace_marked_block(existing: str, block: str) -> str:
    """Put ``block`` between the markers, replacing an earlier block; idempotent."""
    pattern = re.compile(re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END) + r"\n?", re.S)
    cleaned = pattern.sub("", existing).rstrip()
    managed = f"{MARK_BEGIN}\n{block.strip()}\n{MARK_END}\n"
    return f"{cleaned}\n\n{managed}" if cleaned else managed


def _volume_specs(podman_args: list[str]) -> list[tuple[int, str]]:
    """``(index of the value, value)`` for each ``-v``/``--volume`` in podman args."""
    specs = []
    i = 0
    while i < len(podman_args):
        arg = podman_args[i]
        if arg in ("-v", "--volume") and i + 1 < len(podman_args):
            specs.append((i + 1, podman_args[i + 1]))
            i += 2
            continue
        for prefix in ("-v=", "--volume="):
            if arg.startswith(prefix):
                specs.append((i, arg[len(prefix) :]))
        i += 1
    return specs


def _drop_volumes(podman_args: list[str], target: str) -> list[str]:
    """``podman_args`` without the volumes mounted at ``target``."""
    drop = {i for i, value in _volume_specs(podman_args) if value.split(":")[1:2] == [target]}
    keep = []
    for i, arg in enumerate(podman_args):
        if i in drop or (i + 1 in drop and arg in ("-v", "--volume")):
            continue
        keep.append(arg)
    return keep


class TerokRuntime(AgentRuntime):
    name = "terok"

    def __init__(
        self,
        config: Config,
        cli: TerokCli | None,
        *,
        unavailable: str = "",
        on_progress: ProgressSink | None = None,
        owned_projects: set[str] | None = None,
        default_project: str | None = None,
    ) -> None:
        self.cli = cli
        self.unavailable = unavailable if cli is None or unavailable else ""
        if cli is None and not self.unavailable:
            self.unavailable = "terok is not installed"
        self.root = config.runtime_dir("terok")
        self.providers = Providers(config.config_dir / "providers.json")
        self.shared_folders = SharedFolders(config)
        self._shared_mounts: list[str] | None = None
        self.on_progress = on_progress
        self.owned_projects = set(OWNED_PROJECTS if owned_projects is None else owned_projects)
        self.default_project = default_project or os.environ.get("AGENT_DASHBOARD_TEROK_PROJECT")
        self.projects: dict[str, dict[str, Any]] = {}
        # Dashboard project id -> its binding (set by the terok feature to the projects
        # service); None in tests that build the runtime alone.
        self.binding_of: Callable[[str], RuntimeBinding | None] | None = None
        self.on_headless_session_id: Callable[[str, str], None] | None = None
        # The agent's MCP servers for a new session (the compute bridge sets it, PLAN.md 7.2):
        # dicts with ``name``, ``command``, ``args`` and ``env``.
        self.mcp_servers_of: Callable[[AgentNode], Awaitable[list[dict]]] | None = None
        self.config = config
        self._projects_at = 0.0
        self.progress: dict[str, str] = {}
        self.busy: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------ plumbing

    def _require_cli(self) -> TerokCli:
        if self.cli is None:
            raise RuntimeFailure(self.unavailable or "terok is not available")
        return self.cli

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def _report(self, agent_id: str, line: str) -> None:
        self.progress[agent_id] = line
        if self.on_progress:
            self.on_progress(agent_id, line)

    async def _call(self, agent: AgentNode | None, command: str, *args: str) -> Any:
        cli = self._require_cli()
        sink = (lambda line: self._report(agent.id, line)) if agent else None
        try:
            return await cli.call(command, *args, progress=sink)
        except TerokError as exc:
            raise RuntimeFailure(explain_terok_error(command, str(exc))) from exc

    def _state_path(self, agent_id: str) -> Path:
        return self.root / "tasks" / f"{agent_id}.json"

    def _load_state(self, agent: AgentNode) -> dict[str, Any] | None:
        path = self._state_path(agent.id)
        if path.exists():
            try:
                return json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                pass
        return None

    def _save_state(self, agent_id: str, state: dict[str, Any]) -> None:
        path = self._state_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        os.replace(tmp, path)

    @staticmethod
    def _new_state(project: str, task_id: str, info: dict[str, Any]) -> dict[str, Any]:
        task_dir = str(Path(info["tasks_root"]) / task_id)
        return {
            "project": project,
            "task_id": task_id,
            "container": f"{project}-cli-{task_id}",
            "task_dir": task_dir,
            "links": [],
            "recreate": False,
            "instructions": None,
        }

    def _state(self, agent: AgentNode) -> dict[str, Any]:
        state = self._load_state(agent)
        if state is None:
            raise RuntimeFailure("terok task not created yet")
        return state

    # ------------------------------------------------------------------ projects

    async def refresh_projects(self, force: bool = False) -> dict[str, dict[str, Any]]:
        if self.cli is None:
            return {}
        if not force and self.projects and time.monotonic() - self._projects_at < PROJECT_CACHE_TTL:
            return self.projects
        try:
            result = await self.cli.call("projects")
        except TerokError as exc:
            self.unavailable = f"terok project list failed: {exc}"
            return self.projects
        self.projects = {p["name"]: p for p in result.get("projects", [])}
        self._projects_at = time.monotonic()
        if self.unavailable.startswith("terok project list failed"):
            self.unavailable = ""
        return self.projects

    def _pick_project(self, agent: AgentNode) -> str:
        """The terok project of the agent's dashboard project (PLAN.md 11.3: one binding per
        project, none per agent)."""
        binding = self.binding_of(agent.project) if self.binding_of and agent.project else None
        if binding is not None and binding.target:
            return binding.target
        if self.binding_of is None:
            # The runtime used on its own (tests, older callers): an explicit project.
            project = (agent.runtime_options or {}).get("project") or self.default_project
            if project:
                return str(project)
        raise RuntimeFailure(
            "the project's terok project is not ready yet; start the agent again to set it up"
        )

    def is_owned(self, project: str) -> bool:
        return project in self.owned_projects or project.startswith(PROVISION_PREFIX)

    def describe(self) -> RuntimeInfo:
        names = sorted(self.projects)
        available = self.cli is not None and not self.unavailable
        detail = self.unavailable or (
            f"{len(names)} terok project(s)" if names else "no terok projects found yet"
        )
        return RuntimeInfo(
            name=self.name,
            label="terok (isolated container task)",
            isolated=True,
            # No per-agent option: the terok project is the dashboard project's binding.
            options_schema={"type": "object", "properties": {}},
            available=available,
            detail=detail,
        )

    # ------------------------------------------------------------------ project binding

    def provisioned_name(self, project_id: str) -> str:
        return f"{PROVISION_PREFIX}{project_id.lower()}"

    def binding_targets(self) -> list[dict[str, Any]]:
        """Existing terok projects a dashboard project may adopt (dashboard-provisioned ones
        excluded: each belongs to its own dashboard project)."""
        return [
            {"name": name, "owned": name in self.owned_projects}
            for name in sorted(self.projects)
            if not name.startswith(PROVISION_PREFIX)
        ]

    def _image_sources(self) -> list[str]:
        extra = os.environ.get("AGENT_DASHBOARD_TEROK_IMAGE_FROM", "")
        names = [n for n in (extra, *IMAGE_SOURCES) if n]
        names += sorted(n for n in self.projects if n.startswith(PROVISION_PREFIX))
        return list(dict.fromkeys(names))

    async def binding_valid(self, project: Project) -> bool:
        """False when a provisioned terok project disappeared (it is provisioned again)."""
        target = project.runtime_binding.target
        if not target or project.runtime_binding.mode != "provisioned":
            return True
        await self.refresh_projects()
        if target in self.projects:
            return True
        await self.refresh_projects(force=True)
        return target in self.projects

    async def prepare_project(
        self, project: Project, report: Callable[[str], None]
    ) -> RuntimeBinding:
        """Provision the terok project of a dashboard project (or check an adopted one).

        A provisioned project gets a seeded empty bare repository as upstream, a
        ``project.yml`` that already mounts the project's shared folder read-only at
        ``/agentdash``, its git gate and an image: an identical existing image is reused by
        tagging it; only when none exists is one built (once; later projects reuse it)."""
        cli = self._require_cli()
        binding = project.runtime_binding
        if binding.mode == "adopted" and binding.target:
            await self.refresh_projects(force=True)
            if binding.target not in self.projects:
                raise RuntimeFailure(
                    f"the adopted terok project {binding.target!r} no longer exists; choose "
                    "another one in the project settings (click the project tab)"
                )
            return RuntimeBinding(target=binding.target, mode="adopted", status="ready")
        name = self.provisioned_name(project.id)
        folder = self.shared_folders.for_project(project.id)
        folder.ensure()
        upstream = self.config.project_dir(project.id) / "upstream.git"
        report(f"creating terok project {name}")
        try:
            info = await cli.call(
                "provision",
                name,
                str(folder.root),
                str(upstream),
                json.dumps(self._image_sources()),
                progress=report,
            )
            if info.get("image") == "missing":
                report(
                    "no reusable container image found: building one (first time only, this "
                    "can take several minutes; later projects reuse it)"
                )
                await cli.call("build-image", name, progress=report)
        except TerokError as exc:
            reason = explain_terok_error("provision", str(exc))
            raise RuntimeFailure(
                f"setting up terok project {name} failed: {reason}"
                " The dashboard tries again at the next start; `terok project list` shows "
                "what exists."
            ) from exc
        info.pop("image", None)
        self.projects[name] = info
        if binding.bridge:
            # A re-provisioned project keeps the bridge switch (PLAN.md 7.2, WP-E2).
            report("adding the computeMCP client kit and Shield grant")
            await self._apply_bridge(name, True)
        return RuntimeBinding(target=name, mode="provisioned", status="ready", detail="")

    # ------------------------------------------------------------------ compute bridge mounts

    def _check_bridge_project(self, project: Project) -> str | None:
        """The provisioned terok project whose ``project.yml`` the dashboard may edit for the
        bridge, or None before provisioning. Adopted projects are refused."""
        binding = project.runtime_binding
        if binding.mode == "adopted":
            raise RuntimeFailure(
                f"the terok project {binding.target!r} was not created by the dashboard, so the "
                "dashboard does not change its project.yml; add the bridge mounts by hand as the "
                "bridge panel describes"
            )
        if not binding.target:
            return None
        if binding.target != self.provisioned_name(project.id):
            raise RuntimeFailure(f"{binding.target!r} is not this project's own terok project")
        return binding.target

    def _bridge_specs(self) -> list[str]:
        from agent_dashboard.bridge import mounts

        try:
            return mounts.volume_specs(mounts.kit_dir(self.config.state_dir))
        except FileNotFoundError as exc:
            raise RuntimeFailure(str(exc)) from None

    async def _apply_bridge(self, target: str, enabled: bool) -> bool:
        """Add (or remove) exactly the computeMCP client kit mount in ``run.podman_args`` and
        the gateway's Shield grant in ``shield.allow``, keeping every other option (and
        dropping the mounts of the former terok-slurm-bridge). Returns whether
        ``project.yml`` changed."""
        from agent_dashboard.bridge import mounts
        from agent_dashboard.bridge.gateway import gateway_port

        specs = self._bridge_specs() if enabled else []
        grant = mounts.shield_grant(gateway_port())
        changed = False
        async with self._lock(f"project:{target}"):
            info = await self._project_info(None, target)
            args = list(info.get("podman_args") or [])
            keep = args
            for mount_target in sorted(mounts.TARGETS):
                keep = _drop_volumes(keep, mount_target)
            wanted = keep + mounts.podman_args(specs)
            if wanted != args:
                info = await self._call(None, "set-podman-args", target, json.dumps(wanted))
                changed = True
            allow = list(info.get("shield_allow") or [])
            wanted_allow = [a for a in allow if a != grant] + ([grant] if enabled else [])
            if wanted_allow != allow:
                info = await self._call(None, "set-shield-allow", target, json.dumps(wanted_allow))
                changed = True
            self.projects[target] = info
        return changed

    async def set_bridge(self, project: Project, enabled: bool) -> tuple[bool, list[str]]:
        """Turn the bridge mounts of a dashboard-provisioned project on or off. Returns whether
        ``project.yml`` changed and the agents (ids) whose existing task is marked to get a
        fresh container at its next start (mounts apply only when a container is created)."""
        target = self._check_bridge_project(project)
        if target is None:
            if enabled:
                self._bridge_specs()  # fail now, not at the first start
            return False, []  # provisioning applies the switch
        changed = await self._apply_bridge(target, enabled)
        return changed, self._mark_tasks(target) if changed else []

    def _mark_tasks(self, target: str) -> list[str]:
        """Give every task of a terok project a fresh container at its next start; their
        agents' ids."""
        marked: list[str] = []
        for path in sorted((self.root / "tasks").glob("*.json")):
            try:
                state = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if state.get("project") == target:
                state["recreate"] = True
                self._save_state(path.stem, state)
                marked.append(path.stem)
        return marked

    async def build_image(self, target: str, refresh: bool, progress: Any) -> None:
        """Build the image of a project the dashboard provisioned; ``refresh`` fetches the
        current releases of the agent programs."""
        args = [target, "1"] if refresh else [target]
        try:
            async with self._lock(f"image:{target}"):
                await self._require_cli().call("build-image", *args, progress=progress)
        except TerokError as exc:
            raise RuntimeFailure(explain_terok_error("build-image", str(exc))) from exc

    async def containers(self, agents: list[AgentNode]) -> dict[str, TaskContainer]:
        """The containers of ``agents`` that the dashboard provisioned, by agent id: what
        their image is and whether the project has a newer one."""
        states = {a.id: self._load_state(a) or {} for a in agents}
        names = {
            i: s["container"]
            for i, s in states.items()
            if s.get("container") and s.get("project", "").startswith(PROVISION_PREFIX)
        }
        if not names:
            return {}
        shown = "{{.Name}} {{.Image}} {{.State.Status}}"
        # A container that is gone is only missing from the answer.
        _, out, _ = await ownfiles.podman("inspect", "--type=container", "--format", shown,
                                          *sorted(set(names.values())))  # fmt: skip
        found = {p[0].lstrip("/"): p for p in map(str.split, out.splitlines()) if len(p) == 3}
        tags = {n: f"localhost/{states[i]['project']}:l2-cli" for i, n in names.items()}
        images = sorted({p[1] for p in found.values()} | set(tags.values()))
        built: dict[str, tuple[str, str]] = {}
        if found:
            _, out, _ = await ownfiles.podman(
                "image", "inspect", "--format",
                '{{.Id}} {{.Created.Format "2006-01-02T15:04:05Z07:00"}} {{join .RepoTags ","}}',
                *images,
            )  # fmt: skip
            for line in out.splitlines():
                image, created, *names_of = line.split()
                for key in (image, *",".join(names_of).split(",")):
                    built[key] = (image, created)
        result = {}
        for agent_id, name in names.items():
            if name not in found:
                continue
            _, image, status = found[name]
            newest = built.get(tags[name])
            result[agent_id] = TaskContainer(
                running=status == "running",
                image_from=built.get(image, ("", None))[1],
                outdated=newest is not None and newest[0] != image,
                marked=bool(states[agent_id].get("recreate")),
            )
        return result

    async def any_image(self) -> str:
        """An image of the dashboard's projects, which has what installing a program needs."""
        shown = ["images", "--format", "{{.Repository}}:{{.Tag}}", "--sort", "created"]
        _, out, _ = await ownfiles.podman(*shown)
        for tag in out.split():
            name = tag.removeprefix("localhost/")
            if name.startswith(PROVISION_PREFIX) and name.endswith(":l2-cli"):
                return tag
        raise RuntimeFailure(
            "No project has a container image yet. The first start of an agent builds one with "
            "the current programs."
        )

    async def own_files(self, agent: AgentNode) -> list[str]:
        """What is copied into the agent's workspace before it gets a fresh container."""
        return await ownfiles.own_files(self._state(agent)["container"])

    async def _sees_shared(self, container: str) -> bool:
        """Whether the container has the dashboard's shared folder (older ones may not)."""
        code, out, _ = await ownfiles.podman("inspect", "--format", ownfiles.MOUNTS, container)
        return code == 0 and SHARED_TARGET in out.split()

    def mark_recreate(self, agent: AgentNode) -> None:
        """Give the agent's task a fresh container at its next start (changed mounts)."""
        state = self._load_state(agent)
        if state is not None and not state.get("recreate"):
            state["recreate"] = True
            self._save_state(agent.id, state)

    async def release_project(self, project: Project) -> str:
        """Delete the terok project the dashboard provisioned for ``project`` (never an
        adopted one). Returns what was deleted."""
        binding = project.runtime_binding
        name = self.provisioned_name(project.id)
        if binding.mode == "adopted" or self.cli is None:
            return ""
        if binding.target and binding.target != name:
            return ""
        try:
            await self.cli.call("deprovision", name)
        except TerokError as exc:
            raise RuntimeFailure(f"deleting terok project {name} failed: {exc}") from exc
        import shutil

        shutil.rmtree(self.config.project_dir(project.id) / "upstream.git", ignore_errors=True)
        self.projects.pop(name, None)
        return name

    def release_preview(self, project: Project) -> str:
        binding = project.runtime_binding
        if binding.mode == "provisioned" and binding.target:
            return (
                f"the terok project {binding.target} that the dashboard created for it, with "
                "its tasks, repository and gate"
            )
        return ""

    async def adopt_preview(self, project: Project, target: str) -> str:
        await self.refresh_projects(force=True)
        if target not in self.projects:
            raise RuntimeFailure(f"there is no terok project {target!r}")
        if target.startswith(PROVISION_PREFIX):
            raise RuntimeFailure(f"{target!r} belongs to another dashboard project")
        info = await self._call(None, "project", target)
        folder = self.shared_folders.for_project(project.id)
        if self._args_mount(folder.root, list(info.get("podman_args") or [])):
            return ""
        return (
            f"Adopting terok project {target!r} adds the read-only mount {folder.root} -> "
            f"{SHARED_TARGET} to its run.podman_args. Every task of {target!r} sees it (skills, "
            "the anet command) once its container is recreated; agents cannot write there."
            + (
                ""
                if target in self.owned_projects
                else f" {target!r} was not created by this dashboard; other work of yours may "
                "run in it."
            )
        )

    async def adopt(self, project: Project, target: str) -> RuntimeBinding:
        """Bind to an existing terok project, adding the shared mount (the user confirmed)."""
        await self.adopt_preview(project, target)
        folder = self.shared_folders.for_project(project.id)
        folder.ensure()
        async with self._lock(f"project:{target}"):
            info = await self._project_info(None, target)
            args = list(info.get("podman_args") or [])
            if not self._args_mount(folder.root, args):
                args = _drop_volumes(args, SHARED_TARGET) + [
                    "--volume",
                    f"{folder.root}:{SHARED_TARGET}:ro,z",
                ]
                self.projects[target] = await self._call(
                    None, "set-podman-args", target, json.dumps(args)
                )
        return RuntimeBinding(target=target, mode="adopted", status="ready")

    @staticmethod
    def _args_mount(root: Path, podman_args: list[str]) -> bool:
        for _, value in _volume_specs(podman_args):
            parts = value.split(":")
            if parts[1:2] == [SHARED_TARGET]:
                options = parts[2].split(",") if len(parts) > 2 else []
                return parts[0] == str(root) and "ro" in options
        return False

    # ------------------------------------------------------------------ lifecycle

    async def create(self, agent: AgentNode) -> str:
        await self.refresh_projects()
        project = self._pick_project(agent)
        if project not in self.projects:
            await self.refresh_projects(force=True)
        info = self.projects.get(project)
        if info is None:
            raise RuntimeFailure(f"unknown terok project {project!r}")
        self.busy[agent.id] = "creating"
        try:
            result = await self._call(agent, "new", project, task_slug(agent))
        finally:
            self.busy.pop(agent.id, None)
        task_id = str(result["task_id"])
        state = self._new_state(project, task_id, info)
        self._save_state(agent.id, state)
        return f"{project}/{task_id}"

    def _ensure_mailbox(self, state: dict[str, Any]) -> None:
        """Mailbox layout under ``agent-config/`` (agent-writable): no-follow helpers only."""
        config = Path(state["task_dir"]) / "agent-config"
        if config.is_dir():
            Mailbox(config / "network").ensure()

    def _files(self, state: dict[str, Any]) -> ContainerFiles:
        return ContainerFiles(self._require_cli().exec, state["container"])

    async def start(self, agent: AgentNode) -> None:
        state = self._state(agent)
        await self._require_setup(agent, state["project"])
        if not state.get("shared_mounted"):
            # Created before the project had the shared folder mount: recreate the container.
            state["recreate"] = True
        async with self._lock(agent.id):
            self.busy[agent.id] = "starting"
            try:
                try:
                    await self._start_or_recreate(agent, state)
                except RuntimeFailure as exc:
                    if not outdated_image(str(exc)):
                        raise
                    await self._rebuild_and_recreate(agent, state)
            finally:
                self.busy.pop(agent.id, None)
        state["shared_mounted"] = True
        self._save_state(agent.id, state)
        self._ensure_mailbox(state)
        if state.get("instructions") is not None:
            await self._write_instructions(state, state["instructions"])

    async def _start_or_recreate(self, agent: AgentNode, state: dict[str, Any]) -> None:
        if state.get("recreate"):
            status = await self._call(agent, "status", state["project"], state["task_id"])
            if status.get("container_state"):
                await self._save_own_files(agent, state)
                await self._call(agent, "recreate", state["project"], state["task_id"])
            else:
                await self._start(agent, state)
            state["recreate"] = False
            self._save_state(agent.id, state)
        else:
            await self._start(agent, state)

    async def _save_own_files(self, agent: AgentNode, state: dict[str, Any]) -> None:
        """A fresh container has none of the files the agent keeps outside its mounts: copy
        them into its workspace first. When that fails, the old container stays."""
        container = state["container"]
        paths = await ownfiles.own_files(container)
        if not paths:
            return
        self._report(agent.id, f"copying {', '.join(paths)} into the workspace")
        task_dir = Path(state["task_dir"])
        name = await ownfiles.save(container, paths, task_dir, self.workspace_dir(agent))
        self._report(agent.id, f"the files of the old container are in /workspace/{name}")

    async def missing_services(self, agent: AgentNode) -> dict[str, Any]:
        """terok's own services that did not come up for the agent's container, and why."""
        return await self._call(agent, "supervision", self._state(agent)["container"]) or {}

    async def _rebuild_and_recreate(self, agent: AgentNode, state: dict[str, Any]) -> None:
        """The project's images predate this terok (no task-input protocol label): build
        them again, then give the task a fresh container. Its workspace and the shared vendor
        configuration stay; only the container's own files are new."""
        project = state["project"]
        if not project.startswith("agentdash-"):
            raise RuntimeFailure(
                f"the images of the terok project {project} are from an older terok: run "
                f"`terok project build {project}` in a terminal, then press Start again"
            )
        self._report(
            agent.id,
            "the container image is from an older terok: building it again (this can take "
            "several minutes), then recreating the container",
        )
        await self._call(agent, "build-image", project)
        state["recreate"] = True
        self._save_state(agent.id, state)
        await self._start_or_recreate(agent, state)

    async def _start(self, agent: AgentNode, state: dict[str, Any]) -> None:
        flag = "1" if agent.unrestricted else "0"
        result = await self._call(agent, "start", state["project"], state["task_id"], flag)
        if result and result.get("container"):
            state["container"] = result["container"]
            self._save_state(agent.id, state)

    async def restart(self, agent: AgentNode) -> None:
        """Bounce the container in place (terok ``task restart``)."""
        state = self._state(agent)
        async with self._lock(agent.id):
            self.busy[agent.id] = "restarting"
            try:
                await self._call(agent, "restart", state["project"], state["task_id"])
            finally:
                self.busy.pop(agent.id, None)
        if state.get("instructions") is not None:
            await self._write_instructions(state, state["instructions"])

    async def stop(self, agent: AgentNode) -> None:
        state = self._load_state(agent)
        if state is None:
            return
        async with self._lock(agent.id):
            self.busy[agent.id] = "stopping"
            try:
                current = await self._call(agent, "status", state["project"], state["task_id"])
                if current.get("container_state") not in (None, "exited", "stopped"):
                    await self._call(agent, "stop", state["project"], state["task_id"])
            finally:
                self.busy.pop(agent.id, None)

    async def delete(self, agent: AgentNode) -> None:
        state = self._load_state(agent)
        if state is None:
            return
        async with self._lock(agent.id):
            self.busy[agent.id] = "deleting"
            try:
                result = await self._call(agent, "delete", state["project"], state["task_id"])
                warnings = (result or {}).get("warnings") or []
                left = await self._prune_leftovers(state)
            finally:
                self.busy.pop(agent.id, None)
        if left:
            raise RuntimeFailure(
                f"Deleting the task {state['task_id']} left {' and '.join(left)} behind"
                + (f" (terok: {'; '.join(warnings)})" if warnings else "")
                + ". Delete the agent again to retry."
            )
        if warnings:
            log.warning("terok delete of %s: %s", state["task_id"], "; ".join(warnings))
        self._state_path(agent.id).unlink(missing_ok=True)
        self.progress.pop(agent.id, None)

    @staticmethod
    async def _podman(*args: str) -> tuple[int, str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                "podman", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
            )
        except OSError as exc:
            return 127, str(exc)
        out, _ = await proc.communicate()
        return proc.returncode or 0, out.decode(errors="replace").strip()

    async def _prune_leftovers(self, state: dict[str, Any]) -> list[str]:
        """After terok's delete: remove the container (with its writable layer and anonymous
        volumes) and the task folder if they are still there; returns what could not be."""
        left = []
        container = state.get("container")
        if container:
            code, _ = await self._podman("container", "exists", container)
            if code == 0:
                await self._podman("rm", "--force", "--volumes", "--time", "10", container)
                if (await self._podman("container", "exists", container))[0] == 0:
                    left.append(f"the container {container}")
        task_dir = Path(state.get("task_dir") or "")
        own = task_dir.name == state.get("task_id") and len(task_dir.parts) > 4
        if state.get("task_dir") and own and task_dir.is_dir() and not task_dir.is_symlink():
            # Files the container wrote belong to sub-UIDs: remove inside the user namespace.
            await self._podman("unshare", "rm", "-rf", "--", str(task_dir))
            if task_dir.exists():
                left.append(f"the folder {task_dir}")
        return left

    async def status(self, agent: AgentNode) -> RuntimeStatus:
        busy = self.busy.get(agent.id)
        if busy:
            return RuntimeStatus(state="starting", detail=self.progress.get(agent.id, busy))
        state = self._load_state(agent)
        if state is None:
            return RuntimeStatus(state="missing", detail="task not created yet")
        if self.cli is None:
            return RuntimeStatus(state="unknown", detail=self.unavailable)
        try:
            result = await self.cli.call("status", state["project"], state["task_id"])
        except TerokError as exc:
            return RuntimeStatus(state="unknown", detail=str(exc))
        return self._map_status(result)

    @staticmethod
    def _map_status(result: dict[str, Any]) -> RuntimeStatus:
        if not result.get("exists"):
            return RuntimeStatus(state="missing", detail=result.get("detail", ""))
        terok_status = result.get("status") or "unknown"
        mapped = STATUS_MAP.get(terok_status, "unknown")
        parts = [terok_status]
        if result.get("work_status"):
            parts.append(f"work: {result['work_status']}")
        if result.get("work_message"):
            parts.append(str(result["work_message"]))
        return RuntimeStatus(state=mapped, detail=" | ".join(parts))  # type: ignore[arg-type]

    # ------------------------------------------------------------------ paths

    def task_info(self, agent: AgentNode) -> dict[str, str] | None:
        """PLAN.md 11.1: ``{project, task_id, container, task_dir, workspace_dir}`` or None."""
        state = self._load_state(agent)
        if state is None:
            return None
        return {
            "project": state["project"],
            "task_id": state["task_id"],
            "container": state["container"],
            "task_dir": state["task_dir"],
            "workspace_dir": str(Path(state["task_dir"]) / "workspace-dangerous"),
        }

    def mailbox_dir(self, agent: AgentNode) -> Path:
        return Path(self._state(agent)["task_dir"]) / "agent-config" / "network"

    def workspace_dir(self, agent: AgentNode) -> Path:
        return Path(self._state(agent)["task_dir"]) / "workspace-dangerous"

    def agent_paths(self, agent: AgentNode) -> AgentPaths:
        return AgentPaths(
            mailbox=CONTAINER_MAILBOX, workspace=CONTAINER_WORKSPACE, shared=SHARED_TARGET
        )

    # ------------------------------------------------------------------ shared folder

    def shared_for(self, agent: AgentNode) -> SharedFolder:
        """The shared folder this agent's project mounts at ``/agentdash``."""
        return self.shared_folders.for_agent(agent)

    def shared_spec(self, agent: AgentNode) -> str:
        return f"{self.shared_for(agent).root}:{SHARED_TARGET}:ro,z"

    def _has_shared_mount(self, agent: AgentNode, podman_args: list[str]) -> bool:
        """True when the args mount exactly this shared folder read-only at ``/agentdash``."""
        return self._args_mount(self.shared_for(agent).root, podman_args)

    async def _project_info(self, agent: AgentNode | None, project: str) -> dict[str, Any]:
        info = await self._call(agent, "project", project)
        self.projects[project] = info
        return info

    async def pending_setup(self, agent: AgentNode) -> list[SetupStep]:
        """The project needs the read-only shared folder mount (PLAN.md 7.1, 9.5) once."""
        state = self._load_state(agent)
        if state:
            project = state["project"]
        else:
            try:
                project = self._pick_project(agent)
            except RuntimeFailure:
                return []  # provisioned at the first start, with the mount already in place
        info = await self._project_info(agent, project)
        if self._has_shared_mount(agent, list(info.get("podman_args") or [])):
            return []
        foreign = None
        if not self.is_owned(project):
            foreign = f"{SETUP_FOREIGN}{project}"
        return [
            SetupStep(
                id=f"{SETUP_MOUNT}{project}",
                text=(
                    f"Add the dashboard's shared folder ({self.shared_for(agent).root}) as a "
                    f"read-only mount at {SHARED_TARGET} to run.podman_args of terok project "
                    f"{project!r}. Every task of that project sees it (skills, the anet "
                    "command, linked folders) "
                    "once its container is recreated; agents cannot write there."
                    + (
                        f" The project {project!r} was not created by this dashboard; other work "
                        "of yours may run in it, so confirm a second time."
                        if foreign
                        else ""
                    )
                ),
                second_confirmation=foreign,
            )
        ]

    async def apply_setup(self, agent: AgentNode, confirmed: list[str]) -> list[SetupStep]:
        steps = await self.pending_setup(agent)
        remaining = []
        for step in steps:
            ok = step.id in confirmed and (
                step.second_confirmation is None or step.second_confirmation in confirmed
            )
            if not ok:
                remaining.append(step)
                continue
            project = step.id.removeprefix(SETUP_MOUNT)
            self.shared_for(agent).ensure()
            async with self._lock(f"project:{project}"):
                info = await self._project_info(agent, project)
                args = list(info.get("podman_args") or [])
                if not self._has_shared_mount(agent, args):
                    spec = self.shared_spec(agent)
                    args = _drop_volumes(args, SHARED_TARGET) + ["--volume", spec]
                    info = await self._call(agent, "set-podman-args", project, json.dumps(args))
                    self.projects[project] = info
        return remaining

    async def _require_setup(self, agent: AgentNode, project: str) -> None:
        steps = await self.pending_setup(agent)
        if steps:
            raise SetupRequired(steps)

    # ------------------------------------------------------------------ instructions

    async def install_instructions(self, agent: AgentNode, text: str) -> None:
        state = self._state(agent)
        state["instructions"] = text
        self._save_state(agent.id, state)
        await self._write_instructions(state, text)
        await self._link_skills(agent, state)

    async def _write_instructions(self, state: dict[str, Any], text: str) -> None:
        """Merge the managed block into ``instructions.md`` inside the container (the file and
        its directory belong to the agent, so the host never opens them itself)."""
        files = self._files(state)
        path = f"{CONTAINER_CONFIG}/instructions.md"
        existing_raw = await files.read(path)
        if existing_raw is None:
            log.warning("%s in %s is too large; replacing it", path, state["container"])
            existing = ""
        else:
            existing = existing_raw.decode("utf-8", errors="replace")
        header = (
            "## agentDashboard\n\n"
            f"Your mailbox is `{CONTAINER_MAILBOX}`; the environment variable `AGENT_NET_DIR` "
            "points there in dashboard sessions. The network CLI is "
            f"`{SHARED_TARGET}/bin/anet` (on `PATH` as `anet` in dashboard sessions). Skills "
            f"and linked folders are in the read-only `{SHARED_TARGET}/`.\n"
        )
        updated = replace_marked_block(existing, header + "\n" + text)
        if updated != existing:
            await files.write(path, updated.encode())

    async def _link_skills(self, agent: AgentNode, state: dict[str, Any]) -> None:
        """Expose the agent's skills in the cross-vendor place CLIs discover them
        (``/workspace/.agents/skills``, read by Codex and opencode, pointing at its view in the
        shared folder), unless the checkout has its own. Claude, which runs without project
        settings (PLAN.md 9.8), and every other CLI find them through the index in their
        instructions. Done in the container; the link is excluded from git there."""
        files = self._files(state)
        target = f"{SHARED_TARGET}/agents/{agent.id}/skills"
        try:
            if await files.link_skills(CONTAINER_WORKSPACE, target) == "linked":
                await files.exclude(CONTAINER_WORKSPACE, "/.agents/skills")
        except RuntimeFailure as exc:  # a convenience only; the index names the skills
            log.warning("linking skills for %s failed: %s", agent.id, exc)

    # ------------------------------------------------------------------ embeds

    def link_preview(self, agent: AgentNode, source: Path) -> dict:
        """What a link embed would change, for the UI to show before the user confirms."""
        state = self._state(agent)
        project = state["project"]
        target = f"{LINK_ROOT}/{link_slot(source)}"
        return {
            "project": project,
            "owned": self.is_owned(project),
            "needs_second_confirmation": not self.is_owned(project),
            "mount": f"{source.resolve()}:{target}:ro",
            "agent_path": target,
            "affects": "every task of the project, after its container is recreated",
            "needs_recreate": True,
            "warning": (
                f"Linking changes run.podman_args of terok project {project!r}. All its tasks "
                f"see the read-only mount at {target} once their containers are recreated; this "
                "agent's container is recreated at its next start."
            ),
        }

    async def embed(
        self,
        agent: AgentNode,
        source: Path,
        mode: Literal["copy", "link"],
        *,
        confirm_project: str | None = None,
        destination: str | None = None,
        run: str = "",
    ) -> EmbedResult:
        source = Path(source)
        if not source.exists():
            raise RuntimeFailure(f"{source} does not exist")
        if mode == "copy":
            return await self._embed_copy(agent, source, destination, run)
        return await self._embed_link(agent, source, confirm_project)

    async def shared_paths(self, agent: AgentNode) -> list[str]:
        """terok's CLI config mounts: one host folder in every task (``~/.claude``...)."""
        if self._shared_mounts is None:
            found = await self._call(None, "shared-mounts")
            self._shared_mounts = [
                "~" + p[len(CONTAINER_HOME) :]
                for p in found.get("paths", [])
                if p.startswith(CONTAINER_HOME + "/")
            ]
        return self._shared_mounts

    async def _embed_copy(
        self, agent: AgentNode, source: Path, destination: str | None = None, run: str = ""
    ) -> EmbedResult:
        """Stream the staged copy into the container: to ``destination``, else into
        ``/workspace/embedded/``; then run ``run`` there."""
        state = self._state(agent)
        files = self._files(state)
        if destination:
            shared = await self.shared_paths(agent)
            entries = None
            if source.is_dir() and any(
                dest.inside(root, destination) for root in [*dest.RESERVED, *shared]
            ):
                entries = [p.relative_to(source).as_posix() for p in source.rglob("*")]
            dest.refuse_shared(destination, shared, entries)
            target = await files.put_at(dest.container_path(destination), source)
            detail = f"agent sees it at {target}"
            if dest.inside(destination, dest.WORKSPACE) and destination != dest.WORKSPACE:
                rel = destination[len(dest.WORKSPACE) :]
                if await files.exclude(CONTAINER_WORKSPACE, rel + ("/" if source.is_dir() else "")):
                    detail += "; kept out of git via .git/info/exclude"
        else:
            target = await files.put(EMBED_ROOT, candidates(source.name), source)
            excluded = await files.exclude(CONTAINER_WORKSPACE, "/embedded/")
            detail = f"agent sees it at {target}"
            if excluded:
                detail += "; kept out of git via .git/info/exclude"
        if run:
            where = target if source.is_dir() else posixpath.dirname(target)
            output = await files.run(where, run)
            last = next((line for line in reversed(output.splitlines()) if line.strip()), "")
            detail += f"; ran {run!r}" + (f": {last[:200]}" if last else "")
        return EmbedResult(target_path=target, detail=detail)

    async def _embed_link(
        self, agent: AgentNode, source: Path, confirm_project: str | None
    ) -> EmbedResult:
        state = self._state(agent)
        project = state["project"]
        if not self.is_owned(project) and confirm_project != project:
            preview = self.link_preview(agent, source)
            raise RuntimeFailure(
                f"{preview['warning']} Project {project!r} was not created by the dashboard; "
                f"confirm with confirm_project={project!r}."
            )
        resolved = source.resolve()
        slot = link_slot(resolved)
        target = f"{LINK_ROOT}/{slot}"
        # The shared mount is read-only, so the mount point must exist on the host already.
        self.shared_for(agent).make_mountpoint(slot, resolved.is_dir())
        spec = f"{resolved}:{target}:ro,z"
        async with self._lock(f"project:{project}"):
            info = await self._project_info(agent, project)
            args = list(info.get("podman_args") or [])
            present = [v for _, v in _volume_specs(args) if v.split(":")[1:2] == [target]]
            if not present:
                args += ["--volume", spec]
                info = await self._call(agent, "set-podman-args", project, json.dumps(args))
                self.projects[project] = info
        if target not in state.get("links", []):
            state["links"] = [*state.get("links", []), target]
        state["recreate"] = True
        self._save_state(agent.id, state)
        return EmbedResult(
            target_path=target,
            detail=(
                f"mounted read-only at {target} in project {project!r}; applies after the "
                "container is recreated (at the agent's next start), for every task of the project"
            ),
        )

    async def remove_embed(self, agent: AgentNode, target_path: str) -> None:
        state = self._state(agent)
        if target_path.startswith(LINK_ROOT + "/") or target_path in state.get("links", []):
            await self._remove_link(agent, state, target_path)
            return
        name = self._embed_name(state, target_path)
        await self._files(state).remove(f"{EMBED_ROOT}/{name}")

    @staticmethod
    def _embed_name(state: dict[str, Any], target_path: str) -> str:
        """The single name below ``embedded/`` (container path, or an older host path)."""
        host_root = f"{Path(state['task_dir']) / 'workspace-dangerous' / 'embedded'}/"
        for prefix in (EMBED_ROOT + "/", host_root):
            if target_path.startswith(prefix):
                name = target_path[len(prefix) :]
                if name and "/" not in name and name not in (".", ".."):
                    return name
        raise RuntimeFailure(f"{target_path} is not an embed of this agent")

    def _link_users(self, target: str, project: str | None = None) -> list[str]:
        """Agents (by state file) whose task uses the link ``target``."""
        users = []
        for path in (self.root / "tasks").glob("*.json"):
            try:
                other = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if target in other.get("links", []) and (
                project is None or other.get("project") == project
            ):
                users.append(path.stem)
        return users

    async def _remove_link(self, agent: AgentNode, state: dict[str, Any], target: str) -> None:
        project = state["project"]
        state["links"] = [t for t in state.get("links", []) if t != target]
        state["recreate"] = True
        self._save_state(agent.id, state)
        if self._link_users(target, project):
            return  # another agent of the project still uses the mount
        async with self._lock(f"project:{project}"):
            info = await self._project_info(agent, project)
            args = list(info.get("podman_args") or [])
            keep = _drop_volumes(args, target)
            if keep != args:
                info = await self._call(agent, "set-podman-args", project, json.dumps(keep))
                self.projects[project] = info
        if not self._link_users(target) and target.startswith(LINK_ROOT + "/"):
            self.shared_for(agent).remove_link(target.removeprefix(LINK_ROOT + "/"))

    # ------------------------------------------------------------------ sessions

    async def opencode_login_command(self, agent: AgentNode) -> list[str]:
        why = "Start the Terok agent before signing in to OpenCode."
        return await self._interactive(agent, why, "opencode", "auth", "login")

    async def shell_command(self, agent: AgentNode) -> list[str]:
        """A shell in the agent's workspace, inside its container."""
        why = "Start the agent first: its container is not running."
        return await self._interactive(agent, why, "bash", "-l")

    async def _interactive(self, agent: AgentNode, stopped: str, *command: str) -> list[str]:
        state = self.task_info(agent)
        if not state or (await self.status(agent)).state != "running":
            raise RuntimeFailure(stopped)
        podman = self._require_cli().podman
        return [podman, "exec", "-it", "-w", CONTAINER_WORKSPACE, state["container"], *command]

    async def open_session(self, agent: AgentNode, resume: str | None) -> AgentSession:
        cli = self._require_cli()
        state = self._state(agent)
        provider = agent.agent_cli
        if provider not in self.providers.all():
            raise RuntimeFailure(f"agent CLI {agent.agent_cli!r} is not supported by terok")
        self._ensure_mailbox(state)
        servers_of = getattr(self, "mcp_servers_of", None)
        servers = await servers_of(agent) if servers_of else []
        programs_of = getattr(self, "programs_of", None)
        programs, programs_env = "", {}
        if programs_of and await self._sees_shared(state["container"]):
            programs, programs_env = await programs_of(
                provider, self.shared_for(agent).root, SHARED_TARGET
            )
        if provider == "claude-api":
            code, _, _ = await cli.exec(state["container"], ["sh", "-c", CHECK_ROUTE], user="dev")
            if code:
                raise RuntimeFailure(
                    "This Terok task has no Claude API vault route. Save the key under "
                    "Dashboard settings → Claude API, then create a task with that credential."
                )
            if resume:
                try:
                    uuid.UUID(resume)
                except ValueError:
                    resume = None
            return ClaudeApiSession(
                resume or str(uuid.uuid4()),
                resumable=resume is not None,
                model=agent.model,
                plan=agent.options.plan_mode,
                launcher=lambda model, session_id, resumable, plan: headless_launch(
                    agent,
                    podman=cli.podman,
                    container=state["container"],
                    workspace=CONTAINER_WORKSPACE,
                    mailbox=CONTAINER_MAILBOX,
                    shared_bin=f"{SHARED_TARGET}/bin",
                    instructions=state.get("instructions"),
                    model=model,
                    session_id=session_id,
                    resume=resumable,
                    mcp_servers=servers,
                    plan=plan,
                    programs=programs,
                ),
                log_path=self.root / "logs" / f"{agent.id}.claude-api.log",
                on_session_id=(
                    lambda session_id: (
                        self.on_headless_session_id(agent.id, session_id)
                        if self.on_headless_session_id
                        else None
                    )
                ),
            )
        env: dict[str, str] = {
            "AGENT_NET_DIR": CONTAINER_MAILBOX,
            "AGENT_DASHBOARD_BIN": f"{SHARED_TARGET}/bin",
            "TEROK_UNRESTRICTED": "1" if agent.unrestricted else "0",
        }
        if programs:
            env |= {"AGENT_DASHBOARD_PROGRAMS": programs, **programs_env}
        meta: dict[str, Any] = {}
        if provider == "claude":
            # terok shares one ~/.claude across all tasks: no auto memory and no user or
            # project settings (CLAUDE.md, MCP servers, skills of other work), PLAN.md 9.8.
            env |= CLAUDE_ISOLATION_ENV
            meta = CLAUDE_SESSION_META
        if provider == "opencode" or provider in OPENCODE_PROVIDERS:
            if agent.unrestricted:
                env["OPENCODE_PERMISSION"] = '{"*":"allow"}'
            # opencode also reads Claude's files (~/.claude/CLAUDE.md, .claude/skills); the
            # shared ~/.claude holds other work's, and guidance comes vendor-neutrally (9.8).
            env["OPENCODE_DISABLE_CLAUDE_CODE"] = "1"
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps(
                {"instructions": [f"{CONTAINER_CONFIG}/instructions.md"]}
            )
            if provider in OPENCODE_PROVIDERS:
                # ``<id> --version`` writes the provider's config (base URL, key, models) and
                # runs ``opencode --version``; its output goes to stderr, stdout is ACP's.
                script = (
                    f"command -v {provider}-acp >/dev/null || {{ echo 'this image has no "
                    f"{provider}; rebuild it (terok project build)' >&2; exit 127; }}; "
                    f"{provider} --version >&2 && exec {provider}-acp"
                )
                argv = cli.acp_argv(state["container"], "sh", env, "-c", script)
            else:
                argv = cli.acp_argv(state["container"], "opencode", env, "acp")
        else:
            argv = cli.acp_argv(state["container"], f"terok-{provider}-acp", env)
        session = TerokSession(
            argv,
            cwd=CONTAINER_WORKSPACE,
            meta=meta,
            # The Terok Codex proxy can serve prompts without the native compact endpoint.
            native_compact={"claude": True, "codex": False}.get(provider),
            stderr_log=self.root / "logs" / f"{agent.id}.acp.log",
            # ACP subagent mode (PLAN.md 11.4.1); ``AGENT_DASHBOARD_ACP_SUBAGENTS=0`` falls back
            # to the legacy mapping in case the mode misbehaves with a real adapter.
            subagents=os.environ.get("AGENT_DASHBOARD_ACP_SUBAGENTS", "1") != "0",
            # Set as ACP session config options (PLAN.md 11.11).
            model=agent.model,
            effort=agent.effort,
            thinking=agent.thinking,
            permission_mode="bypassPermissions"
            if provider == "claude" and agent.unrestricted
            else None,
            plan=agent.options.plan_mode,
            mcp_servers=[acp_stdio_server(s) for s in servers],
        )
        return await session.start(resume)


def acp_stdio_server(server: dict) -> Any:
    """An ACP ``McpServerStdio`` from the bridge's plain description."""
    from acp.schema import EnvVariable, McpServerStdio

    return McpServerStdio(
        name=server["name"],
        command=server["command"],
        args=list(server.get("args") or []),
        env=[EnvVariable(name=k, value=v) for k, v in (server.get("env") or {}).items()],
    )
