"""Repos shared at a level (PLAN.md 11.10, "Sharing a repo as a file share or bundle").

A repo share is an entry of the sharing service (``source_kind`` repo, mode mirror), so it
shows in the Files view, the Shared tab, ``anet files`` and bundles like every share. The
sharing service hard-links its source into ``links/<level>/...`` of the project's shared
folder. The source is written only by the host:

* ``mirror``: the bare mirror itself (``<shared>/repos/<name>.git``).
* ``checkout``: ``<state>/repo-checkouts/<share id>/tree``, a working tree of ``ref`` written
  with ``git archive`` into a fresh directory (2 GiB limit, unpacked with tarfile's ``data``
  filter, so nothing in it leaves the directory) and swapped in when the ref moved.

Names are checked by the sharing service (``share_name``) and the share id is a generated
id, so no repo name or share name can leave the level's folder.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import shutil
import tarfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_dashboard.domain.graph import AgentNode, GroupNode
from agent_dashboard.graph.core import GraphError, GraphState, NotFound
from agent_dashboard.repos import git
from agent_dashboard.repos.git import GitError
from agent_dashboard.repos.models import Repo, RepoShare, ShareForm, ShareLevel
from agent_dashboard.store import new_id

if TYPE_CHECKING:
    from agent_dashboard.repos.service import RepoService

log = logging.getLogger(__name__)

MAX_CHECKOUT_BYTES = 2 * 1024**3
SHARING_LEVEL = {"project": "project", "group": "group", "agent": "task"}
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class RepoShares:
    def __init__(self, repos: RepoService) -> None:
        self.repos = repos
        self.services = repos.services
        self.store = repos.store
        self.root = self.services.config.state_dir / "repo-checkouts"

    @property
    def sharing(self) -> Any:
        return self.services.get("sharing")

    # ------------------------------------------------------------------ records

    def of_repo(self, repo_id: str) -> list[RepoShare]:
        rows = self.store.query(
            "SELECT data FROM repo_shares WHERE repo=? ORDER BY rowid", [repo_id]
        )
        return [RepoShare.model_validate_json(r["data"]) for r in rows]

    def get(self, share_id: str) -> RepoShare:
        row = self.store.query_one("SELECT data FROM repo_shares WHERE id=?", [share_id])
        if row is None:
            raise NotFound(f"unknown repo share {share_id}")
        return RepoShare.model_validate_json(row["data"])

    def _save(self, share: RepoShare, insert: bool = False) -> None:
        if insert:
            self.store.execute(
                "INSERT INTO repo_shares(id, repo, data) VALUES(?,?,?)",
                [share.id, share.repo_id, share.model_dump_json()],
            )
        else:
            self.store.execute(
                "UPDATE repo_shares SET data=? WHERE id=?", [share.model_dump_json(), share.id]
            )

    def forget(self, share_id: str) -> RepoShare | None:
        """Drop the record and the checkout (the sharing entry is gone or going)."""
        try:
            share = self.get(share_id)
        except NotFound:
            return None
        self.store.execute("DELETE FROM repo_shares WHERE id=?", [share_id])
        if _ID.match(share_id):
            shutil.rmtree(self.root / share_id, ignore_errors=True)
        return share

    # ------------------------------------------------------------------ levels

    def check_level(self, repo: Repo, level: ShareLevel) -> None:
        if level.kind == "project":
            if level.id != repo.project_id:
                raise GraphError("a repo is shared only inside its own project")
            return
        node = self.services.graph.load().nodes.get(level.id)
        wanted = GroupNode if level.kind == "group" else AgentNode
        if not isinstance(node, wanted) or node.project != repo.project_id:
            raise GraphError(f"no {level.kind} {level.id!r} in the repo's project")

    @staticmethod
    def own_level(agent: AgentNode) -> ShareLevel:
        if agent.parent is None:
            return ShareLevel(kind="project", id=agent.project)
        return ShareLevel(kind="group", id=agent.parent)

    @staticmethod
    def level_at(state: GraphState, agent: AgentNode, at: str | None) -> ShareLevel:
        """Where an agent hands something over: its own level (``at`` empty) or a group or an
        agent in its scope, i.e. its own level and below (PLAN.md 11.6). Never above it, never
        another project. ``state`` is the caller's project view."""
        if not at or at in ("here", "."):
            return RepoShares.own_level(agent)
        if at in state.nodes:
            node = state.nodes[at]
        else:
            matches = [n for n in state.nodes.values() if n.name == at]
            if len(matches) > 1:
                ids = ", ".join(n.id for n in matches)
                raise GraphError(f"name {at!r} is ambiguous; use one of the ids: {ids}")
            if not matches:
                raise NotFound(f"no group or agent {at!r}; `anet ctl network.read` lists them")
            node = matches[0]
        if node.id == agent.parent:
            return RepoShares.own_level(agent)
        if node.id == agent.id:
            return ShareLevel(kind="agent", id=agent.id)
        if node.id not in state.scope(agent.id):
            raise PermissionError(
                f"{node.name} is not at your level or below; you hand things over only to your "
                "own level, your siblings and what is inside sibling groups"
            )
        if isinstance(node, GroupNode):
            return ShareLevel(kind="group", id=node.id)
        return ShareLevel(kind="agent", id=node.id)

    @staticmethod
    def applies(state: GraphState, agent: AgentNode, share: RepoShare) -> bool:
        if share.level.kind == "project":
            return share.level.id == agent.project
        if share.level.kind == "agent":
            return share.level.id == agent.id
        return share.level.id in state.ancestors(agent.id)

    def mirror_shared_with(self, state: GraphState, agent: AgentNode, repo: Repo) -> bool:
        return any(
            s.form == "mirror" and self.applies(state, agent, s) for s in self.of_repo(repo.id)
        )

    # ------------------------------------------------------------------ share / unshare

    async def share(
        self,
        repo: Repo,
        level: ShareLevel,
        form: ShareForm,
        ref: str | None,
        name: str | None,
        created_by: str | None,
    ) -> RepoShare:
        self.check_level(repo, level)
        path = self.repos._ready(repo)
        if form == "checkout":
            try:
                ref = await git.check_branch(_branch(ref or repo.default_branch), "ref")
            except ValueError as exc:
                raise GraphError(str(exc)) from None
            if not (await self._sha(path, ref)):
                raise GraphError(f"repo {repo.name} has no branch {ref}")
        else:
            ref = None
        name = name or (f"{repo.name}.git" if form == "mirror" else repo.name)
        sharing = self.sharing
        record = RepoShare(
            id=new_id(),
            repo_id=repo.id,
            level=level,
            form=form,
            ref=ref,
            name=name,
            created_by=created_by,
        )
        entry = None
        try:
            source = path if form == "mirror" else await self._write_checkout(repo, record)
            entry = await sharing.create_internal(
                SHARING_LEVEL[level.kind],
                level.id,
                name,
                source,
                f"repo {repo.name}" + (f" @ {ref}" if ref else " (bare)"),
                share_id=record.id,
            )
            record.name, record.path = entry.name, entry.path
            self._save(record, insert=True)
            await sharing.realise(entry.id)
        except BaseException:
            self.forget(record.id)
            shutil.rmtree(self.root / record.id, ignore_errors=True)
            if entry is not None:
                try:
                    await sharing.remove(entry.id)
                except NotFound:
                    pass
            raise
        self.repos.changed(repo.project_id)
        return self.get(record.id)

    async def unshare(self, share_id: str) -> None:
        record = self.get(share_id)
        try:
            await self.sharing.remove(share_id)
        except NotFound:
            pass
        self.forget(share_id)
        try:
            self.repos.changed(self.repos.get(record.repo_id).project_id)
        except NotFound:
            pass

    async def refresh(self, repo: Repo) -> None:
        """After the mirror changed: rebuild the mirror shares, rewrite moved checkouts."""
        for record in self.of_repo(repo.id):
            try:
                if record.form == "checkout":
                    sha = await self._sha(self.repos.mirror(repo), record.ref or "")
                    if not sha or sha == record.sha:
                        continue
                    await self._write_checkout(repo, record)
                await self.sharing.realise(record.id)
            except (GitError, OSError, ValueError, NotFound) as exc:
                log.warning("refreshing repo share %s failed: %s", record.id, exc)

    async def restored(self, repo: Repo) -> None:
        """After a backup was restored: place every share again from the mirror."""
        for record in self.of_repo(repo.id):
            record.sha = None
            self._save(record)
            mirror = self.repos.mirror(repo)
            try:
                self.sharing.relink(
                    record.id, mirror if record.form == "mirror" else self.root / record.id / "tree"
                )
            except NotFound:
                continue
        await self.refresh(repo)

    # ------------------------------------------------------------------ checkout

    async def _sha(self, git_dir: Path, ref: str) -> str:
        result = await git.run(
            ["rev-parse", "--verify", "--quiet", f"refs/heads/{ref}^{{commit}}"],
            git_dir=git_dir,
            check=False,
        )
        return result.stdout.strip() if result.ok else ""

    async def _write_checkout(self, repo: Repo, record: RepoShare) -> Path:
        """Write the tree of ``record.ref`` into a fresh directory and swap it in."""
        if not _ID.match(record.id):
            raise ValueError("invalid share id")
        mirror = self.repos.mirror(repo)
        sha = await self._sha(mirror, record.ref or "")
        if not sha:
            raise ValueError(f"repo {repo.name} has no branch {record.ref}")
        base = self.root / record.id
        base.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(4)
        tar = base / f".archive-{token}.tar"
        new = base / f".new-{token}"
        try:
            await git.run(
                ["archive", "--format=tar", sha],
                git_dir=mirror,
                timeout=git.NETWORK_TIMEOUT_S,
                stdout_file=tar,
            )
            await asyncio.to_thread(_unpack, tar, new)
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            raise
        finally:
            tar.unlink(missing_ok=True)
        tree = base / "tree"
        old = base / f".old-{token}"
        if tree.exists():
            os.rename(tree, old)
        os.rename(new, tree)
        shutil.rmtree(old, ignore_errors=True)
        record.sha = sha
        if self.store.query_one("SELECT 1 FROM repo_shares WHERE id=?", [record.id]):
            self._save(record)
        return tree


def _branch(ref: str) -> str:
    return ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ref


def _unpack(tar_path: Path, dest: Path) -> None:
    if tar_path.stat().st_size > MAX_CHECKOUT_BYTES + 64 * 1024**2:
        raise ValueError("the checkout is larger than 2 GiB")
    with tarfile.open(tar_path) as archive:
        members = archive.getmembers()
        if sum(m.size for m in members if m.isfile()) > MAX_CHECKOUT_BYTES:
            raise ValueError("the checkout is larger than 2 GiB")
        dest.mkdir()
        archive.extractall(dest, filter="data")
