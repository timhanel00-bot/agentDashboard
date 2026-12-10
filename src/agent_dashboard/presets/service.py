"""The ``presets`` service: list presets and create agents from them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent_dashboard.domain.graph import AgentNode, AgentOptions, Position
from agent_dashboard.graph.core import GraphError, GraphState, NotFound
from agent_dashboard.presets.loader import Preset, PresetLibrary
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


class PresetService:
    def __init__(self, services: Services, library: PresetLibrary) -> None:
        self.services = services
        self.library = library

    def all(self) -> list[Preset]:
        return self.library.all()

    def get(self, preset_id: str) -> Preset:
        preset = self.library.get(preset_id)
        if preset is None:
            raise NotFound(f"unknown preset {preset_id!r}")
        return preset

    def find(self, preset_id: str | None) -> Preset | None:
        return self.library.get(preset_id) if preset_id else None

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
        cli = (
            self.services.settings.agent_defaults(project, runtime_name)
            if preset.default_cli
            else preset.model_dump(include={"agent_cli", "model", "effort"})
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
            unrestricted=self.services.settings.for_project(project).unrestricted,
            options=AgentOptions(
                wake_interval_s=preset.wake_interval_s,
                wake_prompt=preset.wake_prompt,
                coordinator=preset.coordinator,
                manager=preset.manager,
            ),
            capabilities=list(preset.capabilities),
            # Preset skills stay on the preset (effective skills include them); the agent's own
            # list starts empty so the inspector can show where each skill comes from.
            skills=[],
        )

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
        preset = self.get(preset_id)

        def apply(state: GraphState) -> AgentNode:
            if parent is not None:
                group = state.group(parent)
                if project and group.project != project:
                    raise GraphError("that group belongs to another project")
            agent = self.build_agent(
                preset,
                state,
                name=name,
                parent=parent,
                position=position,
                runtime=runtime,
                runtime_options=runtime_options,
                project=project or "",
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
