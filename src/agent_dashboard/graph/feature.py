"""Graph REST API (PLAN.md section 8, Graph)."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter

from agent_dashboard.domain.graph import (
    AgentNode,
    AnyNode,
    Channel,
    Edge,
    GroupNode,
    Network,
    Node,
    Port,
    Position,
)
from agent_dashboard.domain.thinking import level_of
from agent_dashboard.graph.core import GraphError, GraphState, apply_channel_options
from agent_dashboard.graph.schemas import (
    AgentCreate,
    ChannelMerge,
    ChannelPatch,
    EdgeCreate,
    MoveRequest,
    NodeCreate,
    NodePatch,
    PasteRequest,
    PasteResult,
    Removed,
    StackRequest,
    StackResult,
)
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.settings import inherit
from agent_dashboard.store import new_id

router = APIRouter(tags=["graph"])

AGENT_ONLY = {
    "preset",
    "role_instructions",
    "runtime",
    "runtime_options",
    "model_inherited",
    "unrestricted",
    "options",
    "capabilities",
}


async def _move[T](
    services: Services, change: Callable[[GraphState], T], close_bridges: bool = False
) -> T:
    """Apply a change that gives nodes another place. 409 with ``needs_confirm`` when it would
    close bridges that are not offered there, unless the user agreed."""
    bridge = services.extras.get("bridge")
    if bridge is not None and not close_bridges:
        bridge.check_graph_change(change)
    result = services.graph.mutate(change)
    if bridge is not None:
        await bridge.reconcile()
    return result


@router.get("/api/network", response_model=Network)
async def get_network(services: ServicesDep, project: str | None = None) -> Network:
    """The network of one project (default: the first). Cross-project channels that reach
    into it list their other end under ``foreign``."""
    project_id = services.projects.resolve(project)
    network = services.graph.network(project_id, services.projects.names())
    messaging = services.extras.get("messaging")
    if messaging is not None:
        network.traffic = messaging.traffic.counts(project_id)
    return network


@router.get("/api/nodes/{node_id}", response_model=Node)
async def get_node(node_id: str, services: ServicesDep) -> AnyNode:
    return services.graph.get_node(node_id)


@router.post("/api/nodes", response_model=Node, status_code=201)
async def create_node(body: NodeCreate, services: ServicesDep) -> AnyNode:
    fields = body.model_dump()
    bundles = fields.pop("bundles", None) or []
    bridges = fields.pop("bridges", None)
    if body.parent is not None:
        parent = services.graph.get_node(body.parent)
        if body.project and parent.project != body.project:
            raise GraphError("that group belongs to another project")
        fields["project"] = parent.project
    else:
        fields["project"] = services.projects.resolve(body.project)
    if isinstance(body, AgentCreate):
        if "unrestricted" not in body.model_fields_set:
            fields["unrestricted"] = services.settings.for_project(fields["project"]).unrestricted
        fields["runtime"] = (
            "terok"
            if body.agent_cli == "claude-api"
            else body.runtime or services.projects.runtime_for(fields["project"])
        )
        services.runtimes.get(fields["runtime"])  # 400 if unknown
        given = body.model_fields_set
        effort = fields.pop("effort", None)
        if "thinking" not in given and effort is not None:
            fields["thinking"] = level_of(effort)  # an older client's effort
        if fields["model_inherited"] is None:
            fields["model_inherited"] = not given & {"agent_cli", "model"}
        if fields["thinking_inherited"] is None:
            fields["thinking_inherited"] = not given & {"thinking", "effort"}
        node: AnyNode = AgentNode(id=new_id(), **fields)
    else:
        if not fields.get("agent_cli"):
            fields["agent_cli"] = fields["model"] = None
        node = GroupNode(id=new_id(), **fields)
    settings = services.settings.for_project(fields["project"])
    found = inherit.catalogue(services)

    def add(state: GraphState) -> AnyNode:
        if isinstance(node, AgentNode):
            for key, value in inherit.resolve(state, node, settings, found).items():
                setattr(node, key, value)
        return state.add_node(node)

    created = services.graph.mutate(add)
    bridge = services.extras.get("bridge")
    if bridge is not None and bridges is not None:
        bridge.set_task_offers(created.id, bridges)
    if bundles:
        # File bundles ticked in the create dialog (PLAN.md 11.7), shared at task level.
        await services.get("sharing").apply_bundles_to_agent(created.id, bundles)
    return created


@router.patch("/api/nodes/{node_id}", response_model=Node)
async def patch_node(node_id: str, body: NodePatch, services: ServicesDep) -> AnyNode:
    changes = body.model_dump(exclude_unset=True)
    if "runtime" in changes:
        services.runtimes.get(changes["runtime"])
        if services.sessions.is_running(node_id):
            raise GraphError("stop the agent before changing its runtime")
        current = services.graph.get_node(node_id)
        if (
            isinstance(current, AgentNode)
            and current.runtime_ref
            and changes["runtime"] != current.runtime
        ):
            # The task belongs to the old runtime: the new one would never create its own, and
            # the old one would leak. A new agent is the way to move to another runtime.
            raise GraphError(
                f"this agent already has a {current.runtime} task ({current.runtime_ref}); its "
                "runtime cannot change any more. Create a new agent for another runtime."
            )

    def apply(state: GraphState) -> AnyNode:
        node = state.node(node_id)
        if isinstance(node, GroupNode) and AGENT_ONLY & changes.keys():
            raise GraphError(f"not a group field: {sorted(AGENT_ONLY & changes.keys())}")
        given = dict(changes)
        if isinstance(node, AgentNode):
            provider = given.get("agent_cli") or node.agent_cli
            runtime = given.get("runtime") or node.runtime
            if provider == "claude-api" and runtime != "terok":
                raise GraphError("Claude API requires the Terok runtime")
            if "effort" in given and "thinking" not in given:
                # An older client's effort: on the scale it is the thinking level; else (Codex
                # ``ultra``) the agent keeps that stage as its own.
                level = level_of(given["effort"])
                if level or given["effort"] is None:
                    given["thinking"] = level
                    del given["effort"]
                else:
                    node.thinking = None
            else:
                given.pop("effort", None)  # derived from the thinking level
            # Set by hand: its own from now on.
            if given.keys() & {"agent_cli", "model"} and "model_inherited" not in given:
                node.model_inherited = False
            if given.keys() & {"thinking", "effort"} and "thinking_inherited" not in given:
                node.thinking_inherited = False
        else:
            given.pop("effort", None)
            if "agent_cli" in given and not given["agent_cli"]:
                node.agent_cli = node.model = None  # inherits from above again
                given.pop("agent_cli")
                given.pop("model", None)
        for key, value in given.items():
            if value is None and key not in ("preset", "model", "effort", "thinking"):
                continue
            setattr(node, key, value if key in ("thinking", "effort") else getattr(body, key))
        return node.model_copy(deep=True)

    node = services.graph.mutate(apply)
    watched = {*inherit.FIELDS, "model_inherited", "thinking_inherited", "runtime"}
    if changes.keys() & watched:
        if node.id in inherit.reapply(services, node.project):
            node = services.graph.get_node(node_id)
    if "skills" in changes and isinstance(node, AgentNode):
        skills = services.extras.get("skills")
        if skills is not None and node.id in skills.drop_inherited_duplicates():
            node = services.graph.get_node(node_id)  # a base skill is never "own"
    return node


@router.delete("/api/nodes/{node_id}", response_model=Removed)
async def delete_node(node_id: str, services: ServicesDep) -> Removed:
    state = services.graph.load()
    state.node(node_id)
    for agent_id in [node_id, *state.descendants(node_id)]:
        if isinstance(state.nodes[agent_id], AgentNode):
            await services.sessions.dispose_agent(agent_id)
    return Removed(removed=services.graph.mutate(lambda s: s.remove_node(node_id)))


@router.post("/api/nodes/{node_id}/stack", response_model=StackResult)
async def stack_node(node_id: str, body: StackRequest, services: ServicesDep) -> StackResult:
    group = await _move(
        services, lambda s: s.stack(node_id, body.target, body.group_name), body.close_bridges
    )
    inherit.reapply(services, services.graph.get_node(group).project)
    return StackResult(group=group)


@router.post("/api/nodes/{node_id}/move", response_model=Node)
async def move_node(node_id: str, body: MoveRequest, services: ServicesDep) -> AnyNode:
    def apply(state: GraphState) -> AnyNode:
        state.move(node_id, body.parent, body.position)
        return state.node(node_id).model_copy(deep=True)

    node = await _move(services, apply, body.close_bridges)
    if inherit.reapply(services, node.project):
        node = services.graph.get_node(node_id)  # its agents take the new place's setting
    return node


# A copy pasted without a pointer position lands this far from its original.
PASTE_OFFSET = 40


def _paste_positions(
    state: GraphState, roots: list[str], position: Position | None, offset: float
) -> dict[str, Position]:
    """Where each root goes: the group's top-left at ``position`` with the relative positions
    kept, else each root ``offset`` away from where it is."""
    stored = {r: state.node(r).position for r in roots}
    if position is None:
        return {r: Position(x=p.x + offset, y=p.y + offset) for r, p in stored.items()}
    left = min(p.x for p in stored.values())
    top = min(p.y for p in stored.values())
    return {
        r: Position(x=position.x + p.x - left, y=position.y + p.y - top) for r, p in stored.items()
    }


@router.post("/api/nodes/paste", response_model=PasteResult)
async def paste_nodes(body: PasteRequest, services: ServicesDep) -> PasteResult:
    """Paste copied or cut nodes (PLAN.md 11.12) in one transaction: copies are new agents
    and groups with the originals' configuration, a cut moves the originals."""
    if body.parent is not None:
        target = services.graph.get_node(body.parent)
        if body.project and target.project != body.project:
            raise GraphError("that group belongs to another project")
        project = target.project
    else:
        project = services.projects.resolve(body.project)

    if body.mode == "cut":

        def move(state: GraphState) -> list[AnyNode]:
            roots = state.top_nodes(body.nodes)
            if any(state.node(r).project != project for r in roots):
                raise GraphError(
                    "a cut can only be pasted in the project it was cut from; copy instead"
                )
            places = _paste_positions(state, roots, body.position, 0)
            for root in roots:
                state.move(root, body.parent, places[root] if body.position else None)
            return [state.node(r).model_copy(deep=True) for r in roots]

        moved = await _move(services, move, body.close_bridges)
        inherit.reapply(services, project)
        return PasteResult(nodes=moved)

    state = services.graph.load()
    roots = state.top_nodes(body.nodes)
    sources = {state.node(r).project for r in roots}
    if len(sources) > 1:
        raise GraphError("the copied nodes belong to different projects")
    same_project = sources == {project}
    project_runtime = services.projects.runtime_for(project)

    def agent_fields(src: AgentNode) -> dict:
        """Within its project a copy keeps the runtime; elsewhere it takes the project's."""
        runtime = src.runtime if same_project else project_runtime
        services.runtimes.get(runtime)  # 400 if unknown
        if runtime == src.runtime:
            return {}
        return {"runtime": runtime, "runtime_options": {}}

    copies: dict[str, str] = {}

    def copy(state: GraphState) -> list[AnyNode]:
        roots = state.top_nodes(body.nodes)
        places = _paste_positions(state, roots, body.position, PASTE_OFFSET)
        new = state.copy_nodes(roots, body.parent, project, places, agent_fields, copies)
        return [state.node(r).model_copy(deep=True) for r in new]

    created = services.graph.mutate(copy)
    inherit.reapply(services, project)  # copies elsewhere take what they find there
    bridge = services.extras.get("bridge")
    if bridge is not None:
        bridge.copy_offers(copies)
    # The node's setup (PLAN.md 11.19): its setup files and its shares come along.
    if (embeds := services.extras.get("embeds")) is not None:
        await embeds.copy_setup(copies)
    if (sharing := services.extras.get("sharing")) is not None:
        await sharing.copy_shares(copies)
    return PasteResult(nodes=created)


