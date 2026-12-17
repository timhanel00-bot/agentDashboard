"""Embed records and their placement into agent workspaces (PLAN.md 7.1).

An embed targets an agent or a group. It has one placement per affected agent: the agent
itself, or every agent inside the group at any depth, including agents that join later. A
placement stays ``pending`` until the agent's runtime object exists (first start) and is
retried on every start while ``failed``.

Copies are snapshots: uploads, host-path copies and repository clones are first staged under
``<state>/uploads/<id>/payload/<name>``, and every placement copies from that stage, so a late
joiner gets the same content as the first member. Links point at the resolved host path.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import os
import shutil
import time
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile

from agent_dashboard.domain.graph import AgentNode, GroupNode
from agent_dashboard.events import now_iso
from agent_dashboard.files import destination as destination_rules
from agent_dashboard.files import policy
from agent_dashboard.files.models import (
    AgentEmbed,
    Consequence,
    Embed,
    EmbedCreate,
    EmbedPatch,
    EmbedPreview,
    EmbedPreviewRequest,
    FsEntry,
    FsListing,
    Placement,
    UploadInfo,
)
from agent_dashboard.files.policy import LimitExceeded, PathPolicy, PathRefused
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.services import Services
from agent_dashboard.store import dumps, new_id

log = logging.getLogger(__name__)

TEROK_MOUNT = "terok-project-mount:"
TEROK_FOREIGN = "terok-foreign-project:"
UPLOAD_TTL_S = 24 * 3600


def is_repo(path: Path) -> bool:
    return (path / ".git").exists() or ((path / "HEAD").is_file() and (path / "objects").is_dir())


class EmbedService:
    def __init__(self, services: Services) -> None:
        self.services = services
        self._locks: dict[str, asyncio.Lock] = {}
        self._parents: dict[str, str | None] = {}

    # ------------------------------------------------------------------ paths

    @property
    def policy(self) -> PathPolicy:
        """Read on every use, so a changed environment (tests, config) applies at once."""
        return PathPolicy.from_env(self.services.config)

    @property
    def stage_root(self) -> Path:
        return self.services.config.uploads_dir

    def _stage(self, stage_id: str) -> Path:
        return self.stage_root / stage_id

    def list_dir(self, path: str | None, hidden: bool = False) -> FsListing:
        pol = self.policy
        roots = [str(r) for r in pol.roots]
        if not path:
            home = Path.home().resolve()
            start = home if pol.allowed(home) else pol.roots[0]
            path = str(start)
        directory = pol.check(path)
        if not directory.is_dir():
            raise PathRefused(f"not a directory: {directory}")
        entries: list[FsEntry] = []
        truncated = False
        try:
            with os.scandir(directory) as it:
                items = sorted(it, key=lambda e: e.name.lower())
        except PermissionError:
            raise PathRefused(f"permission denied: {directory}") from None
        for item in items:
            if not hidden and item.name.startswith("."):
                continue
            full = directory / item.name
            resolved = pol.allowed(full)
            if resolved is None:
                continue
            if len(entries) >= policy.LIST_MAX_ENTRIES:
                truncated = True
                break
            kind = "dir" if resolved.is_dir() else "file" if resolved.is_file() else "other"
            entries.append(
                FsEntry(
                    name=item.name,
                    path=str(full),
                    kind=kind,
                    symlink=item.is_symlink(),
                    is_repo=kind == "dir" and is_repo(resolved),
                    size=resolved.stat().st_size if kind == "file" else None,
                )
            )
        parent = directory.parent
        parent_ok = parent != directory and pol.allowed(parent) is not None
        return FsListing(
            path=str(directory),
            parent=str(parent) if parent_ok else None,
            roots=roots,
            entries=entries,
            truncated=truncated,
        )

    # ------------------------------------------------------------------ uploads

    async def save_upload(self, parts: list[tuple[str, UploadFile]]) -> list[UploadInfo]:
        """Store dropped files; each top-level name becomes one upload (file or folder)."""
        if not parts:
            raise HTTPException(400, "no files in upload")
        if len(parts) > policy.UPLOAD_MAX_FILES:
            raise LimitExceeded(f"more than {policy.UPLOAD_MAX_FILES} files in one upload")
        groups: dict[str, list[tuple[list[str], UploadFile]]] = {}
        for relpath, file in parts:
            rel = policy.safe_relative(relpath)
            groups.setdefault(rel[0], []).append((rel, file))
        infos: list[UploadInfo] = []
        stages: list[str] = []
        try:
            for top, items in groups.items():
                upload_id = new_id()
                stages.append(upload_id)
                payload = self._stage(upload_id) / "payload"
                is_dir = len(items) > 1 or len(items[0][0]) > 1
                total = 0
                for rel, file in items:
                    if len(rel) == 1 and is_dir:
                        raise PathRefused(f"{top} is both a file and a folder in this upload")
                    dest = payload.joinpath(*rel)
                    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                    total += await self._write_upload(file, dest)
                info = UploadInfo(
                    id=upload_id,
                    name=top,
                    is_dir=is_dir,
                    files=len(items),
                    bytes=total,
                    created_at=now_iso(),
                )
                self.services.store.execute(
                    "INSERT INTO uploads (id, created_at, data) VALUES (?, ?, ?)",
                    [upload_id, info.created_at, dumps(info.model_dump(mode="json"))],
                )
                infos.append(info)
        except BaseException:
            for upload_id in stages:
                self.discard_upload(upload_id)
            raise
        return infos

    async def _write_upload(self, file: UploadFile, dest: Path) -> int:
        # O_EXCL + O_NOFOLLOW: duplicate names in one request are refused, never overwritten.
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        except FileExistsError:
            raise PathRefused(f"duplicate file in upload: {dest.name}") from None
        written = 0
        try:
            while chunk := await file.read(policy.MiB):
                written += len(chunk)
                if written > policy.UPLOAD_MAX_FILE_BYTES:
                    limit = policy.UPLOAD_MAX_FILE_BYTES // policy.MiB
                    raise LimitExceeded(f"{dest.name} is larger than {limit} MiB")
                os.write(fd, chunk)
        finally:
            os.close(fd)
        return written

    def upload(self, upload_id: str) -> UploadInfo:
        row = self.services.store.query_one("SELECT data FROM uploads WHERE id=?", [upload_id])
        if row is None:
            raise NotFound(f"upload {upload_id} not found (expired or already used)")
        return UploadInfo.model_validate_json(row["data"])

    def discard_upload(self, upload_id: str) -> None:
        self.services.store.execute("DELETE FROM uploads WHERE id=?", [upload_id])
        shutil.rmtree(self._stage(upload_id), ignore_errors=True)

    def sweep_uploads(self, max_age_s: float = UPLOAD_TTL_S) -> int:
        """Remove uploads never used for an embed, and stages without any record."""
        removed = 0
        cutoff = time.time() - max_age_s
        known = {r["id"] for r in self.services.store.query("SELECT id FROM uploads")}
        for row in self.services.store.query("SELECT data FROM embeds"):
            stage = json.loads(row["data"]).get("_stage")
            if stage:
                known.add(stage)
        for row in self.services.store.query("SELECT id FROM uploads"):
            stage = self._stage(row["id"])
            if not stage.exists() or stage.stat().st_mtime < cutoff:
                self.discard_upload(row["id"])
                removed += 1
        if self.stage_root.is_dir():
            for child in self.stage_root.iterdir():
                if child.name not in known and child.stat().st_mtime < cutoff:
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
        return removed

    # ------------------------------------------------------------------ records

    def _with_placements(self, embed: Embed) -> Embed:
        rows = self.services.store.query(
            "SELECT data FROM embed_placements WHERE embed=? ORDER BY agent", [embed.id]
        )
        embed.placements = [Placement.model_validate_json(r["data"]) for r in rows]
        return embed

    def _embed_stage_id(self, embed: Embed | str) -> str | None:
        embed_id = embed if isinstance(embed, str) else embed.id
        row = self.services.store.query_one("SELECT data FROM embeds WHERE id=?", [embed_id])
        if row is None:
            return None
        return json.loads(row["data"]).get("_stage")

    def get(self, embed_id: str) -> Embed:
        row = self.services.store.query_one("SELECT data FROM embeds WHERE id=?", [embed_id])
        if row is None:
            raise NotFound(f"embed {embed_id} not found")
        return self._with_placements(Embed.model_validate_json(row["data"]))

    def of_target(self, target: str) -> list[Embed]:
        rows = self.services.store.query(
            "SELECT data FROM embeds WHERE target=? ORDER BY created_at", [target]
        )
        return [self._with_placements(Embed.model_validate_json(r["data"])) for r in rows]

    def for_agent(self, agent_id: str) -> list[AgentEmbed]:
        """Embeds that apply to the agent (its own and its groups'), with its own placement."""
        self.services.graph.get_agent(agent_id)
        result: list[AgentEmbed] = []
        for node_id in [agent_id, *self._ancestors(agent_id)]:
            for embed in self.of_target(node_id):
                item = AgentEmbed(
                    **embed.model_dump(exclude={"placements"}),
                    placements=[p for p in embed.placements if p.agent == agent_id],
                    inherited_from=None if node_id == agent_id else node_id,
                )
                result.append(item)
        return result

    def _save(self, embed: Embed, stage: str | None, confirm: list[str]) -> None:
        data = embed.model_dump(mode="json", exclude={"placements"})
        data["_stage"] = stage
        data["_confirm"] = confirm
        self.services.store.execute(
            "INSERT OR REPLACE INTO embeds (id, target, created_at, data) VALUES (?, ?, ?, ?)",
            [embed.id, embed.target, embed.created_at, dumps(data)],
        )

    def _save_placement(self, embed_id: str, placement: Placement) -> None:
        self.services.store.execute(
            "INSERT OR REPLACE INTO embed_placements (embed, agent, data) VALUES (?, ?, ?)",
            [embed_id, placement.agent, dumps(placement.model_dump(mode="json"))],
        )

    def _placement(self, embed_id: str, agent_id: str) -> Placement | None:
        row = self.services.store.query_one(
            "SELECT data FROM embed_placements WHERE embed=? AND agent=?", [embed_id, agent_id]
        )
        return Placement.model_validate_json(row["data"]) if row else None

    def _publish(self, embed_id: str, deleted: bool = False) -> None:
        if deleted:
            self.services.bus.publish("embed.deleted", {"id": embed_id})
        else:
            self.services.bus.publish("embed.updated", self.get(embed_id))

    # ------------------------------------------------------------------ graph helpers

    def _ancestors(self, node_id: str) -> list[str]:
        state = self.services.graph.load()
        chain: list[str] = []
        parent = state.node(node_id).parent
        while parent is not None:
            chain.append(parent)
            parent = state.node(parent).parent
        return chain

    def _target_agents(self, node_id: str) -> tuple[str, list[str]]:
        state = self.services.graph.load()
        node = state.node(node_id)
        if isinstance(node, AgentNode):
            return "agent", [node.id]
        agents = [n for n in state.descendants(node_id) if isinstance(state.nodes[n], AgentNode)]
        return "group", sorted(agents)

    # ------------------------------------------------------------------ consequences

    async def consequences(
        self, agent_ids: Iterable[str], mode: str, source: Path | None = None
    ) -> list[Consequence]:
        """What a link means beyond the one agent (PLAN.md 9.5); copies have none. Links are
        always read-only, so on a runtime without project mounts they need no confirmation."""
        if mode != "link":
            return []
        found: dict[str, Consequence] = {}
        for agent_id in agent_ids:
            agent = self.services.graph.get_agent(agent_id)
            try:
                runtime: Any = self.services.runtimes.get(agent.runtime)
            except KeyError:
                runtime = None
            if agent.runtime == "terok":
                items = self._terok_consequences(runtime, agent, source)
            else:
                items = []
            for c in items:
                found.setdefault(c.id, c)
        return list(found.values())

    def _terok_consequences(
        self, runtime: Any, agent: AgentNode, source: Path | None
    ) -> list[Consequence]:
        """Uses the terok runtime's ``link_preview`` when the task exists, else its options."""
        preview: dict[str, Any] | None = None
        if runtime is not None and source is not None and hasattr(runtime, "link_preview"):
            try:
                preview = runtime.link_preview(agent, source)
            except Exception:  # no task state yet: fall back to the agent's options
                preview = None
        project = str((preview or {}).get("project") or agent.runtime_options.get("project") or "?")
        if preview is not None:
            owned = bool(preview.get("owned"))
        else:
            owned = project in (getattr(runtime, "owned_projects", None) or set())
        text = (preview or {}).get("warning") or (
            f"Linking changes run.podman_args of the terok project '{project}'. Every task of "
            "that project sees the mount, not only this agent, once its container is recreated."
        )
        items = [Consequence(id=f"{TEROK_MOUNT}{project}", text=str(text))]
        if not owned:
            items.append(
                Consequence(
                    id=f"{TEROK_FOREIGN}{project}",
                    text=(
                        f"The project '{project}' was not created by this dashboard; other work "
                        "of yours may run in it. Confirm a second time to change its "
                        "configuration."
                    ),
                )
            )
        return items

    # ------------------------------------------------------------------ create

    def _resolve_source(self, body: EmbedCreate | EmbedPreviewRequest) -> tuple[Path, str]:
        """Return the resolved source path and its display name, checking the mode."""
        if body.source_kind == "upload":
            if body.mode != "copy":
                raise GraphError("uploaded files can only be copied")
            info = self.upload(body.source)
            return self._stage(info.id) / "payload" / info.name, info.name
        path = self.policy.check(body.source)
        if body.source_kind == "repo":
            if not path.is_dir() or not is_repo(path):
                raise GraphError(f"{path} is not a git repository")
        elif body.mode == "clone":
            raise GraphError("clone applies to repositories only")
        return path, path.name

    async def preview(self, body: EmbedPreviewRequest) -> EmbedPreview:
        source, name = self._resolve_source(body)
        kind, agents = self._target_agents(body.target)
        return EmbedPreview(
            target_kind=kind,  # type: ignore[arg-type]
            agents=agents,
            source=str(source) if body.source_kind != "upload" else name,
            name=name,
            is_dir=source.is_dir(),
            is_repo=source.is_dir() and is_repo(source),
            consequences=await self.consequences(agents, body.mode, source),
        )

    async def create(self, target: str, body: EmbedCreate, from_preset: bool = False) -> Embed:
        source, name = self._resolve_source(body)
        kind, agents = self._target_agents(target)
        destination = self._destination(body.mode, body.destination)
        # A fresh read needs the host path at every placement: path and repo sources only.
        fresh = body.fresh and body.source_kind != "upload" and body.mode != "link"
        needed = [c for c in await self.consequences(agents, body.mode, source) if c.confirm]
        missing = [c for c in needed if c.id not in body.confirm]
        if missing:
            raise HTTPException(
                409,
                {
                    "message": "confirm the consequences of this link first",
                    "consequences": [c.model_dump() for c in missing],
                },
            )
        if destination is None:
            self._check_name_free(name, agents)
        embed_id = new_id()
        stage: str | None = None
        files = size = 0
        skipped: list[str] = []
        if body.source_kind == "upload":
            info = self.upload(body.source)
            stage, files, size = info.id, info.files, info.bytes
            # The upload becomes the embed's stage: no longer listed as an unused upload.
            self.services.store.execute("DELETE FROM uploads WHERE id=?", [info.id])
        elif body.mode == "copy":
            stage = embed_id
            dest = self._stage(stage) / "payload" / name
            try:
                report = await asyncio.to_thread(policy.snapshot_tree, source, dest)
            except BaseException:
                shutil.rmtree(self._stage(stage), ignore_errors=True)
                raise
            files, size, skipped = report.files, report.bytes, report.skipped
        elif body.mode == "clone":
            stage = embed_id
            await self._clone(source, self._stage(stage) / "payload" / name)
        embed = Embed(
            id=embed_id,
            target=target,
            target_kind=kind,  # type: ignore[arg-type]
            source_kind=body.source_kind,
            source=str(source) if body.source_kind != "upload" else name,
            name=name,
            mode=body.mode,
            created_at=now_iso(),
            files=files,
            bytes=size,
            skipped=skipped[:50],
            destination=destination,
            setup=body.setup,
            fresh=fresh,
            run=body.run.strip() if body.mode != "link" else "",
            from_preset=from_preset,
        )
        with self.services.store.tx():
            self._save(embed, stage, list(body.confirm))
            for agent_id in agents:
                self._save_placement(embed_id, Placement(agent=agent_id))
        for agent_id in agents:
            await self._place(embed_id, agent_id)
        self._publish(embed_id)
        return self.get(embed_id)

    @staticmethod
    def _destination(mode: str, value: str | None) -> str | None:
        """The normalised destination of a copy or clone; links have none."""
        if not value or not value.strip() or mode == "link":
            return None
        try:
            return destination_rules.normalise(value)
        except destination_rules.DestinationRefused as exc:
            raise GraphError(str(exc)) from None

    async def update(self, embed_id: str, body: EmbedPatch) -> Embed:
        """Change the options of an embed; placements made already stay as they are."""
        embed = self.get(embed_id)
        given = body.model_fields_set
        if body.setup is not None:
            embed.setup = body.setup
        if "destination" in given:
            embed.destination = self._destination(embed.mode, body.destination)
        if body.fresh is not None:
            embed.fresh = body.fresh and embed.source_kind != "upload" and embed.mode != "link"
        if body.run is not None and embed.mode != "link":
            embed.run = body.run.strip()
        self._save(embed, self._embed_stage_id(embed), self._confirmed(embed.id))
        self._publish(embed.id)
        return self.get(embed.id)

    def _confirmed(self, embed_id: str) -> list[str]:
        row = self.services.store.query_one("SELECT data FROM embeds WHERE id=?", [embed_id])
        return list(json.loads(row["data"]).get("_confirm") or []) if row else []

    async def copy_setup(self, copies: dict[str, str]) -> None:
        """After a paste: each copied node gets the setup embeds of its original (not those
        its preset gives it again), placed at its first start."""
        for old, new in copies.items():
            for embed in self.of_target(old):
                if not embed.setup or embed.from_preset:
                    continue
                try:
                    await self._duplicate(embed, new)
                except (NotFound, GraphError, OSError) as exc:
                    log.warning("setup file %s for copy %s: %s", embed.name, new, exc)

    async def _duplicate(self, embed: Embed, target: str) -> Embed:
        kind, agents = self._target_agents(target)
        copy = embed.model_copy(
            update={"id": new_id(), "target": target, "target_kind": kind, "placements": []},
            deep=True,
        )
        copy.created_at = now_iso()
        stage = self._embed_stage_id(embed)
        new_stage: str | None = None
        if stage and (self._stage(stage) / "payload").exists():
            new_stage = copy.id
            await asyncio.to_thread(
                shutil.copytree, self._stage(stage), self._stage(new_stage), symlinks=True
            )
        with self.services.store.tx():
            self._save(copy, new_stage, self._confirmed(embed.id))
            for agent_id in agents:
                self._save_placement(copy.id, Placement(agent=agent_id))
        for agent_id in agents:
            await self._place(copy.id, agent_id)
        self._publish(copy.id)
        return copy

    async def apply_preset_files(self, agent_id: str, entries: list[Any]) -> list[str]:
        """The files of an agent's preset (``PresetFileEntry``), as setup embeds of the new
        agent; returns the errors (a missing host path is reported, the rest still placed)."""
        errors: list[str] = []
        for entry in entries:
            try:
                path = self.policy.check(str(Path(entry.path).expanduser()))
                kind = "repo" if entry.mode == "clone" else "path"
                await self.create(
                    agent_id,
                    EmbedCreate(
                        source_kind=kind,
                        source=str(path),
                        mode=entry.mode,
                        destination=entry.destination,
                        setup=True,
                        fresh=entry.fresh,
                        run=entry.run,
                    ),
                    from_preset=True,
                )
            except HTTPException as exc:
                errors.append(f"{entry.path}: {exc.detail}")
            except (PathRefused, GraphError, RuntimeFailure, OSError, NotFound) as exc:
                errors.append(f"{entry.path}: {exc}")
        for error in errors:
            log.warning("preset file for agent %s: %s", agent_id, error)
        if errors:
            self.services.bus.publish("embed.errors", {"agent": agent_id, "errors": errors})
        return errors

    def _check_name_free(self, name: str, agents: list[str]) -> None:
        for agent_id in agents:
            for embed in self.for_agent(agent_id):
                if embed.name == name:
                    raise HTTPException(
                        409, f"an embed named '{name}' already exists for this agent"
                    )

    async def _clone(self, source: Path, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        git = shutil.which("git")
        if git is None:
            raise RuntimeFailure("git is not installed")
        terok_data = (Path.home() / ".local/share/terok").resolve()
        if source.is_relative_to(terok_data):
            raise PathRefused("never run git in a terok workspace from the host; use copy")
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/"),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        proc = await asyncio.create_subprocess_exec(
            git,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.file.allow=always",
            "clone",
            "--no-hardlinks",
            "--quiet",
            "--",
            str(source),
            str(dest),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=600)
        except TimeoutError:
            proc.kill()
            shutil.rmtree(dest.parent.parent, ignore_errors=True)
            raise RuntimeFailure("git clone took longer than 10 minutes") from None
        if proc.returncode:
            shutil.rmtree(dest.parent.parent, ignore_errors=True)
            raise RuntimeFailure(f"git clone failed: {err.decode(errors='replace').strip()}")

    # ------------------------------------------------------------------ placing

    def _lock(self, agent_id: str) -> asyncio.Lock:
        return self._locks.setdefault(agent_id, asyncio.Lock())

    def _source_for(self, embed: Embed) -> Path:
        stage = self._embed_stage_id(embed)
        if stage:
            return self._stage(stage) / "payload" / embed.name
        # Links re-check the policy: the host path may have changed since it was chosen.
        return self.policy.check(embed.source)

    @contextlib.asynccontextmanager
    async def _fresh_source(self, embed: Embed) -> AsyncIterator[Path | None]:
        """For a ``fresh`` embed: a new snapshot (or clone) of the host path for this one
        placement, removed afterwards; else None (the stage made when it was created)."""
        if not embed.fresh or embed.source_kind == "upload" or embed.mode == "link":
            yield None
            return
        tmp = self._stage(f"fresh-{new_id()}")
        try:
            source = self.policy.check(embed.source)
            dest = tmp / "payload" / embed.name
            if embed.mode == "clone":
                await self._clone(source, dest)
            else:
                await asyncio.to_thread(policy.snapshot_tree, source, dest)
            yield dest
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    async def _place(self, embed_id: str, agent_id: str) -> Placement:
        async with self._lock(agent_id):
            return await self._place_locked(embed_id, agent_id)

    async def _place_locked(self, embed_id: str, agent_id: str) -> Placement:
        embed = self.get(embed_id)
        placement = self._placement(embed_id, agent_id) or Placement(agent=agent_id)
        if placement.status == "placed":
            return placement
        agent = self.services.graph.get_agent(agent_id)
        if agent.runtime_ref is None:
            placement.status, placement.detail = "pending", "placed when the agent first starts"
            self._save_placement(embed_id, placement)
            return placement
        try:
            runtime = self.services.runtimes.get(agent.runtime)
            mode = "link" if embed.mode == "link" else "copy"
            async with self._fresh_source(embed) as fresh:
                source = fresh or self._source_for(embed)
                kwargs = self._embed_kwargs(runtime, agent, embed, source) if mode == "link" else {}
                if embed.destination:
                    kwargs["destination"] = embed.destination
                if embed.run:
                    kwargs["run"] = embed.run
                # The runtime places the copy without the host following anything in the
                # agent's workspace, and keeps it out of git (PLAN.md 7.1).
                result = await runtime.embed(agent, source, mode, **kwargs)
            placement.status, placement.target_path = "placed", result.target_path
            placement.detail = result.detail
            if fresh is not None:
                placement.detail += "; read anew from the host path"
        except (RuntimeFailure, PathRefused, OSError, KeyError, NotImplementedError) as exc:
            log.warning("embed %s into %s failed: %s", embed_id, agent_id, exc)
            placement.status, placement.detail = "failed", str(exc) or type(exc).__name__
        self._save_placement(embed_id, placement)
        return placement

    def _embed_kwargs(
        self, runtime: Any, agent: AgentNode, embed: Embed, source: Path
    ) -> dict[str, Any]:
        """Pass the user's second confirmation for a foreign terok project to the runtime."""
        if "confirm_project" not in inspect.signature(runtime.embed).parameters:
            return {}
        row = self.services.store.query_one("SELECT data FROM embeds WHERE id=?", [embed.id])
        confirmed = json.loads(row["data"]).get("_confirm") or [] if row else []
        project = agent.runtime_options.get("project")
        try:
            project = runtime.link_preview(agent, source).get("project") or project
        except Exception:  # no preview (other runtime, or no task state yet)
            pass
        if project and f"{TEROK_FOREIGN}{project}" in confirmed:
            return {"confirm_project": project}
        return {}

    async def _unplace(self, embed_id: str, placement: Placement) -> str | None:
        """Remove one placement from its workspace; returns an error text or None."""
        if placement.status != "placed" or not placement.target_path:
            return None
        row = self.services.store.query_one("SELECT data FROM embeds WHERE id=?", [embed_id])
        if row and json.loads(row["data"]).get("destination"):
            # Merged into a folder of the agent (``~``, ``~/.config``...): what was there
            # before cannot be told apart, so nothing is deleted; the copy stays until the
            # agent's environment is made anew.
            return None
        try:
            agent = self.services.graph.get_agent(placement.agent)
            runtime = self.services.runtimes.get(agent.runtime)
            await runtime.remove_embed(agent, placement.target_path)
        except NotFound:
            return None
        except (RuntimeFailure, OSError, KeyError) as exc:
            return f"{placement.agent}: {exc}"
        return None

    async def reconcile(self, agent_id: str) -> None:
        """Bring the agent's placements in line with its own and its groups' embeds."""
        try:
            agent = self.services.graph.get_agent(agent_id)
        except (NotFound, GraphError):
            return
        wanted = {e.id for n in [agent.id, *self._ancestors(agent.id)] for e in self.of_target(n)}
        rows = self.services.store.query(
            "SELECT embed, data FROM embed_placements WHERE agent=?", [agent_id]
        )
        changed: set[str] = set()
        for row in rows:
            if row["embed"] not in wanted:
                placement = Placement.model_validate_json(row["data"])
                error = await self._unplace(row["embed"], placement)
                if error:
                    log.warning("could not remove embed after leaving group: %s", error)
                self.services.store.execute(
                    "DELETE FROM embed_placements WHERE embed=? AND agent=?",
                    [row["embed"], agent_id],
                )
                changed.add(row["embed"])
        for embed_id in sorted(wanted):
            before = self._placement(embed_id, agent_id)
            if before is not None and before.status == "placed":
                continue
            after = await self._place(embed_id, agent_id)
            if before != after:
                changed.add(embed_id)
        for embed_id in changed:
            if self.services.store.query_one("SELECT 1 FROM embeds WHERE id=?", [embed_id]):
                self._publish(embed_id)

    # ------------------------------------------------------------------ removal

    async def remove(self, embed_id: str, force: bool = False) -> list[str]:
        """Remove the embed from every workspace and delete it; returns removal errors."""
        embed = self.get(embed_id)
        errors: list[str] = []
        for placement in embed.placements:
            error = await self._unplace(embed_id, placement)
            if error:
                errors.append(error)
                placement.status, placement.detail = "failed", f"removal failed: {error}"
                self._save_placement(embed_id, placement)
            else:
                self.services.store.execute(
                    "DELETE FROM embed_placements WHERE embed=? AND agent=?",
                    [embed_id, placement.agent],
                )
        if errors and not force:
            self._publish(embed_id)
            raise HTTPException(
                409,
                {"message": "some workspaces could not be cleaned", "errors": errors},
            )
        stage = self._embed_stage_id(embed_id)
        with self.services.store.tx():
            self.services.store.execute("DELETE FROM embed_placements WHERE embed=?", [embed_id])
            self.services.store.execute("DELETE FROM embeds WHERE id=?", [embed_id])
        if stage:
            shutil.rmtree(self._stage(stage), ignore_errors=True)
        self._publish(embed_id, deleted=True)
        return errors

    # ------------------------------------------------------------------ graph events

    async def on_node_event(self, event: Any) -> None:
        data = event.data or {}
        node_id = data.get("id")
        if not node_id:
            return
        if event.type == "node.deleted":
            self._parents.pop(node_id, None)
            for embed in self.of_target(node_id):
                stage = self._embed_stage_id(embed)
                self.services.store.execute(
                    "DELETE FROM embed_placements WHERE embed=?", [embed.id]
                )
                self.services.store.execute("DELETE FROM embeds WHERE id=?", [embed.id])
                if stage:
                    shutil.rmtree(self._stage(stage), ignore_errors=True)
                self.services.bus.publish("embed.deleted", {"id": embed.id})
            self.services.store.execute("DELETE FROM embed_placements WHERE agent=?", [node_id])
            return
        parent = data.get("parent")
        known = node_id in self._parents
        previous = self._parents.get(node_id)
        self._parents[node_id] = parent
        if known and previous == parent:
            return
        state = self.services.graph.load()
        if node_id not in state.nodes:
            return
        node = state.nodes[node_id]
        if isinstance(node, GroupNode):
            agents = [
                n for n in state.descendants(node_id) if isinstance(state.nodes[n], AgentNode)
            ]
        else:
            agents = [node_id]
        for agent_id in agents:
            await self.reconcile(agent_id)

    def remember_parents(self) -> None:
        for node in self.services.graph.load().nodes.values():
            self._parents[node.id] = node.parent
