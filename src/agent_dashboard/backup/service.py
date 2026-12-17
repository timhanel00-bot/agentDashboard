"""Backups: export to a file, and restore from one (format: ``archive.py``).

One export or restore runs at a time, as a job the UI polls. A restore replaces the chosen
sections of each project with what the backup holds:

* everything it is about to replace goes into an automatic backup first;
* the project's agents are stopped and cannot start until it is done;
* an agent that still has its container keeps it, one that has none gets a new container at its
  next start. Its workspace files wait in ``<state>/restore`` until then;
* agents the backup does not know disappear from the dashboard, but their containers stay, so
  restoring the automatic backup brings them back complete.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import re
import shutil
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from agent_dashboard import safefs
from agent_dashboard.backup import trees
from agent_dashboard.backup.archive import ID, PRIVATE, Reader, Writer, read_rows
from agent_dashboard.backup.rows import replace_rows
from agent_dashboard.backup.trees import BadArchive
from agent_dashboard.domain.backups import (
    Backup,
    BackupExport,
    BackupImport,
    BackupJob,
    BackupList,
    BackupProject,
    BackupSections,
)
from agent_dashboard.domain.graph import LIVE_STATES, AgentNode
from agent_dashboard.domain.projects import Project
from agent_dashboard.events import now_iso
from agent_dashboard.files.policy import PathPolicy
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.services import Services
from agent_dashboard.settings import inherit
from agent_dashboard.skills.store import NAME_RE, read_tree
from agent_dashboard.store import dumps, new_id
from agent_dashboard.store.backup import backup_tables

log = logging.getLogger(__name__)

HELD = "this project is being restored from a backup; start the agent when that is done"


class BackupBusy(Exception):
    """Another export or restore runs."""


class BackupService:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.config = services.config
        self.folder = self.config.state_dir / "backups"
        self.pending = self.config.state_dir / "restore"
        self.tables = backup_tables()
        self.job: BackupJob | None = None
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ files

    def list(self) -> BackupList:
        found = []
        if self.folder.is_dir():
            for path in self.folder.glob("*.zip"):
                try:
                    found.append(self.inspect(str(path)))
                except BadArchive as exc:
                    log.warning("%s", exc)
        found.sort(key=lambda b: b.created_at, reverse=True)
        return BackupList(folder=str(self.folder), backups=found)

    def _file(self, path: str) -> Path:
        """A backup file the user named: in the backups folder, or wherever the path policy
        lets the dashboard read."""
        given = Path(path)
        if given.parent == self.folder and given.suffix == ".zip" and given.is_file():
            return given
        return PathPolicy.from_env(self.config).check(path)

    def inspect(self, path: str) -> Backup:
        with Reader(self._file(path)) as backup:
            for project in backup.info.projects:
                project.exists = self.services.projects.exists(project.id)
            return backup.info

    def delete(self, name: str) -> None:
        path = self.folder / name
        if path.parent != self.folder or path.suffix != ".zip" or not path.is_file():
            raise NotFound(f"unknown backup {name}")
        if self.job and self.job.state == "running" and str(path) in (self.job.path, self._safety):
            raise BackupBusy("this backup is in use")
        path.unlink()

    @property
    def _safety(self) -> str | None:
        return self.job.safety_backup if self.job else None

    # ------------------------------------------------------------------ jobs

    def _start(self, job: BackupJob, work: Any) -> BackupJob:
        async def run() -> None:
            try:
                await work(job)
                job.state, job.step = "done", ""
            except asyncio.CancelledError:
                job.state, job.error = "failed", "the dashboard was stopped"
                raise
            except Exception as exc:
                log.exception("%s failed", job.action)
                job.state, job.error = "failed", str(exc) or type(exc).__name__

        self.job = job
        self._task = asyncio.get_running_loop().create_task(run())
        return job

    def _free(self) -> None:
        if self._task is not None and not self._task.done():
            raise BackupBusy("another backup or restore is still running")

    async def wait(self) -> None:
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await self.wait()

    def _progress(self, job: BackupJob) -> trees.Progress:
        def add(count: int) -> None:
            if job.state != "running":  # cancelled: the worker thread ends here
                raise RuntimeError("cancelled")
            job.bytes += count

        return add

    # ------------------------------------------------------------------ export

    def export(self, body: BackupExport) -> BackupJob:
        self._free()
        if not body.sections.names():
            raise GraphError("choose at least one thing to back up")
        if body.project is None:
            projects, label = self.services.projects.list(), "all-projects"
        else:
            projects = [self.services.projects.get(body.project)]
            label = re.sub(r"[^A-Za-z0-9_-]+", "-", projects[0].name).strip("-") or "project"
        if body.folder:
            folder = PathPolicy.from_env(self.config).check(body.folder)
            if not folder.is_dir():
                raise GraphError(f"{folder} is not a folder")
        else:
            folder = self.folder

        async def work(job: BackupJob) -> None:
            path = await asyncio.to_thread(
                self._write, job, folder, label, projects, body.sections, body.project is None
            )
            job.path = str(path)

        return self._start(BackupJob(id=new_id(), action="export", project=body.project), work)

    def _write(
        self,
        job: BackupJob,
        folder: Path,
        label: str,
        projects: list[Project],
        sections: BackupSections,
        general: bool,
        automatic: bool = False,
    ) -> Path:
        """Write one backup file (in a worker thread) and return its path."""
        if folder == self.folder:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        stem = f"agentDashboard_{label}_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
        path, count = folder / f"{stem}.zip", 1
        while path.exists():  # two in one second: never replace a backup
            count += 1
            path = folder / f"{stem}-{count}.zip"
        part = folder / f".{path.name}.part"
        # A connection of its own: one consistent state of the database, read while the
        # dashboard goes on writing.
        db = sqlite3.connect(f"file:{quote(self.config.db_path.as_posix())}?mode=ro", uri=True)
        fd = os.open(part, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        try:
            with closing(db), os.fdopen(fd, "w+b") as out:
                writer = Writer(out, self._progress(job))
                db.execute("BEGIN")
                with writer.zip:
                    entries = [
                        self._write_project(job, writer, db, project, sections)
                        for project in projects
                    ]
                    if general and sections.graph:
                        self._write_general(job, writer, db)
                    writer.finish(
                        {
                            "kind": "all" if general else "project",
                            "created_at": now_iso(),
                            "automatic": automatic,
                            "sections": sections.model_dump(),
                            "projects": [p.model_dump(exclude={"exists"}) for p in entries],
                        }
                    )
            if writer.unreadable:
                shown = ", ".join(writer.unreadable[:5])
                more = len(writer.unreadable) - 5
                job.warnings.append(
                    f"not readable, so not in the backup: {shown}"
                    + (f" and {more} more" if more > 0 else "")
                )
            part.rename(path)
        finally:
            part.unlink(missing_ok=True)
        return path

    def _write_project(
        self,
        job: BackupJob,
        writer: Writer,
        db: sqlite3.Connection,
        project: Project,
        sections: BackupSections,
    ) -> BackupProject:
        root, params = f"projects/{project.id}", {"project": project.id}
        state = self.config.state_dir
        job.step = f"{project.name}: records"
        nodes = [
            json.loads(row["data"])
            for row in read_rows(db, "nodes", self.tables.project["nodes"][1], params)
        ]
        agents = [AgentNode.model_validate(n) for n in nodes if n["kind"] == "agent"]
        for table, condition in self.tables.of(sections.names()).items():
            rows = read_rows(db, table, condition, params)
            writer.lines(
                f"{root}/tables/{table}.jsonl",
                map(_without_session, rows) if table == "nodes" else rows,
            )
        if sections.chats:
            writer.lines(
                f"{root}/sessions.jsonl",
                (
                    {"agent": a.id, "session_id": a.session_id, "session_cli": a.session_cli}
                    for a in agents
                    if a.session_id
                ),
            )
        if sections.messages:
            for row in read_rows(
                db, "message_files", self.tables.project["message_files"][1], params
            ):
                message = row["message"]
                writer.tree(f"{root}/attachments/{message}.tar", state / "attachments" / message)
        if sections.graph:
            # An empty library must also replace later presets on restore. Older backups
            # have no presets.tar and leave the current library untouched.
            presets = self.config.project_dir(project.id) / "presets"
            presets.mkdir(parents=True, exist_ok=True)
            writer.tree(f"{root}/presets.tar", presets)
            for row in read_rows(db, "shares", self.tables.project["shares"][1], params):
                writer.tree(f"{root}/shares/{row['id']}.tar", state / "shares" / row["id"])
            for row in read_rows(db, "embeds", self.tables.project["embeds"][1], params):
                stage = json.loads(row["data"]).get("_stage")
                if stage:
                    writer.tree(f"{root}/uploads/{stage}.tar", self.config.uploads_dir / stage)
        if sections.workspaces:
            for agent in agents:
                job.step = f"{project.name}: workspace of {agent.name}"
                workspace = self._workspace(agent)
                if workspace is not None:
                    writer.tree(f"{root}/workspaces/{agent.id}.tar", workspace)
            for mirror in sorted(self._repos(project.id).glob("*.git")):
                job.step = f"{project.name}: repository {mirror.name}"
                writer.tree(f"{root}/repos/{mirror.name}.tar", mirror)
        return BackupProject(id=project.id, name=project.name, agents=len(agents))

    def _write_general(self, job: BackupJob, writer: Writer, db: sqlite3.Connection) -> None:
        job.step = "dashboard settings, skills and presets"
        for table, condition in self.tables.general.items():
            writer.lines(f"general/tables/{table}.jsonl", read_rows(db, table, condition, {}))
        for row in read_rows(db, "shares", self.tables.general["shares"], {}):
            writer.tree(
                f"general/shares/{row['id']}.tar", self.config.state_dir / "shares" / row["id"]
            )
        writer.tree("general/files/skills.tar", self.config.skills_dir)
        writer.tree("general/files/presets.tar", self.config.presets_dir)
        writer.tree("general/files/bundles.tar", self.config.config_dir / "bundles")

    def _workspace(self, agent: AgentNode) -> Path | None:
        """The agent's workspace on this machine, or None while it has no container."""
        if not agent.runtime_ref:
            return None
        try:
            path = self.services.runtimes.get(agent.runtime).workspace_dir(agent)
        except Exception:  # noqa: BLE001 - the runtime is gone or does not know the agent
            return None
        return path if path.is_dir() else None

    def _repos(self, project_id: str) -> Path:
        return self.services.get("shared").for_project(project_id).root / "repos"

    # ------------------------------------------------------------------ restore

    def restore(self, body: BackupImport) -> BackupJob:
        self._free()
        info = self.inspect(body.path)
        sections = BackupSections(
            **{k: v and getattr(info.sections, k) for k, v in body.sections.model_dump().items()}
        )
        if not sections.names():
            raise GraphError("the backup holds nothing of what you chose")
        projects = info.projects
        if body.project is not None:
            projects = [p for p in projects if p.id == body.project]
            if not projects:
                raise GraphError("this backup does not hold the project")
        if not sections.graph:
            missing = [p.name for p in projects if not p.exists]
            if missing:
                raise GraphError(
                    f"{', '.join(missing)} does not exist here: restore its graph as well"
                )
        general = info.kind == "all" and body.project is None and sections.graph

        async def work(job: BackupJob) -> None:
            await self._restore(job, info, projects, sections, general)

        job = BackupJob(id=new_id(), action="import", project=body.project, path=info.path)
        return self._start(job, work)

    async def _restore(
        self,
        job: BackupJob,
        info: Backup,
        projects: list[BackupProject],
        sections: BackupSections,
        general: bool,
    ) -> None:
        services = self.services
        existing = [services.projects.get(p.id) for p in projects if p.exists]
        # Agents that go away take their history with them, so it is saved in any case.
        saved = sections.model_copy(update={"graph": True, "chats": True, "messages": True})
        for project in projects:
            services.sessions.held_projects[project.id] = HELD
        try:
            for project in existing:
                job.step = f"stopping the agents of {project.name}"
                for agent in services.projects.agents(project.id):
                    if agent.state in LIVE_STATES or services.sessions.is_running(agent.id):
                        await services.sessions.stop_agent(agent.id)
            if existing or general:
                path = await asyncio.to_thread(
                    self._write, job, self.folder, "before-restore", existing, saved, general, True
                )
                job.safety_backup = str(path)
                job.bytes = 0
            with await asyncio.to_thread(Reader, Path(info.path), self._progress(job)) as backup:
                for project in projects:
                    job.step = f"{project.name}: records"
                    await self._restore_project(job, backup, project, sections)
                if general:
                    job.step = "dashboard settings, skills and presets"
                    await self._restore_general(backup)
        finally:
            for project in projects:
                services.sessions.held_projects.pop(project.id, None)

    async def _restore_project(
        self, job: BackupJob, backup: Reader, entry: BackupProject, sections: BackupSections
    ) -> None:
        services, root = self.services, f"projects/{entry.id}"
        before = {a.id: a for a in services.projects.agents(entry.id)}
        nodes_before = {n.id for n in services.graph.load().view(entry.id).nodes.values()}
        created = not services.projects.exists(entry.id)
        sharing = services.get("sharing")
        if sections.graph:
            await asyncio.to_thread(sharing.remove_trees, entry.id)
        sessions = {row["agent"]: row for row in backup.lines(f"{root}/sessions.jsonl")}

        def rows(table: str) -> Iterable[dict[str, Any]]:
            for row in backup.lines(f"{root}/tables/{table}.jsonl"):
                if table == "projects":
                    row = self._project_row(row)
                elif table == "nodes":
                    row = _node_row(row, before)
                yield row

        def replace() -> None:
            with services.store.tx():
                tables = self.tables.of(sections.names())
                if tables:
                    replace_rows(services.store, tables, entry.id, rows)
                if sections.chats:
                    for agent in services.projects.agents(entry.id):
                        found = sessions.get(agent.id)
                        if found:
                            services.store.execute(
                                "UPDATE nodes SET data=json_set(data, '$.session_id', ?, "
                                "'$.session_cli', ?) WHERE id=?",
                                [found["session_id"], found["session_cli"], agent.id],
                            )

        await asyncio.to_thread(replace)
        await self._restore_files(job, backup, entry, sections)
        await self._announce(entry.id, created, nodes_before if sections.graph else set())

    def _project_row(self, row: dict[str, Any]) -> dict[str, Any]:
        """The project keeps its tab position and the runtime backend it has here."""
        project = Project.model_validate_json(row["data"])
        projects = self.services.projects.list()
        current = next((p for p in projects if p.id == project.id), None)
        if current is not None:
            project.order = current.order
            project.runtime_binding = current.runtime_binding
        else:
            project.order = max((p.order for p in projects), default=-1) + 1
        data = dumps(project.model_dump(mode="json"))
        return {"id": project.id, "ord": project.order, "data": data}

    async def _restore_files(
        self, job: BackupJob, backup: Reader, entry: BackupProject, sections: BackupSections
    ) -> None:
        root, state = f"projects/{entry.id}", self.config.state_dir
        places = []
        if sections.messages:
            places.append(("attachments", state / "attachments"))
        if sections.graph:
            if f"{root}/presets.tar" in backup.names:
                await asyncio.to_thread(
                    backup.unpack,
                    f"{root}/presets.tar",
                    self.config.project_dir(entry.id) / "presets",
                )
                self.services.bus.publish("preset.restored", {"project": entry.id})
            places += [("shares", state / "shares"), ("uploads", self.config.uploads_dir)]
        for kind, target in places:
            await asyncio.to_thread(_unpack_all, backup, f"{root}/{kind}", target)

        runtimes = self.services.runtimes
        agents = {a.id: a for a in self.services.projects.agents(entry.id)}
        for agent in agents.values():
            if agent.runtime_ref and await self._container_gone(runtimes, agent):
                # Its next start creates a new one and places shared and embedded files again.
                self.services.graph.update_agent(agent.id, runtime_ref=None)
                with self.services.store.tx() as store:
                    store.execute("DELETE FROM embed_placements WHERE agent=?", [agent.id])
                    store.execute("DELETE FROM share_mounts WHERE agent=?", [agent.id])
        if sections.workspaces:
            for name, agent_id in backup.trees(f"{root}/workspaces"):
                agent = agents.get(agent_id)
                if agent is None:
                    continue
                job.step = f"{entry.name}: workspace of {agent.name}"
                agent = self.services.graph.get_agent(agent_id)
                workspace = self._workspace(agent)
                if workspace is not None:
                    await asyncio.to_thread(backup.unpack, name, workspace, PRIVATE)
                else:
                    await asyncio.to_thread(self._keep_for_start, backup, name, agent_id)
            for name, repo in backup.trees(f"{root}/repos"):
                if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.git", repo):
                    job.step = f"{entry.name}: repository {repo}"
                    await asyncio.to_thread(backup.unpack, name, self._repos(entry.id) / repo)

    @staticmethod
    async def _container_gone(runtimes: Any, agent: AgentNode) -> bool:
        try:
            return (await runtimes.get(agent.runtime).status(agent)).state == "missing"
        except Exception:  # noqa: BLE001 - unknown is not gone
            log.warning("no state of %s after the restore", agent.id, exc_info=True)
            return False

    def _keep_for_start(self, backup: Reader, name: str, agent_id: str) -> None:
        self.pending.mkdir(mode=0o700, parents=True, exist_ok=True)
        part = self.pending / f"{agent_id}.part"
        with backup.zip.open(name) as source, gzip.open(part, "wb", compresslevel=1) as out:
            while chunk := source.read(trees.CHUNK):
                out.write(chunk)
                backup.progress(len(chunk))
        part.rename(self.pending / f"{agent_id}.tar.gz")

    async def fill_workspace(self, agent: AgentNode) -> None:
        """Before an agent's session opens: the files a restore kept for it."""
        path = self.pending / f"{agent.id}.tar.gz"
        if not ID.match(agent.id) or not path.is_file():
            return
        workspace = self.services.runtimes.get(agent.runtime).workspace_dir(agent)

        def fill() -> None:
            with gzip.open(path) as source:
                trees.unpack(source, workspace.parent, workspace.name, lambda _n: None, PRIVATE)
            path.unlink()

        await asyncio.to_thread(fill)

    async def _announce(self, project_id: str, created: bool, nodes_before: set[str]) -> None:
        """Let the other packages catch up with the changed rows."""
        services = self.services
        bus, projects = services.bus, services.projects
        services.get("presets").settle(project_id)  # agents of an older backup
        inherit.settle(services)  # agents stored before model inheritance
        # Channels from other projects to agents that are gone now.
        services.graph.mutate(lambda state: state.cleanup())
        part = services.graph.load().view(project_id)
        for node_id in nodes_before - set(part.nodes):
            services.sessions.purge_records(node_id)
            bus.publish("node.deleted", {"id": node_id})
        event = "project.created" if created else "project.updated"
        bus.publish(event, projects.view(projects.get(project_id)))
        for node in part.nodes.values():
            bus.publish("node.updated", node)
        services.get("repos").restored(project_id)
        sharing = services.get("sharing")
        for share in sharing.list():
            # Mounts follow at the agent's start, repo shares with their repository.
            if (
                share.project == project_id
                and share.source_kind != "repo"
                and share.mode != "mount"
            ):
                try:
                    await sharing.realise(share.id)
                except Exception:  # noqa: BLE001 - its source may be gone
                    log.warning(
                        "share %s was not placed after the restore", share.id, exc_info=True
                    )
        sharing.publish_agent_files()
        services.get("skills").publish()
        services.get("skills").schedule_sync()

    async def _restore_general(self, backup: Reader) -> None:
        services = self.services

        def rows(table: str) -> Iterable[dict[str, Any]]:
            return backup.lines(f"general/tables/{table}.jsonl")

        def replace() -> None:
            # Skills, presets and bundles of the backup are added or updated; others stay.
            temp = self.config.state_dir / f".restore-{new_id()}"
            try:
                _unpack_all(backup, "general/files", temp)
                store = services.get("skills").store
                for folder in _folders(temp / "skills"):
                    if NAME_RE.match(folder.name) and (folder / "SKILL.md").is_file():
                        store.put(folder.name, read_tree(folder), "user", "restored from a backup")
                for kind in ("presets", "bundles"):
                    for item in sorted((temp / kind).glob("*")) if (temp / kind).is_dir() else []:
                        target = self.config.config_dir / kind
                        target.mkdir(parents=True, exist_ok=True)
                        with safefs.dir_fd(target) as fd:
                            safefs.remove_at(fd, item.name)
                            safefs.copy_tree_into(item, fd, item.name)
            finally:
                shutil.rmtree(temp, ignore_errors=True)
            _unpack_all(backup, "general/shares", self.config.state_dir / "shares")
            with services.store.tx():
                replace_rows(services.store, self.tables.general, "", rows)

        await asyncio.to_thread(replace)
        services.settings.save(services.settings.general())
        services.get("skills").publish()
        services.get("skills").schedule_sync()
        await services.get("sharing").refresh_all()


def _folders(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []


def _unpack_all(backup: Reader, folder: str, target: Path) -> None:
    for entry, name in backup.trees(folder):
        if ID.match(name):
            backup.unpack(entry, target / name)


def _without_session(row: dict[str, Any]) -> dict[str, Any]:
    data = json.loads(row["data"])
    if data["kind"] == "agent":
        data["session_id"] = data["session_cli"] = None
    return {**row, "data": dumps(data)}


def _node_row(row: dict[str, Any], before: dict[str, AgentNode]) -> dict[str, Any]:
    """An agent that is still here keeps its container and, unless the backup's sessions are
    restored as well, its current session."""
    data = json.loads(row["data"])
    if data["kind"] == "agent":
        current = before.get(data["id"])
        if current is not None:
            data["session_id"], data["session_cli"] = current.session_id, current.session_cli
            data["runtime_ref"] = current.runtime_ref or data.get("runtime_ref")
        if data.get("state") in LIVE_STATES:
            data["state"] = "stopped"
    return {**row, "data": dumps(data)}