@router.post("/api/edges", response_model=Edge, status_code=201)
async def create_edge(body: EdgeCreate, services: ServicesDep) -> Edge:
    subagents = services.extras.get("subagents")  # WP-H: subagents are never channel ends
    ends = (getattr(body.a, "node", None), getattr(body.b, "node", None))
    if subagents is not None and any(subagents.is_subagent(end) for end in ends):
        raise GraphError("a subagent cannot be the end of a channel; connect its parent agent")
    return services.graph.mutate(
        lambda s: s.add_edge(body.scope, body.a, body.b, body.channel, body.name, body.kind)
    )


@router.delete("/api/edges/{edge_id}", status_code=204)
async def delete_edge(edge_id: str, services: ServicesDep) -> None:
    services.graph.mutate(lambda s: s.remove_edge(edge_id))


@router.post("/api/channels/{channel_id}/merge", response_model=Channel)
async def merge_channel(channel_id: str, body: ChannelMerge, services: ServicesDep) -> Channel:
    """Join two ports of a group: ``body.channel`` merges into ``channel_id`` (its edges, ports
    and message history), so one channel and one port remain."""
    merged = services.graph.mutate(lambda s: s.merge_channels(channel_id, body.channel))
    with services.store.tx():
        services.store.execute(
            "UPDATE messages SET channel=?, data=json_set(data, '$.channel', ?) WHERE channel=?",
            [channel_id, channel_id, body.channel],
        )
    return merged


@router.patch("/api/channels/{channel_id}", response_model=Channel)
async def patch_channel(channel_id: str, body: ChannelPatch, services: ServicesDep) -> Channel:
    def apply(state: GraphState) -> Channel:
        channel = state.channel(channel_id)
        if body.name is not None:
            channel.name = body.name
        if body.open is not None:
            channel.set_paused(not body.open)
        if body.options is not None:
            apply_channel_options(state, channel, body.options.model_dump(exclude_none=True))
        if body.flip:
            state.flip(channel_id)
        return channel.model_copy(deep=True)

    return services.graph.mutate(apply)


@router.get("/api/groups/{group_id}/ports", response_model=list[Port])
async def group_ports(group_id: str, services: ServicesDep) -> list[Port]:
    return services.graph.load().ports(group_id)


@router.get("/api/channels/{channel_id}/members", response_model=list[str])
async def channel_members(channel_id: str, services: ServicesDep) -> list[str]:
    return sorted(services.graph.resolve_members(channel_id))
