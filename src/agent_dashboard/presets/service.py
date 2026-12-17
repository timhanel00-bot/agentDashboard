"""The ``presets`` service: list and save presets and create agents from them."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_dashboard.domain.graph import AgentNode, AgentOptions, Position
from agent_dashboard.graph.core import GraphError, GraphState, NotFound
from agent_dashboard.presets import writer
from agent_dashboard.presets.loader import Preset, PresetLibrary
from agent_dashboard.presets.logo import BadLogo, LogoKind, logo_file, logo_kind, read_logo
from agent_dashboard.presets.writer import PresetWrite
from agent_dashboard.settings import inherit
from agent_dashboard.store import new_id

if TYPE_CHECKING:
    from agent_dashboard.services import Services

ORCHESTRATOR = "orchestrator"


def unique_name(state: GraphState, base: str, project: str | None = None) -> str:
    taken = {n.name for n in state.nodes.values() if project is None or n.project == project}
    if base not in taken:
        return base
    n = 2
    while f"{base} {n}" in taken:
        n += 1
    return f"{base} {n}"


def starting_skills(preset: Preset) -> list[str]:
    """What the preset puts into the agent's own list; base skills every agent has anyway."""
    from agent_dashboard.skills.service import BASE_SKILLS  # noqa: PLC0415

    return [name for name in preset.skills if name not in BASE_SKILLS]


