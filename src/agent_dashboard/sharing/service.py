"""Host paths shared by level (PLAN.md 11.7): ``services.get("sharing")``.

A share makes one host path visible, read-only, to every agent at its level: ``shared`` (every
project), ``project``, ``group`` (members at any depth) or ``task`` (one agent). Agents find it
in their shared folder at ``links/<level>/<name>`` (shared, project) or
``links/<level>/<target id>/<name>`` (group, task), i.e. ``/agentdash/links/...`` in a terok
task. How it gets there is the share's mode:

* ``mirror`` (default): a hard-linked mirror built by ``sharing.mirror``, refreshed when the
  source changes (a polling watcher) and on demand. Shared-level shares are mirrored into every
  project's folder.
* ``copy``: the same builder, without hard links to the source, once (a frozen snapshot).
  Uploads (desktop drops) are always copies, made from their staged upload.
* ``mount``: the runtime's link embed for each affected agent (terok: a read-only mount added to
  the project's config, present in containers created afterwards; fake: a symlink). Placed at
  each agent's start until it worked.

The shared folder is reached only through ``SharedFolders`` (the ``shared`` service).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from agent_dashboard import safefs
from agent_dashboard.domain.graph import AgentNode, GroupNode
from agent_dashboard.events import now_iso
from agent_dashboard.files.policy import LimitExceeded, PathPolicy, PathRefused
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.sharing import mirror
from agent_dashboard.sharing.bundles import BundleStore
from agent_dashboard.sharing.models import (
    Bundle,
    BundleApplyResult,
    BundleEntry,
    Consequence,
    EffectiveShare,
    Level,
    Share,
    ShareCreate,
    ShareEstimate,
    ShareMode,
    SharePreview,
)
from agent_dashboard.store import dumps, new_id

log = logging.getLogger(__name__)

LINKS = "links"
POLL_INTERVAL_S = 2.0
TEROK_MOUNT = "terok-project-mount:"
TEROK_FOREIGN = "terok-foreign-project:"
_NAME_BAD = re.compile(r"[^A-Za-z0-9._ +-]+")
LEVEL_TEXT = {
    "shared": "every agent in every project",
    "project": "every agent of the project",
    "group": "every agent in the group, also in its subgroups and agents that join later",
    "task": "this agent only",
}


def share_name(raw: str) -> str:
    name = _NAME_BAD.sub("-", raw).strip(" -.")[:120]
    if not name:
        raise GraphError("the share needs a name of letters, digits, '.', '_', '-' or spaces")
    return name


class ShareService:
    def __init__(self, services: Any) -> None:
        self.services = services
        self._locks: dict[str, asyncio.Lock] = {}
        self._signatures: dict[str, tuple[int, int]] = {}
        self._next_check: dict[str, float] = {}
        self._indexed: dict[str, str] = {}

    # ------------------------------------------------------------------ helpers

    @property
    def policy(self) -> PathPolicy:
        return PathPolicy.from_env(self.services.config)

    @property
    def folders(self) -> Any:
        return self.services.get("shared")

    def _upload_dir(self, upload_id: str) -> Path:
        return self.services.config.uploads_dir / upload_id

    def _stage_dir(self, share_id: str) -> Path:
        """Host-owned copy of an uploaded or snapshotted source (never handed out writable)."""
        return self.services.config.state_dir / "shares" / share_id

    def _lock(self, share_id: str) -> asyncio.Lock:
        return self._locks.setdefault(share_id, asyncio.Lock())

    # ------------------------------------------------------------------ records

    def list(self, project: str | None = None) -> list[Share]:
        rows = self.services.store.query("SELECT data FROM shares ORDER BY created_at")
        shares = [Share.model_validate_json(r["data"]) for r in rows]
        if project is not None:
            shares = [s for s in shares if s.level == "shared" or s.project == project]
        return [self._named(s) for s in shares]

    def get(self, share_id: str) -> Share:
        row = self.services.store.query_one("SELECT data FROM shares WHERE id=?", [share_id])
        if row is None:
            raise NotFound(f"share {share_id} not found")
        return self._named(Share.model_validate_json(row["data"]))

    def _raw(self, share_id: str) -> dict[str, Any]:
        row = self.services.store.query_one("SELECT data FROM shares WHERE id=?", [share_id])
        return json.loads(row["data"]) if row else {}

    def _save(self, share: Share, **private: Any) -> None:
        data = {**{k: v for k, v in self._raw(share.id).items() if k.startswith("_")}}
        data.update({f"_{k}": v for k, v in private.items()})
        data.update(share.model_dump(mode="json"))
        self.services.store.execute(
            "INSERT OR REPLACE INTO shares (id, level, target, project, created_at, data) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [share.id, share.level, share.target, share.project, share.created_at, dumps(data)],
        )

    def _publish(self, share: Share | None, deleted: str | None = None) -> None:
        if deleted:
            self.services.bus.publish("share.deleted", {"id": deleted})
        elif share is not None:
            self.services.bus.publish("share.updated", self._named(share))
        self.publish_agent_files()

    def _named(self, share: Share) -> Share:
        share.target_name = self._target_name(share.level, share.target)
        return share

    def _target_name(self, level: str, target: str) -> str:
        if level == "shared":
            return "every project"
        try:
            if level == "project":
                return self.services.projects.get(target).name
            return self.services.graph.get_node(target).name
        except (NotFound, GraphError):
            return target

    # ------------------------------------------------------------------ levels

    def resolve_target(self, level: Level, target: str) -> tuple[str, str]:
        """Check the target of a level; returns (target, project)."""
        if level == "shared":
            return "", ""
        if level == "project":
            self.services.projects.get(target)
            return target, target
        node = self.services.graph.get_node(target)
        if level == "group" and not isinstance(node, GroupNode):
            raise GraphError(f"{node.name} is not a group")
        if level == "task" and not isinstance(node, AgentNode):
            raise GraphError(f"{node.name} is not an agent")
        return node.id, node.project

    def agents_of(self, level: str, target: str) -> list[AgentNode]:
        state = self.services.graph.load()
        agents = [n for n in state.nodes.values() if isinstance(n, AgentNode)]
        if level == "shared":
            return agents
        if level == "project":
            return [a for a in agents if a.project == target]
        if level == "task":
            return [a for a in agents if a.id == target]
        inside = set(state.descendants(target)) if target in state.nodes else set()
        return [a for a in agents if a.id in inside]

    def _rel_dir(self, level: str, target: str) -> list[str]:
        return [LINKS, level] if level in ("shared", "project") else [LINKS, level, target]

    def _folders_of(self, share: Share) -> list[Any]:
        if share.level == "shared":
            return [self.folders.for_project(p.id) for p in self.services.projects.list()]
        return [self.folders.for_project(share.project)]

    def applies_to(self, share: Share, agent: AgentNode, ancestors: Iterable[str]) -> bool:
        if share.level == "shared":
            return True
        if share.level == "project":
            return share.target == agent.project
        if share.level == "task":
            return share.target == agent.id
        return share.target in set(ancestors)

    # ------------------------------------------------------------------ sources

    def _check_source(self, body: ShareCreate) -> tuple[Path, str, bool]:
        """(path to read from, default name, is upload) after the path policy."""
        if body.source_kind == "repo":
            raise GraphError("repos are shared through the repos feature (/api/repos/{id}/shares)")
        if body.source_kind == "upload":
            if body.mode != "copy":
                raise GraphError("dropped files are uploaded, so they can only be copied")
            info = self.services.get("embeds").upload(body.source)
            return self._upload_dir(info.id) / "payload" / info.name, info.name, True
        path = self.policy.check(body.source)
        return path, path.name, False

    def estimate(self, source: Path, folder_root: Path) -> ShareEstimate:
        """Walk the source (no symlinks followed) and count what a mirror would copy."""
        try:
            dst_dev = os.stat(folder_root).st_dev
        except OSError:
            dst_dev = -1
        uid = os.geteuid()
        files = size = copy_files = copy_bytes = count = 0
        reasons: list[str] = []
        truncated = False
        stack = [source]
        first = True
        while stack:
            path = stack.pop()
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if not first:
                count += 1
            first = False
            if count > mirror.MAX_ENTRIES:
                truncated = True
                break
            if stat.S_ISDIR(info.st_mode):
                try:
                    stack.extend(Path(e.path) for e in os.scandir(path))
                except OSError:
                    pass
            elif stat.S_ISREG(info.st_mode):
                files += 1
                size += info.st_size
                why = (
                    "another filesystem"
                    if info.st_dev != dst_dev
                    else "files you do not own"
                    if info.st_uid != uid
                    else None
                )
                if why:
                    copy_files += 1
                    copy_bytes += info.st_size
                    if why not in reasons:
                        reasons.append(why)
        return ShareEstimate(
            files=files,
            bytes=size,
            copy_files=copy_files,
            copy_bytes=copy_bytes,
            copy_reasons=reasons,
            truncated=truncated,
        )

    # ------------------------------------------------------------------ preview / create

    async def preview(self, body: ShareCreate) -> SharePreview:
        target, project = self.resolve_target(body.level, body.target)
        source, default, upload = self._check_source(body)
        name = share_name(body.name or default)
        agents = self.agents_of(body.level, target)
        folder = self.folders.for_project(project or self.services.projects.default_id())
        rel = "/".join([*self._rel_dir(body.level, target), name])
        estimate = None
        if body.mode != "mount":
            estimate = await asyncio.to_thread(self.estimate, source, folder.root)
        consequences = await self._consequences(agents, body.mode, source)
        summary = self._summary(body.level, body.mode, estimate, upload)
        return SharePreview(
            level=body.level,
            target=target,
            target_name=self._target_name(body.level, target),
            name=name,
            source=str(source) if not upload else default,
            is_dir=source.is_dir(),
            agents=[a.id for a in agents],
            agent_path=f"/agentdash/{rel}" if body.mode != "mount" else "/agentdash/links/…",
            estimate=estimate,
            consequences=consequences,
            summary=summary,
        )

    def _summary(self, level: str, mode: str, estimate: ShareEstimate | None, upload: bool) -> str:
        who = LEVEL_TEXT[level]
        if mode == "copy":
            what = (
                "A copy of the dropped files"
                if upload
                else "A snapshot copy, taken now and never refreshed,"
            )
            return f"{what} is visible read-only to {who}."
        if mode == "mount":
            return (
                f"A read-only mount of the path itself, for {who}. It is fully live but only "
                "present in containers created after it was added."
            )
        text = (
            f"A read-only mirror for {who}. Files are hard links to your originals (no extra "
            "disk, edits show at once); new, renamed and deleted files show within seconds. "
            "Your originals are never changed: the agent cannot write to the mirror."
        )
        if estimate and estimate.copy_files:
            text += (
                f" {estimate.copy_files} file(s), {estimate.copy_bytes} bytes, cannot be "
                f"hard-linked ({', '.join(estimate.copy_reasons)}) and are copied instead."
            )
        return text

    async def _consequences(
        self, agents: list[AgentNode], mode: str, source: Path
    ) -> list[Consequence]:
        if mode != "mount":
            return []
        try:
            embeds = self.services.get("embeds")
        except LookupError:
            return []
        found = await embeds.consequences([a.id for a in agents], "link", source)
        return [Consequence(id=c.id, text=c.text, confirm=c.confirm) for c in found]

    async def create(
        self, body: ShareCreate, bundle: str | None = None, check_confirm: bool = True
    ) -> Share:
        target, project = self.resolve_target(body.level, body.target)
        source, default, upload = self._check_source(body)
        name = share_name(body.name or default)
        for other in self.list():
            if (other.level, other.target, other.name) == (body.level, target, name):
                raise GraphError(f"'{name}' is already shared at this level; pick another name")
        agents = self.agents_of(body.level, target)
        if check_confirm:
            needed = [c for c in await self._consequences(agents, body.mode, source) if c.confirm]
            missing = [c for c in needed if c.id not in body.confirm]
            if missing:
                raise ConfirmationNeeded(missing)
        share = Share(
            id=new_id(),
            level=body.level,
            target=target,
            project=project,
            name=name,
            source_kind=body.source_kind,
            source=str(source) if not upload else default,
            mode=body.mode,
            bundle=bundle,
            created_at=now_iso(),
            is_dir=source.is_dir(),
            path="/".join([*self._rel_dir(body.level, target), name]),
        )
        staged = False
        if upload:
            # The upload becomes the share's own stage (no longer swept as an unused upload).
            stage = self._stage_dir(share.id)
            stage.parent.mkdir(parents=True, exist_ok=True)
            os.rename(self._upload_dir(body.source), stage)
            self.services.store.execute("DELETE FROM uploads WHERE id=?", [body.source])
            staged = True
        elif body.mode == "copy":
            # A frozen snapshot: copied once (never hard-linked) into the share's stage; every
            # folder gets it from there, also projects created later.
            try:
                await asyncio.to_thread(self._snapshot, source, share)
            except BaseException:
                shutil.rmtree(self._stage_dir(share.id), ignore_errors=True)
                raise
            staged = True
        self._save(share, staged=staged, confirm=list(body.confirm))
        return await self.realise(share.id)

    async def create_internal(
        self,
        level: Level,
        target: str,
        name: str,
        source: Path,
        label: str,
        share_id: str | None = None,
    ) -> Share:
        """A share of a source the host itself writes (``source_kind`` repo, PLAN.md 11.10):
        mirrored (hard links) like a path, with no path policy (the host owns ``source``) and
        no watcher; the owner calls ``realise`` after it changed the source."""
        target, project = self.resolve_target(level, target)
        name = share_name(name)
        for other in self.list():
            if (other.level, other.target, other.name) == (level, target, name):
                raise GraphError(f"'{name}' is already shared at this level; pick another name")
        share = Share(
            id=share_id or new_id(),
            level=level,
            target=target,
            project=project,
            name=name,
            source_kind="repo",
            source=label,
            mode="mirror",
            created_at=now_iso(),
            is_dir=True,
            path="/".join([*self._rel_dir(level, target), name]),
        )
        self._save(share, internal_source=str(source))
        return share

    def _snapshot(self, source: Path, share: Share) -> None:
        with mirror.open_source(source) as fd:
            self.policy.check_resolved(mirror.fd_path(fd))
            with safefs.dir_fd(self._stage_dir(share.id), ["payload"], create=True) as parent:
                mirror.build(fd, parent, share.name, allow_link=False)

    # ------------------------------------------------------------------ realising

    async def realise(self, share_id: str) -> Share:
        async with self._lock(share_id):
            share = self.get(share_id)
            if share.mode == "mount":
                share = await self._realise_mounts(share)
            else:
                share = await asyncio.to_thread(self._realise_tree, share)
            self._save(share)
        self._publish(share)
        return share

    def _source_path(self, share: Share) -> tuple[Path, bool]:
        internal = self._raw(share.id).get("_internal_source")
        if share.source_kind == "repo":
            # Written by the host (repos feature): a checkout or the bare mirror.
            if not internal or not Path(internal).exists():
                raise RuntimeFailure("the repo's files are not there (yet)")
            return Path(internal), True
        if self._raw(share.id).get("_staged"):
            payload = self._stage_dir(share.id) / "payload"
            entries = sorted(payload.iterdir()) if payload.is_dir() else []
            if len(entries) != 1:
                raise RuntimeFailure("the copied files of this share are gone")
            return entries[0], True
        return self.policy.check(share.source), False

    def _realise_tree(self, share: Share) -> Share:
        """Build (or rebuild) the mirror or copy in every folder of the share."""
        try:
            source, internal = self._source_path(share)
        except (PathRefused, RuntimeFailure) as exc:
            self._signatures[share.id] = (0, -2)  # looked at again when the path is back
            self._remove_tree(share)
            share.status, share.detail, share.method = "failed", str(exc), ""
            return share
        # A copy is staged once; its folders hard-link the stage (the host's own files).
        allow_link = share.mode == "mirror" or internal
        if not internal:
            # Taken before building: a change during the build triggers another refresh.
            self._signatures[share.id] = mirror.signature(source)
        report: mirror.MirrorReport | None = None
        try:
            with mirror.open_source(source) as fd:
                if not internal:
                    # The fd is exactly what will be read: check the path the kernel has for it.
                    self.policy.check_resolved(mirror.fd_path(fd))
                for folder in self._folders_of(share):
                    folder.ensure()
                    parts = self._rel_dir(share.level, share.target)
                    with safefs.dir_fd(folder.root, parts, create=True) as parent:
                        report = mirror.replace(fd, parent, share.name, allow_link=allow_link)
        except (mirror.MirrorError, PathRefused, LimitExceeded, OSError) as exc:
            log.warning("share %s (%s) failed: %s", share.id, share.source, exc)
            share.status, share.detail = "failed", str(exc) or type(exc).__name__
            return share
        if report is None:
            share.status, share.detail = "pending", "no project folder yet"
            return share
        share.status = "ready"
        share.method = report.method if share.mode == "mirror" else "copy"
        share.files, share.bytes = report.files, report.bytes
        share.linked, share.copied, share.copied_bytes = (
            report.linked,
            report.copied,
            report.copied_bytes,
        )
        share.copy_reasons = report.copy_reasons
        share.skipped = report.skipped
        share.is_dir = report.is_dir
        share.refreshed_at = now_iso()
        share.detail = self._detail(share)
        return share

    @staticmethod
    def _detail(share: Share) -> str:
        if share.mode == "copy":
            return f"a snapshot copied once: {share.files} file(s), {share.bytes} bytes"
        if share.copied:
            return (
                f"{share.linked} file(s) hard-linked, {share.copied} copied "
                f"({share.copied_bytes} bytes; {', '.join(share.copy_reasons)})"
            )
        return f"{share.linked} file(s) hard-linked, no extra disk"

    def _remove_tree(self, share: Share) -> None:
        for folder in self._all_folders(share):
            try:
                with safefs.dir_fd(folder.root, self._rel_dir(share.level, share.target)) as fd:
                    mirror.remove_entry(fd, share.name)
            except (FileNotFoundError, safefs.UnsafePath):
                continue

    def _all_folders(self, share: Share) -> list[Any]:
        if share.level == "shared":
            return list(self.folders.all())
        return [self.folders.for_project(share.project)]

    # ------------------------------------------------------------------ mounts

    def _mounts(self, share_id: str) -> dict[str, dict[str, Any]]:
        rows = self.services.store.query(
            "SELECT agent, data FROM share_mounts WHERE share=?", [share_id]
        )
        return {r["agent"]: json.loads(r["data"]) for r in rows}

    def _save_mount(self, share_id: str, agent_id: str, data: dict[str, Any]) -> None:
        self.services.store.execute(
            "INSERT OR REPLACE INTO share_mounts (share, agent, data) VALUES (?, ?, ?)",
            [share_id, agent_id, dumps(data)],
        )

    async def _realise_mounts(self, share: Share) -> Share:
        try:
            source, _ = self._source_path(share)
        except (PathRefused, RuntimeFailure) as exc:
            share.status, share.detail = "failed", str(exc)
            return share
        self._remove_tree(share)  # a former mirror of this share
        wanted = {a.id: a for a in self.agents_of(share.level, share.target)}
        placed = self._mounts(share.id)
        for agent_id, data in placed.items():
            if agent_id not in wanted:
                await self._unmount(share.id, agent_id, data)
        errors: list[str] = []
        pending = 0
        for agent in wanted.values():
            data = placed.get(agent.id) or {}
            if data.get("status") == "placed":
                continue
            data = await self._mount_one(share, agent, source)
            self._save_mount(share.id, agent.id, data)
            if data["status"] == "failed":
                errors.append(f"{agent.name}: {data['detail']}")
            elif data["status"] == "pending":
                pending += 1
        share.method = "mount"
        share.is_dir = source.is_dir()
        share.refreshed_at = now_iso()
        if errors:
            share.status, share.detail = "failed", "; ".join(errors)[:500]
        elif pending:
            share.status = "pending"
            share.detail = f"mounted when {pending} agent(s) first start"
        else:
            share.status = "ready"
            share.detail = (
                "read-only mount; present in containers created after it was added"
                if wanted
                else "no agents at this level yet"
            )
        return share

    async def _mount_one(self, share: Share, agent: AgentNode, source: Path) -> dict[str, Any]:
        if agent.runtime_ref is None:
            return {"status": "pending", "detail": "placed when the agent first starts"}
        try:
            runtime = self.services.runtimes.get(agent.runtime)
            kwargs: dict[str, Any] = {}
            if "confirm_project" in inspect.signature(runtime.embed).parameters:
                confirmed = self._raw(share.id).get("_confirm") or []
                project = None
                try:
                    project = runtime.link_preview(agent, source).get("project")
                except Exception:  # noqa: BLE001 - no preview without task state
                    pass
                if project and f"{TEROK_FOREIGN}{project}" in confirmed:
                    kwargs["confirm_project"] = project
            result = await runtime.embed(agent, source, "link", **kwargs)
        except (RuntimeFailure, OSError, KeyError, NotImplementedError) as exc:
            return {"status": "failed", "detail": str(exc) or type(exc).__name__}
        return {"status": "placed", "target_path": result.target_path, "detail": result.detail}

    async def _unmount(self, share_id: str, agent_id: str, data: dict[str, Any]) -> None:
        if data.get("status") == "placed" and data.get("target_path"):
            try:
                agent = self.services.graph.get_agent(agent_id)
                runtime = self.services.runtimes.get(agent.runtime)
                await runtime.remove_embed(agent, data["target_path"])
            except (NotFound, GraphError):
                pass
            except (RuntimeFailure, OSError, KeyError) as exc:
                log.warning("removing mount of share %s from %s: %s", share_id, agent_id, exc)
        self.services.store.execute(
            "DELETE FROM share_mounts WHERE share=? AND agent=?", [share_id, agent_id]
        )

    async def reconcile_agent(self, agent_id: str) -> None:
        """At an agent's start: place the mounts that apply to it."""
        for share in self.list():
            if share.mode != "mount":
                continue
            mounted = self._mounts(share.id).get(agent_id, {})
            applies = any(a.id == agent_id for a in self.agents_of(share.level, share.target))
            if applies != (mounted.get("status") == "placed") or (
                applies and mounted.get("status") != "placed"
            ):
                await self.realise(share.id)

    # ------------------------------------------------------------------ changes

    async def set_mode(self, share_id: str, mode: ShareMode, confirm: list[str]) -> Share:
        share = self.get(share_id)
        if share.mode == mode:
            return share
        if share.source_kind == "repo":
            raise GraphError("a repo share is always a mirror; unshare and share it again")
        if "copy" in (mode, share.mode):
            raise GraphError("a copy cannot become a link or the other way; share it again")
        if mode == "mount":
            source, _ = self._source_path(share)
            agents = self.agents_of(share.level, share.target)
            needed = [c for c in await self._consequences(agents, "mount", source) if c.confirm]
            missing = [c for c in needed if c.id not in confirm]
            if missing:
                raise ConfirmationNeeded(missing)
        else:
            for agent_id, data in self._mounts(share.id).items():
                await self._unmount(share.id, agent_id, data)
        share.mode = mode
        share.status, share.detail, share.method = "pending", "", ""
        self._save(share, confirm=confirm)
        self._signatures.pop(share.id, None)
        return await self.realise(share.id)

    async def remove(self, share_id: str) -> None:
        share = self.get(share_id)
        async with self._lock(share_id):
            for agent_id, data in self._mounts(share.id).items():
                await self._unmount(share.id, agent_id, data)
            await asyncio.to_thread(self._remove_tree, share)
            self._delete_record(share)
        self._publish(None, deleted=share_id)

    def _delete_record(self, share: Share) -> None:
        staged = self._raw(share.id).get("_staged")
        with self.services.store.tx():
            self.services.store.execute("DELETE FROM share_mounts WHERE share=?", [share.id])
            self.services.store.execute("DELETE FROM shares WHERE id=?", [share.id])
        if staged and re.fullmatch(r"[A-Za-z0-9_-]+", share.id):
            shutil.rmtree(self._stage_dir(share.id), ignore_errors=True)
        self._signatures.pop(share.id, None)
        self._locks.pop(share.id, None)

    def on_node_deleted(self, node_id: str) -> None:
        """Shares of a deleted agent or group go with it (their mirrors are unlinked)."""
        for share in self.list():
            if share.level in ("group", "task") and share.target == node_id:
                self._remove_tree(share)
                self._delete_record(share)
                self.services.bus.publish("share.deleted", {"id": share.id})
        self.services.store.execute("DELETE FROM share_mounts WHERE agent=?", [node_id])
        for folder in self.folders.all():
            for level in ("group", "task"):
                try:
                    with safefs.dir_fd(folder.root, [LINKS, level]) as fd:
                        mirror.remove_entry(fd, node_id)
                except (FileNotFoundError, safefs.UnsafePath, OSError):
                    continue
        self.publish_agent_files()

    def remove_trees(self, project_id: str) -> None:
        """Unlink the project's mirrors but keep the records (a restore replaces those)."""
        for share in self.list():
            if share.level != "shared" and share.project == project_id:
                self._remove_tree(share)

    def relink(self, share_id: str, source: Path) -> None:
        """Point a share of ``create_internal`` at the place of its source on this machine."""
        self._save(self.get(share_id), internal_source=str(source))

    def on_project_deleted(self, project_id: str) -> None:
        for share in self.list():
            if share.level != "shared" and share.project == project_id:
                self._delete_record(share)
                self.services.bus.publish("share.deleted", {"id": share.id})

    async def on_project_created(self, project_id: str) -> None:
        """A new project's folder gets every shared-level share."""
        for share in self.list():
            if share.level == "shared" and share.mode != "mount":
                await self.realise(share.id)

    # ------------------------------------------------------------------ watching

    def sweep(self) -> list[str]:
        """Remove what a crash left half-built or half-removed (startup)."""
        removed: list[str] = []
        for folder in self.folders.all():
            removed += mirror.sweep_temp(folder.root / LINKS)
        return removed

    def changed_sources(self, now: float | None = None) -> list[str]:
        """Ids of mirror shares whose source changed since the last look (runs in a thread)."""
        now = time.monotonic() if now is None else now
        changed = []
        for share in self.list():
            if share.mode != "mirror" or share.source_kind != "path":
                continue
            if self._next_check.get(share.id, 0) > now:
                continue
            started = time.monotonic()
            try:
                sig = mirror.signature(self.policy.check(share.source))
            except PathRefused:
                sig = (0, -2)
            spent = time.monotonic() - started
            # Large trees are looked at less often (at most ~5 % of the time spent walking).
            self._next_check[share.id] = now + max(POLL_INTERVAL_S, spent * 20)
            if self._signatures.get(share.id) != sig:
                changed.append(share.id)
        return changed

    async def poll_once(self) -> list[str]:
        changed = await asyncio.to_thread(self.changed_sources)
        for share_id in changed:
            try:
                await self.realise(share_id)
            except NotFound:
                continue
        return changed

    async def refresh_all(self) -> None:
        for share in self.list():
            if share.mode == "mirror" or share.status != "ready":
                try:
                    await self.realise(share.id)
                except Exception:  # noqa: BLE001 - one share must not stop the others
                    log.exception("refreshing share %s failed", share.id)

    # ------------------------------------------------------------------ per agent

    def effective(self, node_id: str) -> list[EffectiveShare]:
        state = self.services.graph.load()
        node = state.node(node_id)
        ancestors = list(state.ancestors(node_id))
        result: list[EffectiveShare] = []
        for share in self.list():
            if isinstance(node, GroupNode):
                applies = (
                    share.level == "shared"
                    or (share.level == "project" and share.target == node.project)
                    or (share.level == "group" and share.target in {node.id, *ancestors})
                )
                agent = None
            else:
                applies = self.applies_to(share, node, ancestors)
                agent = node
            if not applies:
                continue
            result.append(
                EffectiveShare(**share.model_dump(), agent_path=self._agent_path(share, agent))
            )
        order = {"task": 0, "group": 1, "project": 2, "shared": 3}
        result.sort(key=lambda s: (order[s.level], s.name))
        return result

    def _agent_path(self, share: Share, agent: AgentNode | None) -> str:
        if share.mode == "mount":
            if agent is None:
                return ""
            return self._mounts(share.id).get(agent.id, {}).get("target_path", "")
        root = "/agentdash"
        if agent is not None:
            try:
                root = self.services.runtimes.get(agent.runtime).agent_paths(agent).shared
            except Exception:  # noqa: BLE001 - no runtime object yet
                pass
        return f"{root.rstrip('/')}/{share.path}"

    def publish_agent_files(self) -> None:
        """Write ``agents/<id>/files.json`` (read by ``anet files``) for every agent."""
        try:
            state = self.services.graph.load()
            folders = self.folders
        except LookupError:
            return
        for node in state.nodes.values():
            if not isinstance(node, AgentNode) or not re.fullmatch(r"[A-Za-z0-9_-]+", node.id):
                continue
            items = [
                {
                    "name": s.name,
                    "level": s.level,
                    "from": s.target_name,
                    "mode": s.mode,
                    "status": s.status,
                    "path": s.agent_path,
                    "source": s.source,
                    "is_dir": s.is_dir,
                    "detail": s.detail,
                }
                for s in self.effective(node.id)
            ]
            data = json.dumps({"agent": node.id, "files": items}, indent=1).encode()
            folder = folders.for_agent(node)
            try:
                folder.ensure()
                safefs.write_file(folder.root, ["agents", node.id, "files.json"], data)
            except OSError as exc:
                log.warning("files.json of %s: %s", node.id, exc)

    # ------------------------------------------------------------------ instructions

    def index_text(self, agent: AgentNode) -> str:
        items = self.effective(agent.id)
        if not items:
            return ""
        lines = [
            "## Shared files",
            "",
            "Host files shared with you, read-only. Copy what you want to change into your",
            "workspace first. `anet files` lists them with their state.",
            "",
        ]
        for s in items:
            where = s.agent_path or "(not placed yet)"
            lines.append(f"- `{s.name}` ({s.level} level, from {s.target_name}): `{where}`")
        return "\n".join(lines)

    async def instruction_provider(self, agent: AgentNode) -> str:
        text = self.index_text(agent)
        self._indexed[agent.id] = text
        return text

    async def refresh_instructions(self) -> None:
        for node in self.services.graph.load().nodes.values():
            if not isinstance(node, AgentNode) or not self.services.sessions.is_running(node.id):
                continue
            if self._indexed.get(node.id) == self.index_text(node):
                continue
            try:
                await self.services.sessions.reinstall_instructions(node.id)
            except Exception:  # noqa: BLE001
                log.exception("reinstalling instructions of %s failed", node.id)

    # ------------------------------------------------------------------ bundles

    @property
    def bundles(self) -> BundleStore:
        return BundleStore(self.services.config.config_dir / "bundles")

    def _bundle_requests(self, bundle: Bundle, level: Level, target: str, confirm: list[str]):
        for entry in bundle.entries:
            if entry.repo:
                continue  # applied by the repos feature (apply_bundle)
            mode: ShareMode = "copy" if entry.mode == "copy" else entry.via
            yield (
                entry,
                ShareCreate(
                    level=level,
                    target=target,
                    source=entry.path,
                    mode=mode,
                    name=entry.name,
                    confirm=confirm,
                ),
            )

    async def apply_bundle(
        self,
        bundle_id: str,
        level: Level,
        target: str,
        confirm: list[str],
        ask: bool = True,
        refuse: Callable[[BundleEntry], str | None] | None = None,
    ) -> BundleApplyResult:
        """Share every entry of a bundle at a level. Entries already shared there (same name
        and source) are kept; refused entries are reported and the others still applied.
        ``refuse`` (an agent placing the bundle) names entries it may not place, with why."""
        bundle = self.bundles.get(bundle_id)
        target, _ = self.resolve_target(level, target)
        refused: list[str] = []
        if refuse is not None:
            kept = []
            for entry in bundle.entries:
                why = refuse(entry)
                if why:
                    refused.append(f"{entry.repo and 'repo ' + entry.repo or entry.path}: {why}")
                else:
                    kept.append(entry)
            bundle = bundle.model_copy(update={"entries": kept})
        requests = list(self._bundle_requests(bundle, level, target, confirm))
        if ask:
            needed: dict[str, Consequence] = {}
            for _entry, body in requests:
                if body.mode != "mount":
                    continue
                try:
                    source = self.policy.check(body.source)
                except PathRefused:
                    continue
                agents = self.agents_of(level, target)
                for c in await self._consequences(agents, "mount", source):
                    if c.confirm and c.id not in confirm:
                        needed.setdefault(c.id, c)
            if needed:
                raise ConfirmationNeeded(list(needed.values()))
        shares: list[Share] = []
        errors: list[str] = [f"{bundle.id}: {e}" for e in bundle.errors] + refused
        existing = {(s.level, s.target, s.name): s for s in self.list()}
        for entry, body in requests:
            try:
                name = share_name(body.name or Path(os.path.expanduser(body.source)).name)
                same = existing.get((level, target, name))
                if same is not None and same.source == str(self.policy.check(body.source)):
                    shares.append(same)
                    continue
                shares.append(await self.create(body, bundle=bundle.id, check_confirm=ask))
            except ConfirmationNeeded:
                errors.append(f"{entry.path}: the mount needs your confirmation")
            except (PathRefused, LimitExceeded, GraphError, NotFound, OSError) as exc:
                errors.append(f"{entry.path}: {exc}")
        for entry in bundle.entries:
            if not entry.repo:
                continue
            try:
                shares.append(
                    await self.services.get("repos").share_from_bundle(entry, level, target)
                )
            except (GraphError, NotFound, LookupError, OSError, ValueError) as exc:
                errors.append(f"repo {entry.repo}: {exc}")
        return BundleApplyResult(shares=shares, errors=errors)

    async def apply_bundles_to_agent(self, agent_id: str, bundle_ids: Iterable[str]) -> list[str]:
        """Bundles of the create dialog or the agent's preset, at task level. Mounts that need
        a confirmation are not made (reported); returns the errors."""
        errors: list[str] = []
        for bundle_id in bundle_ids:
            try:
                result = await self.apply_bundle(bundle_id, "task", agent_id, [], ask=False)
                errors += result.errors
            except (NotFound, GraphError) as exc:
                errors.append(f"{bundle_id}: {exc}")
        for error in errors:
            log.warning("bundle for agent %s: %s", agent_id, error)
        if errors:
            self.services.bus.publish("share.errors", {"agent": agent_id, "errors": errors})
        return errors

    async def copy_shares(self, copies: dict[str, str]) -> None:
        """After a paste: each copied agent or group gets the task or group shares of its
        original (PLAN.md 11.19), except those of a bundle its preset gives it again. A mount
        comes as a mirror (a mount changes the terok project, which the user confirms)."""
        state = self.services.graph.load()
        for share in self.list():
            new = copies.get(share.target)
            if share.level not in ("task", "group") or new is None:
                continue
            if share.source_kind != "path":
                continue  # uploads and repo shares stay with their node
            node = state.nodes.get(new)
            preset = self.services.get("presets").find(
                getattr(node, "preset", None), getattr(node, "project", None)
            )
            if share.bundle and preset is not None and share.bundle in preset.bundles:
                continue
            try:
                await self.create(
                    ShareCreate(
                        level=share.level,
                        target=new,
                        source=share.source,
                        mode="mirror" if share.mode == "mount" else share.mode,
                        name=share.name,
                    ),
                    bundle=share.bundle,
                    check_confirm=False,
                )
            except (NotFound, GraphError, ValueError, OSError, HTTPException) as exc:
                log.warning("share %s for copy %s: %s", share.name, new, exc)

    async def on_agent_created(self, agent_id: str, preset_id: str | None, project: str) -> None:
        if not preset_id:
            return
        try:
            preset = self.services.get("presets").find(preset_id, project)
        except LookupError:
            return
        if preset is not None and getattr(preset, "bundles", None):
            await self.apply_bundles_to_agent(agent_id, preset.bundles)


class ConfirmationNeeded(Exception):
    def __init__(self, items: list[Consequence]) -> None:
        super().__init__("confirm the consequences first")
        self.items = items
