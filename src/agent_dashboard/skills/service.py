"""The ``skills`` service: effective skills, publishing and the instruction index.

Effective skills of an agent (PLAN.md 6.3): its own, then those of every enclosing group from
the innermost outwards, then the preset's, then the role skill of a manager or coordinator
(PLAN.md 11.6), then the base skills every agent needs to use its
channels (``network-messaging``), so an agent created without a preset gets them too. Each skill
is listed once with all its sources.

Publishing mirrors the whole repository into the host-owned shared folder
(``<state>/shared/skills/``, PLAN.md 7.1), which agents see read-only; nothing is copied into an
agent's own directories. Sync points the agent's view ``shared/agents/<id>/skills/`` at its
effective skills and refreshes the skill index in its instructions. It runs from the
instruction provider (on every start) and after relevant changes: a node's skills, parent or
preset, a group's skills, or any skill in the repository.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_dashboard.capabilities.registry import reaches_scope
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import Event
from agent_dashboard.graph.core import GraphState
from agent_dashboard.resources import resource
from agent_dashboard.shared.folder import CONTAINER_PATH, SharedFolders
from agent_dashboard.skills.schemas import EffectiveSkill, SkillSource, SkillUser
from agent_dashboard.skills.store import (
    NAME_RE,
    SkillError,
    SkillNotFound,
    SkillStore,
    read_tree,
)

if TYPE_CHECKING:
    from agent_dashboard.services import Services

log = logging.getLogger(__name__)

BUILTIN_SKILLS = resource("skills")
BUILTIN_AUTHOR = "builtin"
# Last bundled copies before the dashboard recorded installed digests. Preserve any
# different, untracked copy on the first upgrade, even with only builtin history.
LEGACY_BUILTINS = {
    "repo-control": "f086490554458c04eb7149ed48e9b1858c1f9835b198a39b13050899575cb0d3",
    "repo-workflow": "a3b5c7d95ba121cf8b1e4f450632facc52e4d73e912b5c4e42817bffcc32a13d",
    "network-messaging": "c44bde04193a13c63e199f6e77f8bd783204645e0be2c519b3325fb6941ea9ae",
}
# Skills every agent gets, with or without a preset: without them it cannot use its channels.
BASE_SKILLS = ["network-messaging"]
# The skills that come with each role (PLAN.md 11.6), with the source name shown for them.
ROLE_SKILLS: dict[str, tuple[list[str], str]] = {
    "manager": (["network-management", "network-broadcast"], "manager role"),
    "coordinator": (["network-coordination", "network-broadcast"], "coordinator role"),
}


SHARED_SCOPE = "shared"


def project_scope(project_id: str) -> str:
    return f"project:{project_id}"


def role_skills(agent: AgentNode) -> tuple[list[str], str] | None:
    """The skills of its role; one that only holds ``messages.scope`` gets those on reach."""
    if agent.options.role == "plain" and reaches_scope(agent):
        return ROLE_SKILLS["coordinator"][0], "messages.scope"
    return ROLE_SKILLS.get(agent.options.role)


class SkillService:
    def __init__(self, services: Services, store: SkillStore, debounce_s: float = 0.2) -> None:
        self.services = services
        self.store = store
        self.debounce_s = debounce_s
        self._synced: dict[str, tuple] = {}
        self._indexed: dict[str, str] = {}
        self._node_keys: dict[str, tuple] = {}
        self._pending: asyncio.Task | None = None

    # ------------------------------------------------------------------ seeding

    @staticmethod
    def _digest(files: dict[str, bytes]) -> str:
        digest = hashlib.sha256()
        for path, data in sorted(files.items()):
            digest.update(path.encode() + b"\0" + hashlib.sha256(data).digest())
        return digest.hexdigest()

    def seed_builtins(self, source: Path = BUILTIN_SKILLS) -> list[str]:
        """Copy built-in skills into the repository. A built-in skill that nobody else has
        changed is refreshed when the project's copy changes; edited ones are left alone."""
        seeded = []
        if not source.is_dir():
            return seeded
        for directory in sorted(source.iterdir()):
            if not (directory / "SKILL.md").is_file():
                continue
            name = directory.name
            try:
                files = read_tree(directory)
                # History tracks edits through the dashboard. A digest also catches edits
                # made directly on disk since the last installation.
                marker = self.store.root / ".history" / name / "builtin.sha256"
                if not self.store.exists(name):
                    self.store.put(name, files, BUILTIN_AUTHOR, "built-in skill", "create")
                    seeded.append(name)
                else:
                    history = self.store.history(name)
                    if not history or any(r.author != BUILTIN_AUTHOR for r in history):
                        continue
                    current = self.store.files(name)
                    installed = marker.read_text() if marker.exists() else LEGACY_BUILTINS.get(name)
                    if current != files and installed != self._digest(current):
                        continue
                    if current != files:
                        self.store.put(name, files, BUILTIN_AUTHOR, "built-in skill updated")
                        seeded.append(name)
                fingerprint = self._digest(files)
                if not marker.exists() or marker.read_text() != fingerprint:
                    marker.write_text(fingerprint)
            except (SkillError, OSError) as exc:
                log.warning("built-in skill %s not seeded: %s", name, exc)
        return seeded

    # ------------------------------------------------------------------ effective skills

    def effective_for(self, state: GraphState, node_id: str) -> list[EffectiveSkill]:
        node = state.node(node_id)
        order: list[str] = []
        sources: dict[str, list[SkillSource]] = {}

        def add(names: list[str], source: SkillSource) -> None:
            for name in names:
                if name not in sources:
                    order.append(name)
                    sources[name] = []
                sources[name].append(source)

        add(node.skills, SkillSource(kind=node.kind, id=node.id, name=node.name))
        for group_id in state.ancestors(node_id):
            group = state.group(group_id)
            add(group.skills, SkillSource(kind="group", id=group.id, name=group.name))
        # Skill levels (PLAN.md 11.3): the project's, then every project's.
        if node.project:
            add(
                self.level_skills(project_scope(node.project)),
                SkillSource(kind="project", id=node.project, name=self._project_name(node.project)),
            )
        add(
            self.level_skills(SHARED_SCOPE),
            SkillSource(kind="shared", id="shared", name="every project"),
        )
        if isinstance(node, AgentNode):
            role = role_skills(node)
            if role:
                add(role[0], SkillSource(kind="role", id=node.options.role, name=role[1]))
            add(BASE_SKILLS, SkillSource(kind="network", id="network", name="every agent"))
        # One source per origin the user cannot change per agent: a base skill is "every
        # agent" only, a role skill the role only.
        for name in order:
            kinds = {src.kind for src in sources[name]}
            if "network" in kinds:
                sources[name] = [src for src in sources[name] if src.kind == "network"]
            elif "role" in kinds:
                sources[name] = [src for src in sources[name] if src.kind == "role"]
        result = []
        for name in order:
            try:
                description, missing = self.store.info(name).description, False
            except (SkillNotFound, SkillError):
                description, missing = "", True
            result.append(
                EffectiveSkill(
                    name=name, description=description, sources=sources[name], missing=missing
                )
            )
        return result

    # ------------------------------------------------------------------ levels

    def level_skills(self, scope: str) -> list[str]:
        row = self.services.store.query_one(
            "SELECT skills FROM skill_levels WHERE scope=?", [scope]
        )
        return list(json.loads(row["skills"])) if row else []

    def set_level_skills(self, scope: str, names: list[str]) -> list[str]:
        clean: list[str] = []
        for name in names:
            if not NAME_RE.match(name):
                raise SkillError(f"invalid skill name {name!r}")
            if name not in clean:
                clean.append(name)
        self.services.store.execute(
            "INSERT OR REPLACE INTO skill_levels (scope, skills) VALUES (?, ?)",
            [scope, json.dumps(clean)],
        )
        self.services.bus.publish("skill.levels", {"scope": scope, "skills": clean})
        return clean

    def drop_level(self, scope: str) -> None:
        self.services.store.execute("DELETE FROM skill_levels WHERE scope=?", [scope])

    def _project_name(self, project_id: str) -> str:
        try:
            return self.services.projects.get(project_id).name
        except Exception:  # noqa: BLE001 - a project being deleted
            return project_id

    def drop_inherited_duplicates(self) -> list[str]:
        """Remove from agents' own lists the base skills they get anyway; returns the ids
        changed. Run at startup to clean older data."""
        state = self.services.graph.load()
        fixes: dict[str, list[str]] = {}
        for node in state.nodes.values():
            if not isinstance(node, AgentNode) or not node.skills:
                continue
            kept = [n for n in node.skills if n not in BASE_SKILLS]
            if kept != node.skills:
                fixes[node.id] = kept
        for agent_id, kept in fixes.items():
            self.services.graph.update_agent(agent_id, skills=kept)
        return sorted(fixes)

    def effective(self, agent_id: str) -> list[EffectiveSkill]:
        return self.effective_for(self.services.graph.load(), agent_id)

    def usage(self, name: str) -> list[SkillUser]:
        """Agents, groups and presets that use a skill, directly or through inheritance."""
        state = self.services.graph.load()
        projects = self.services.projects.list()
        users: list[SkillUser] = []
        try:
            library = self.services.get("presets")
            presets = library.all()
            for project in projects:
                presets.extend(library.for_project(project.id).all())
        except LookupError:
            presets = []
        if name in self.level_skills(SHARED_SCOPE):
            users.append(SkillUser(kind="shared", id="shared", name="every project", direct=True))
        for project in projects:
            if name in self.level_skills(project_scope(project.id)):
                users.append(
                    SkillUser(kind="project", id=project.id, name=project.name, direct=True)
                )
        for preset in presets:
            if name in preset.skills:
                users.append(SkillUser(kind="preset", id=preset.id, name=preset.name, direct=True))
        for node in sorted(state.nodes.values(), key=lambda n: n.name):
            if name in node.skills:
                users.append(SkillUser(kind=node.kind, id=node.id, name=node.name, direct=True))
            elif isinstance(node, AgentNode) and any(
                e.name == name for e in self.effective_for(state, node.id)
            ):
                users.append(SkillUser(kind="agent", id=node.id, name=node.name, direct=False))
        return users

    # ------------------------------------------------------------------ publishing

    def _shared(self) -> SharedFolders | None:
        try:
            return self.services.get("shared")
        except LookupError:
            return None

    def publish(self) -> list[str]:
        """Mirror the repository into the shared folder; returns the names that changed."""
        shared = self._shared()
        if shared is None:
            return []
        changed: list[str] = []
        for folder in shared.all():
            changed += [n for n in folder.publish_all(self.store) if n not in changed]
        return changed

    def sync_agent(self, agent: AgentNode, state: GraphState | None = None) -> bool:
        """Point the agent's view in the shared folder at its effective skills.

        Nothing is written into the agent's own (agent-writable) directories: the skills are
        published once in the host-owned shared folder (PLAN.md 7.1).
        """
        shared = self._shared()
        if shared is None:
            return False
        state = state or self.services.graph.load()
        names = [e.name for e in self.effective_for(state, agent.id) if not e.missing]
        signature = tuple(names)
        if self._synced.get(agent.id) == signature:
            return False
        changed = shared.for_agent(agent).set_agent_skills(agent.id, names)
        self._synced[agent.id] = signature
        return changed

    async def sync(self, agent_id: str) -> bool:
        """Sync one agent (PLAN.md 11.1) and refresh its instructions if it is running."""
        agent = self.services.graph.get_agent(agent_id)
        changed = self.sync_agent(agent)
        await self._refresh_instructions(agent)
        return changed

    async def _refresh_instructions(self, agent: AgentNode) -> None:
        if not self.services.sessions.is_running(agent.id):
            return
        index = self.index_text(agent)
        if self._indexed.get(agent.id) == index:
            return
        try:
            await self.services.sessions.reinstall_instructions(agent.id)
        except Exception:
            log.exception("reinstalling instructions of %s failed", agent.id)

    async def sync_all(self) -> list[str]:
        """Publish the repository and sync every agent; returns the ids whose view changed."""
        published = self.publish()
        if published:
            self._synced.clear()
            self._indexed.clear()
        state = self.services.graph.load()
        changed = []
        for node in state.nodes.values():
            if not isinstance(node, AgentNode):
                continue
            try:
                if self.sync_agent(node, state):
                    changed.append(node.id)
                await self._refresh_instructions(node)
            except Exception:
                log.exception("skill sync of %s failed", node.id)
        if changed:
            self.services.bus.publish("skill.synced", {"agents": changed})
        return changed

    def schedule_sync(self) -> None:
        if self._pending and not self._pending.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._pending = loop.create_task(self._debounced_sync())

    async def _debounced_sync(self) -> None:
        await asyncio.sleep(self.debounce_s)
        await self.sync_all()

    async def wait_idle(self) -> None:
        """Wait for a scheduled sync (tests)."""
        while self._pending and not self._pending.done():
            await asyncio.gather(self._pending, return_exceptions=True)

    def forget(self, agent_id: str) -> None:
        self._synced.pop(agent_id, None)
        self._indexed.pop(agent_id, None)
        shared = self._shared()
        if shared is not None:
            for folder in shared.all():
                folder.drop_agent(agent_id)

    # ------------------------------------------------------------------ events

    def on_node_event(self, event: Event) -> None:
        data: Any = event.data or {}
        node_id = data.get("id")
        if not node_id:
            return
        if event.type == "node.deleted":
            self._node_keys.pop(node_id, None)
            self.forget(node_id)
            return
        key = (data.get("kind"), tuple(data.get("skills") or ()), data.get("parent"))
        if data.get("kind") == "agent":
            options = data.get("options") or {}
            role = (bool(options.get("manager")), bool(options.get("coordinator")))
            reach = "messages.scope" in (data.get("capabilities") or ())
            key += (bool(data.get("runtime_ref")), role, reach)
        if self._node_keys.get(node_id) == key:
            return
        known = node_id in self._node_keys
        self._node_keys[node_id] = key
        if known or key[1] or data.get("kind") == "group":
            self.schedule_sync()

    def on_skill_event(self, event: Event) -> None:
        if event.type != "skill.synced":
            self.schedule_sync()

    # ------------------------------------------------------------------ instructions

    def index_text(self, agent: AgentNode) -> str:
        effective = [e for e in self.effective(agent.id) if not e.missing]
        try:
            shared = self.services.runtimes.get(agent.runtime).agent_paths(agent).shared
        except Exception:
            shared = CONTAINER_PATH
        root = f"{shared.rstrip('/')}/skills"
        lines = [
            "## Skills",
            "",
            f"Skills are in the shared, read-only folder `{root}/` (one directory per skill).",
            "Before a task that a skill below describes, read that skill's `SKILL.md`",
            "completely and follow it. The host keeps the folder current: when a skill",
            "changes, its files there change too. You cannot edit them; agents allowed to",
            "change skills do it through `anet ctl skills.write`.",
            "",
        ]
        if not effective:
            lines.append("No skills are assigned to you yet.")
        for skill in effective:
            lines.append(f"- `{skill.name}`: {skill.description} (`{root}/{skill.name}/SKILL.md`)")
        return "\n".join(lines)

    async def instruction_provider(self, agent: AgentNode) -> str:
        try:
            self.publish()
            self.sync_agent(agent)
        except Exception:
            log.exception("skill sync of %s at start failed", agent.id)
        text = self.index_text(agent)
        self._indexed[agent.id] = text
        return text