class PresetService:
    """A preset holds starting values. They are copied into the new agent, and nothing looks
    the preset up for that agent again, so any agent can be changed into any other (PLAN.md
    6.2)."""

    def __init__(self, services: Services, library: PresetLibrary) -> None:
        self.services = services
        self.library = library

    def for_project(self, project: str | None) -> PresetService:
        """No project selects the shared library, including the built-ins."""
        if project is None:
            return self
        self.services.projects.get(project)
        root = self.services.config.project_dir(project) / "presets"
        return PresetService(self.services, PresetLibrary(root, project=project))

    def all(self) -> list[Preset]:
        return self.library.all()

    def get(self, preset_id: str) -> Preset:
        preset = self.library.get(preset_id)
        if preset is None:
            raise NotFound(f"unknown preset {preset_id!r}")
        return preset

    def find(self, preset_id: str | None, project: str | None = None) -> Preset | None:
        """Resolve an agent's preset only within its own project or General."""
        if not preset_id:
            return None
        if ":" in preset_id:
            if not project or not preset_id.startswith(f"{project}:"):
                return None
            return self.for_project(project).library.get(preset_id)
        return self.library.get(preset_id)

    # ------------------------------------------------------------------ user presets

    def create(self, body: PresetWrite) -> Preset:
        logo = self._check(body)
        # An id that agents of a deleted preset still carry would give them the new look.
        nodes = self.services.graph.load().nodes.values()
        prefix = self.library.prefix
        used = {
            node.preset.removeprefix(prefix)
            for node in nodes
            if isinstance(node, AgentNode) and node.preset and node.preset.startswith(prefix)
        }
        preset_id = writer.free_id(body.name, self.library.ids() | used)
        writer.create(self.library.user_dir, preset_id, body, logo)
        return self._changed(prefix + preset_id)

    def update(self, preset_id: str, body: PresetWrite) -> Preset:
        """Change a user preset, or save the user's own version of a built-in one, which takes
        its place until it is deleted."""
        preset, logo = self.get(preset_id), self._check(body)
        if preset.source == "user":
            writer.update(self.library.directory(preset), body, logo)
        else:
            kept = logo_file(self.library.directory(preset))
            if kept is not None and "logo" not in body.model_fields_set:
                data = kept.read_bytes()
                logo = logo_kind(data), data
            writer.create(self.library.user_dir, preset_id, body, logo)
        return self._changed(preset_id)

    def order(self) -> list[str]:
        return self.library.order()

    def set_order(self, order: list[str]) -> list[str]:
        """Presets the list leaves out (made meanwhile) come last."""
        known = set(self.library.order())
        if len(set(order)) != len(order):
            raise GraphError("the order names an entry twice")
        writer.save_order(self.library.user_dir, [entry for entry in order if entry in known])
        self.services.bus.publish("preset.ordered", {})
        return self.library.order()

    def delete(self, preset_id: str) -> None:
        """Agents made from it keep everything: they hold their own copy of its values."""
        writer.delete(self._user_directory(preset_id))
        self.services.bus.publish("preset.deleted", {"id": preset_id})

    def logo(self, preset_id: str) -> tuple[bytes, str]:
        """``(content, media type)`` of the preset's logo."""
        path = logo_file(self.library.directory(self.get(preset_id)))
        if path is None:
            raise NotFound(f"preset {preset_id!r} has no logo")
        try:
            return read_logo(path)
        except (BadLogo, OSError) as exc:
            raise NotFound(f"preset {preset_id!r} has no usable logo: {exc}") from None

    def _user_directory(self, preset_id: str) -> Path:
        preset = self.get(preset_id)
        if preset.source != "user":
            raise GraphError(f"{preset.name} is a built-in preset and cannot be deleted")
        return self.library.directory(preset)

    def _check(self, body: PresetWrite) -> tuple[LogoKind, bytes] | None:
        """Refuse what the dashboard does not know; returns the decoded logo."""
        unknown = sorted(set(body.skills) - set(self.services.get("skills").store.names()))
        if unknown:
            raise GraphError(f"unknown skills: {', '.join(unknown)}")
        if body.runtime is not None:
            self.services.runtimes.get(body.runtime)  # unknown runtime -> 400
        if body.logo is None:
            return None
        try:
            data = base64.b64decode(body.logo, validate=True)
            return logo_kind(data), data
        except BadLogo as exc:
            raise GraphError(str(exc)) from None
        except ValueError:
            raise GraphError("the logo is not valid base64") from None

    def _changed(self, preset_id: str) -> Preset:
        preset = self.get(preset_id)
        self.services.bus.publish("preset.saved", {"id": preset_id})
        return preset

    # ------------------------------------------------------------------ agents

    def build_agent(
        self,
        preset: Preset,
        state: GraphState,
        *,
        name: str | None = None,
        parent: str | None = None,
        position: Position | None = None,
        runtime: str | None = None,
        runtime_options: dict[str, Any] | None = None,
        project: str = "",
    ) -> AgentNode:
        if parent is not None and not project:
            project = state.group(parent).project
        project = self.services.projects.resolve(project or None)
        runtime_name = runtime or preset.runtime or self.services.projects.runtime_for(project)
        self.services.runtimes.get(runtime_name)  # unknown runtime -> 400
        settings = self.services.settings.for_project(project)
        want = inherit.inherited(state, parent, runtime_name, settings)
        cli = {
            **(
                {k: want[k] for k in inherit.MODEL}
                if preset.default_cli
                else preset.model_dump(include=set(inherit.MODEL))
            ),
            "thinking": want["thinking"] if preset.default_thinking else preset.thinking,
        }
        cli["effort"] = inherit.effort_of(
            inherit.catalogue(self.services), cli["agent_cli"], cli["model"], cli["thinking"]
        )
        return AgentNode(
            id=new_id(),
            name=unique_name(state, name or preset.name, project),
            project=project,
            parent=parent,
            position=position or Position(),
            preset=preset.id,
            role_instructions=preset.instructions.strip(),
            runtime=runtime_name,
            runtime_options={**preset.runtime_options, **(runtime_options or {})},
            **cli,
            model_inherited=preset.default_cli,
            thinking_inherited=preset.default_thinking,
            unrestricted=settings.unrestricted,
            options=AgentOptions(
                wake_interval_s=preset.wake_interval_s,
                wake_prompt=preset.wake_prompt,
                wake_for_bridges=preset.wake_for_bridges,
                coordinator=preset.coordinator,
                manager=preset.manager,
                rank=preset.rank,
                spawns=preset.spawns,
                plan_mode=preset.plan_mode,
            ),
            capabilities=list(preset.capabilities),
            skills=starting_skills(preset),
        )

    def settle(self, project: str | None = None) -> list[str]:
        """Copy skills, rank and spawn limit of the preset into agents stored while these were
        still read from the preset; returns their ids. Once per agent (``preset_applied``), at
        startup and after a backup was restored."""

        def pending(state: GraphState) -> list[AgentNode]:
            return [
                node
                for node in state.nodes.values()
                if isinstance(node, AgentNode)
                and not node.preset_applied
                and project in (None, node.project)
            ]

        if not pending(self.services.graph.load()):
            return []

        def apply(state: GraphState) -> list[str]:
            nodes = pending(state)
            for node in nodes:
                preset = self.find(node.preset, node.project)
                if preset is not None:
                    node.skills = list(dict.fromkeys([*node.skills, *starting_skills(preset)]))
                    node.options.rank = preset.rank
                    node.options.spawns = preset.spawns
                node.preset_applied = True
            return [node.id for node in nodes]

        return self.services.graph.mutate(apply)

    def instantiate(
        self,
        preset_id: str,
        *,
        name: str | None = None,
        parent: str | None = None,
        position: Position | None = None,
        runtime: str | None = None,
        runtime_options: dict[str, Any] | None = None,
        project: str | None = None,
    ) -> AgentNode:
        def apply(state: GraphState) -> AgentNode:
            target = project
            if parent is not None:
                group = state.group(parent)
                if project and group.project != project:
                    raise GraphError("that group belongs to another project")
                target = group.project
            target = self.services.projects.resolve(target)
            preset = self.find(preset_id, target)
            if preset is None:
                raise NotFound(f"unknown preset {preset_id!r}")
            agent = self.build_agent(
                preset,
                state,
                name=name,
                parent=parent,
                position=position,
                runtime=runtime,
                runtime_options=runtime_options,
                project=target,
            )
            state.add_node(agent)
            return agent.model_copy(deep=True)

        return self.services.graph.mutate(apply)

    def ensure_orchestrator(self, project: str | None = None) -> AgentNode | None:
        """Create the orchestrator at the centre when the project (default: the first) has
        no nodes."""
        preset = self.library.get(ORCHESTRATOR)
        if preset is None:
            raise GraphError("the orchestrator preset is missing")
        project_id = self.services.projects.resolve(project)

        def apply(state: GraphState) -> AgentNode | None:
            if any(n.project == project_id for n in state.nodes.values()):
                return None
            agent = self.build_agent(preset, state, position=Position(x=0, y=0), project=project_id)
            state.add_node(agent)
            return agent.model_copy(deep=True)

        return self.services.graph.mutate(apply)
