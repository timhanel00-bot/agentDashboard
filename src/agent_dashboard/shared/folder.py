"""``<state>/shared/``: what the host hands to every agent, read-only (PLAN.md 7.1).

Layout::

    skills/<name>/...            the published skill repository (no history)
    agents/<id>/skills/<name>    per-agent view: relative symlinks to ../../../skills/<name>,
                                 exactly the agent's effective skills (for native discovery)
    bin/anet                     the agent-side network CLI
    links/<slot>                 link embeds: a mount point (terok) or a symlink (local runtimes)

Only the host writes here, and agents see it read-only (terok mounts it at ``/agentdash``), so
nothing in it can have been planted by an agent and ordinary path operations are safe.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from agent_dashboard.skills.store import NAME_RE, read_tree, write_tree

CONTAINER_PATH = "/agentdash"


def link_slot(source: Path) -> str:
    """Deterministic slot name for a link source: readable name plus a hash of the path."""
    resolved = str(Path(source).resolve())
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(resolved).name).strip("-.")[:48] or "link"
    digest = hashlib.sha256(resolved.encode()).hexdigest()[:8]
    return f"{name}-{digest}"


class SharedFolder:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @property
    def skills(self) -> Path:
        return self.root / "skills"

    @property
    def bin(self) -> Path:
        return self.root / "bin"

    @property
    def links(self) -> Path:
        return self.root / "links"

    @property
    def agents(self) -> Path:
        return self.root / "agents"

    def ensure(self) -> None:
        for path in (self.root, self.skills, self.bin, self.links, self.agents):
            path.mkdir(parents=True, exist_ok=True)
            path.chmod(0o755)

    # ------------------------------------------------------------------ anet

    def publish_cli(self, source: Path) -> None:
        self.ensure()
        data = source.read_bytes()
        target = self.bin / "anet"
        if target.is_file() and target.read_bytes() == data:
            return
        tmp = self.bin / f".anet.{secrets.token_hex(4)}.tmp"
        tmp.write_bytes(data)
        tmp.chmod(0o755)
        os.replace(tmp, target)

    # ------------------------------------------------------------------ skills

    def published(self) -> list[str]:
        if not self.skills.is_dir():
            return []
        return sorted(p.name for p in self.skills.iterdir() if p.is_dir() and NAME_RE.match(p.name))

    def publish_skill(self, name: str, files: dict[str, bytes] | None) -> bool:
        """Publish ``files`` as skill ``name`` (None removes it). True when anything changed."""
        if not NAME_RE.match(name):
            return False
        self.ensure()
        target = self.skills / name
        if files is None:
            if target.exists():
                shutil.rmtree(target)
                return True
            return False
        if target.is_dir():
            try:
                if read_tree(target) == files:
                    return False
            except Exception:  # noqa: BLE001 - republish whatever is there
                pass
        write_tree(target, files)
        for path in target.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
            elif path.is_file():
                executable = path.relative_to(target).parts[0] == "scripts"
                path.chmod(0o755 if executable else 0o644)
        target.chmod(0o755)
        return True

    def publish_all(self, store) -> list[str]:
        """Mirror the repository; returns the names that changed."""
        changed = []
        names = set(store.names())
        for name in sorted(names):
            try:
                if self.publish_skill(name, store.files(name)):
                    changed.append(name)
            except Exception:  # noqa: BLE001 - one broken skill must not stop the rest
                continue
        for name in self.published():
            if name not in names and self.publish_skill(name, None):
                changed.append(name)
        return changed

    def set_agent_skills(self, agent_id: str, names: Iterable[str]) -> bool:
        """Point ``agents/<id>/skills/`` at exactly ``names``. True when it changed."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", agent_id):
            return False
        wanted = sorted({n for n in names if NAME_RE.match(n)})
        view = self.agents / agent_id / "skills"
        current = sorted(p.name for p in view.iterdir()) if view.is_dir() else None
        if current == wanted:
            return False
        tmp = self.agents / agent_id / f".skills.{secrets.token_hex(4)}"
        tmp.mkdir(parents=True)
        for name in wanted:
            (tmp / name).symlink_to(f"../../../skills/{name}")
        old = None
        if view.exists():
            old = self.agents / agent_id / f".old.{secrets.token_hex(4)}"
            view.rename(old)
        tmp.rename(view)
        for path in (tmp.parent, view):
            path.chmod(0o755)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
        return True

    def drop_agent(self, agent_id: str) -> None:
        if re.fullmatch(r"[A-Za-z0-9_-]+", agent_id):
            shutil.rmtree(self.agents / agent_id, ignore_errors=True)

    # ------------------------------------------------------------------ links

    def link_path(self, slot: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", slot) or slot.startswith("."):
            raise ValueError(f"invalid link slot {slot!r}")
        return self.links / slot

    def make_mountpoint(self, slot: str, is_dir: bool) -> Path:
        """An empty directory or file a container mount can sit on (the parent mount is
        read-only, so the mount point must already exist on the host)."""
        self.ensure()
        path = self.link_path(slot)
        if path.is_symlink() or (path.exists() and path.is_dir() != is_dir):
            self.remove_link(slot)
        if is_dir:
            path.mkdir(exist_ok=True)
        elif not path.exists():
            path.touch()
        return path

    def make_symlink(self, slot: str, source: Path) -> Path:
        self.ensure()
        path = self.link_path(slot)
        target = str(Path(source).resolve())
        if path.is_symlink() and os.readlink(path) == target:
            return path
        self.remove_link(slot)
        path.symlink_to(target)
        return path

    def remove_link(self, slot: str) -> None:
        path = self.link_path(slot)
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            # A mount point: empty on the host (the mount lives only in the container).
            shutil.rmtree(path, ignore_errors=True)


class SharedFolders:
    """Which shared folder an agent sees: the single place that decides it.

    One per dashboard project, ``<state>/projects/<id>/shared`` (PLAN.md 11.3), mounted
    read-only at ``/agentdash`` in that project's tasks. Callers never build the path
    themselves. A node without a project (only before the projects service assigned one)
    falls back to the old single folder ``<state>/shared``.
    """

    def __init__(self, config: Any) -> None:
        self.config = config
        self._folders: dict[Path, SharedFolder] = {}

    def _at(self, root: Path) -> SharedFolder:
        if root not in self._folders:
            self._folders[root] = SharedFolder(root)
        return self._folders[root]

    def for_project(self, project_id: str) -> SharedFolder:
        if not project_id or not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
            return self._at(self.config.shared_dir)
        return self._at(self.config.project_dir(project_id) / "shared")

    def for_agent(self, agent: Any) -> SharedFolder:
        """The folder mounted read-only at ``CONTAINER_PATH`` for this agent."""
        return self.for_project(getattr(agent, "project", "") or "")

    def all(self) -> list[SharedFolder]:
        """Every shared folder (publishing the skills and ``anet`` goes to each)."""
        root = self.config.state_dir / "projects"
        folders = []
        if root.is_dir():
            for path in sorted(root.iterdir()):
                if (path / "shared").is_dir():
                    folders.append(self._at(path / "shared"))
        return folders or [self._at(self.config.shared_dir)]

    def prepare(self, project_id: str, anet_source: Path | None = None) -> SharedFolder:
        """Create a project's folder with ``bin/anet`` (skills are published by the skills
        package)."""
        folder = self.for_project(project_id)
        folder.ensure()
        if anet_source is not None:
            folder.publish_cli(anet_source)
        return folder

    def remove_project(self, project_id: str) -> None:
        if project_id and re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
            shutil.rmtree(self.config.project_dir(project_id) / "shared", ignore_errors=True)
