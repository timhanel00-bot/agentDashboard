"""Dashboard projects (PLAN.md 11.3): ``services.projects``.

A project is one dashboard: its own graph, messages and attention items, and one runtime
binding (for terok: the terok project every agent of the project runs in). The first project
exists from the start, so the user is always in one:

* a fresh install gets ``empty_project`` (the presets package adds its orchestrator);
* a database from before projects gets ``Default`` and every node, channel, message and
  attention item moves into it.

Events: ``project.created``, ``project.updated`` (the ``ProjectView``) and ``project.deleted``
``{id}``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.projects import Project, ProjectView, RuntimeBinding
from agent_dashboard.domain.settings import SettingsOverrides
from agent_dashboard.events import EventBus, now_iso
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.store import Store, dumps, new_id

if TYPE_CHECKING:
    from agent_dashboard.graph.service import GraphService
    from agent_dashboard.runtime import RuntimeRegistry
    from agent_dashboard.settings.service import SettingsService

log = logging.getLogger(__name__)

FIRST_PROJECT = "empty_project"
MIGRATED_PROJECT = "Default"
NEW_PROJECT = "new_project"
MAX_NAME = 80
_NAME_SPACE = re.compile(r"\s+")

ProgressSink = Callable[[str], None]


def clean_name(name: str) -> str:
    name = _NAME_SPACE.sub(" ", name).strip()[:MAX_NAME]
    if not name:
        raise GraphError("a project needs a name")
    return name


class ProjectService:
    def __init__(
        self,
        store: Store,
        bus: EventBus,
        graph: GraphService,
        runtimes: RuntimeRegistry,
        settings: SettingsService,
    ) -> None:
        self.store = store
        self.bus = bus
        self.graph = graph
        self.runtimes = runtimes
        self.settings = settings
        self._bind_locks: dict[str, asyncio.Lock] = {}
        graph.default_project = self.default_id

    # ------------------------------------------------------------------ reading

    def list(self) -> list[Project]:
        rows = self.store.query("SELECT data FROM projects ORDER BY ord, rowid")
        return [Project.model_validate_json(r["data"]) for r in rows]

    def get(self, project_id: str) -> Project:
        row = self.store.query_one("SELECT data FROM projects WHERE id=?", [project_id])
        if row is None:
            raise NotFound(f"unknown project {project_id}")
        return Project.model_validate_json(row["data"])

    def exists(self, project_id: str) -> bool:
        return self.store.query_one("SELECT 1 FROM projects WHERE id=?", [project_id]) is not None

    def default_id(self) -> str:
        row = self.store.query_one("SELECT id FROM projects ORDER BY ord, rowid LIMIT 1")
        return row["id"] if row else ""

    def resolve(self, project_id: str | None) -> str:
        """The given project (checked), or the first one when none is given."""
        if project_id:
            self.get(project_id)
            return project_id
        default = self.default_id()
        if not default:
            raise NotFound("there is no project")
        return default

    def names(self) -> dict[str, str]:
        return {p.id: p.name for p in self.list()}

    def effective_runtime(self, project: Project) -> str:
        if project.runtime:
            try:
                self.runtimes.get(project.runtime)
                return project.runtime
            except KeyError:
                pass
        return self.runtimes.default

    def runtime_for(self, project_id: str | None) -> str:
        """The runtime new agents of a project get."""
        return self.effective_runtime(self.get(self.resolve(project_id)))

    def view(self, project: Project) -> ProjectView:
        rows = self.store.query("SELECT kind, data FROM nodes")
        nodes = agents = 0
        for row in rows:
            if json.loads(row["data"]).get("project") == project.id:
                nodes += 1
                agents += row["kind"] == "agent"
        return ProjectView(
            **project.model_dump(),
            effective_runtime=self.effective_runtime(project),
            effective_settings=self.settings.of(project),
            agents=agents,
            nodes=nodes,
        )

    def binding(self, project_id: str) -> RuntimeBinding | None:
        try:
            return self.get(project_id).runtime_binding
        except NotFound:
            return None

    # ------------------------------------------------------------------ writing

    def _save(self, project: Project, event: str = "project.updated") -> Project:
        self.store.execute(
            "INSERT INTO projects(id, ord, data) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "ord=excluded.ord, data=excluded.data",
            [project.id, project.order, dumps(project.model_dump(mode="json"))],
        )
        self.bus.publish(event, self.view(project))
        return project

    def _unique_name(self, base: str) -> str:
        taken = {p.name for p in self.list()}
        if base not in taken:
            return base
        n = 2
        while f"{base}_{n}" in taken:
            n += 1
        return f"{base}_{n}"

    def create(
        self,
        name: str | None = None,
        runtime: str | None = None,
        settings: SettingsOverrides | None = None,
    ) -> Project:
        if runtime:
            self.runtimes.get(runtime)  # unknown runtime -> 400
        order = max((p.order for p in self.list()), default=-1) + 1
        project = Project(
            id=new_id(),
            name=clean_name(name) if name else self._unique_name(NEW_PROJECT),
            order=order,
            runtime=runtime or None,
            created_at=now_iso(),
            settings=settings or SettingsOverrides(),
        )
        return self._save(project, "project.created")

    def update(
        self,
        project_id: str,
        *,
        name: str | None = None,
        runtime: str | None = None,
        bridge_targets: list[str] | None = None,
        settings: SettingsOverrides | None = None,
    ) -> tuple[Project, int]:
        """Rename, or change the runtime of a project. Returns the project and the number of
        agents that keep their runtime because they already have a backend object (task)."""
        project = self.get(project_id)
        kept = 0
        if name is not None:
            project.name = clean_name(name)
        if bridge_targets is not None:
            project.bridge_targets = sorted({t.strip() for t in bridge_targets if t.strip()})
        if settings is not None:
            project.settings = settings
        if runtime is not None:
            if runtime:
                self.runtimes.get(runtime)
            project.runtime = runtime or None
            target = self.effective_runtime(project)
            for agent in self.agents(project_id):
                if agent.runtime == target:
                    continue
                if agent.runtime_ref:
                    kept += 1
                    continue
                self.graph.update_agent(agent.id, runtime=target)
        return self._save(project), kept

    def reorder(self, ids: list[str]) -> list[Project]:
        projects = {p.id: p for p in self.list()}
        if set(ids) != set(projects) or len(ids) != len(projects):
            raise GraphError("the order must name every project exactly once")
        with self.store.tx():
            for index, project_id in enumerate(ids):
                project = projects[project_id]
                if project.order != index:
                    project.order = index
                    self._save(project)
        return self.list()

    def set_binding(self, project_id: str, binding: RuntimeBinding) -> Project:
        project = self.get(project_id)
        project.runtime_binding = binding
        return self._save(project)

    def agents(self, project_id: str) -> list[AgentNode]:
        return [a for a in self.graph.agents() if a.project == project_id]

    # ------------------------------------------------------------------ runtime binding

    def _bind_lock(self, project_id: str) -> asyncio.Lock:
        return self._bind_locks.setdefault(project_id, asyncio.Lock())

    async def ensure_bound(
        self, project_id: str, runtime_name: str, progress: ProgressSink
    ) -> None:
        """Make the runtime ready for the project before an agent's first start (terok:
        provision the project's terok project). The first caller does the work; others wait.
        Raises the runtime's failure, with the reason stored on the project."""
        runtime = self.runtimes.get(runtime_name)
        prepare = getattr(runtime, "prepare_project", None)
        if prepare is None:
            return
        async with self._bind_lock(project_id):
            project = self.get(project_id)
            binding = project.runtime_binding
            if binding.status == "ready" and binding.target:
                check = getattr(runtime, "binding_valid", None)
                if check is None or await check(project):
                    return

            def report(line: str) -> None:
                progress(line)
                current = self.get(project_id)
                current.runtime_binding.detail = line[:500]
                current.runtime_binding.status = "provisioning"
                self._save(current)

            report("preparing the project's runtime")
            try:
                result = await prepare(project, report)
            except Exception as exc:
                current = self.get(project_id)
                current.runtime_binding.status = "failed"
                current.runtime_binding.detail = str(exc)[:2000]
                self._save(current)
                raise
            current = self.get(project_id)
            # Settings of the binding (the bridge mounts) survive a re-provision; the runtime
            # applied them to the new backend object already.
            current.runtime_binding = result.model_copy(
                update={"bridge": current.runtime_binding.bridge}
            )
            self._save(current)

    # ------------------------------------------------------------------ deleting

    async def delete(self, project_id: str, sessions: Any, release: bool = True) -> list[str]:
        """Stop and delete the project's agents, remove its graph, messages and attention
        items, and (``release``) delete a backend object the dashboard provisioned for it.
        The last project cannot be deleted."""
        project = self.get(project_id)
        if len(self.list()) <= 1:
            raise GraphError("the last project cannot be deleted; create another one first")
        state = self.graph.load()
        part = state.view(project_id)
        for agent_id in [n.id for n in part.nodes.values() if isinstance(n, AgentNode)]:
            await sessions.dispose_agent(agent_id)
        top = [n.id for n in part.nodes.values() if n.parent is None]

        def remove(s: Any) -> list[str]:
            removed: list[str] = []
            for node_id in top:
                if node_id in s.nodes:
                    removed += s.remove_node(node_id)
            return removed

        removed = self.graph.mutate(remove)
        with self.store.tx():
            rows = self.store.query("SELECT id FROM messages WHERE project=?", [project_id])
            ids = [r["id"] for r in rows]
            for message_id in ids:
                self.store.execute("DELETE FROM message_recipients WHERE message=?", [message_id])
            self.store.execute("DELETE FROM messages WHERE project=?", [project_id])
            self.store.execute("DELETE FROM attention WHERE project=?", [project_id])
            for node_id in removed:
                self.store.execute("DELETE FROM transcript WHERE agent=?", [node_id])
            self.store.execute("DELETE FROM projects WHERE id=?", [project_id])
        if release:
            runtime_name = self.effective_runtime(project)
            try:
                runtime = self.runtimes.get(runtime_name)
                release_fn = getattr(runtime, "release_project", None)
                if release_fn is not None:
                    await release_fn(project)
            except Exception:
                log.exception("releasing the runtime of project %s failed", project_id)
        self.bus.publish("project.deleted", {"id": project_id})
        return removed

    # ------------------------------------------------------------------ first run and migration

    def ensure_ready(self) -> Project:
        """Make sure a project exists and that everything stored belongs to one (run once at
        build time, before the features start)."""
        projects = self.list()
        migrated = False
        if not projects:
            has_nodes = self.store.query_one("SELECT 1 FROM nodes LIMIT 1") is not None
            name = MIGRATED_PROJECT if has_nodes else FIRST_PROJECT
            project = Project(id=new_id(), name=name, order=0, created_at=now_iso())
            self.store.execute(
                "INSERT INTO projects(id, ord, data) VALUES(?,?,?)",
                [project.id, 0, dumps(project.model_dump(mode="json"))],
            )
            migrated = has_nodes
            log.info("created project %s (%s)", project.name, project.id)
        default = self.default_id()
        self.graph.mutate(lambda s: s.assign_projects(default))
        self.store.execute("UPDATE messages SET project=? WHERE project=''", [default])
        self.store.execute("UPDATE attention SET project=? WHERE project=''", [default])
        if migrated:
            self._adopt_migrated_binding(default)
        return self.get(default)

    def _adopt_migrated_binding(self, project_id: str) -> None:
        """Agents from before projects chose a terok project each; if they agree on one, the
        migrated project runs there (adopted: the dashboard never deletes it)."""
        chosen = {
            str(a.runtime_options.get("project"))
            for a in self.agents(project_id)
            if a.runtime_options.get("project")
        }
        if len(chosen) == 1:
            project = self.get(project_id)
            project.runtime_binding = RuntimeBinding(
                target=chosen.pop(), mode="adopted", status="ready"
            )
            self.store.execute(
                "UPDATE projects SET data=? WHERE id=?",
                [dumps(project.model_dump(mode="json")), project_id],
            )
