"""Control operations behind ``anet ctl`` (PLAN.md 6.1, 11.1 and 11.6).

Each operation has a name ``<area>.<verb>``, the capability it needs (None for ``control.list``),
a strict pydantic model for its arguments and an async handler. Arguments come from agents and
are untrusted: models forbid unknown fields and do not coerce types.

Authority rules, enforced here and in the control service:

* The capabilities an agent can use are ``effective_capabilities``: a manager also holds the
  manager capabilities, a coordinator never uses the ones that change something.
* An agent never grants what it does not hold: ``agents.configure`` may only add capabilities
  the caller can use, and ``tasks.spawn`` refuses presets that carry more. An orchestrator (a
  manager at level 0) is exempt: it may hand out, and target agents holding, any capability
  but the options and the user-granted ones (``bridges.*``), which only the user switches on
  (``may_hand_out``).
  The same holds for the roles: only a coordinator or manager may switch the coordinator
  option on, and only a manager may make a manager, and then only below its own level (so
  never at level 0).
* Every operation that targets a node (``tasks.start|stop|delegate``, ``agents.configure``,
  ``agents.delete``, ``groups.create`` members, ``channels.connect|disconnect|configure``, the
  ``tasks.spawn`` parent) is bounded by the caller's scope, and never targets the caller, a
  node holding more than the caller (capabilities, a higher role, unrestricted), or a manager
  at the caller's level or above (``check_target``).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from agent_dashboard.capabilities.registry import (
    CAPABILITIES,
    OPTION_OF,
    USER_GRANTED,
    ControlDenied,
    ControlError,
    effective_capabilities,
    is_orchestrator,
    may_hand_out,
)
from agent_dashboard.domain.graph import (
    ROLE_RANK,
    AgentNode,
    AutocompactOptions,
    GroupNode,
    Position,
)
from agent_dashboard.domain.ranks import RANKS, rank
from agent_dashboard.graph.core import GraphState
from agent_dashboard.runtime import RuntimeFailure
from agent_dashboard.skills.store import SOFT_LIMIT_WORDS
from agent_dashboard.store import new_id

if TYPE_CHECKING:
    from agent_dashboard.services import Services

MAX_AGENTS = 64

log = logging.getLogger(__name__)

# Starts that outlive the control request that asked for them (a first terok start can take
# longer than the 120 s an agent waits for a reply). Held here so they are not collected.
_background: set[asyncio.Task] = set()
TEXT_LIMIT = 4000


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


@dataclass
class Call:
    services: Services
    caller: AgentNode

    def state(self) -> GraphState:
        """The caller's project (PLAN.md 11.3): control operations never see or reach nodes
        of another project, whatever the capability."""
        return self.services.graph.load().view(self.caller.project)

    def service(self, name: str) -> Any:
        try:
            return self.services.get(name)
        except LookupError:
            raise ControlError(f"the {name} service is not available on this host") from None


Handler = Callable[[Call, Any], Awaitable[dict[str, Any]]]


@dataclass
class Operation:
    name: str
    capability: str | None
    summary: str
    args: type[Args]
    handler: Handler
    # For an operation without a capability that still not everyone may use (checked inside
    # the handler): who it is for, so control.list and the instructions offer it only there.
    available: Callable[[AgentNode], bool] | None = None

    def usable_by(self, agent: AgentNode, held: set[str]) -> bool:
        if self.capability is not None:
            return self.capability in held
        return self.available is None or self.available(agent)

    def usage(self, agent: AgentNode | None = None) -> dict[str, Any]:
        fields = {}
        for field_name, field in self.args.model_fields.items():
            if field_name == "target_project" and agent and not agent.options.cross_project:
                continue
            annotation = getattr(field.annotation, "__name__", None) or str(field.annotation)
            fields[field_name] = {
                "type": annotation.replace("typing.", ""),
                "required": field.is_required(),
                "description": field.description or "",
            }
        return {
            "operation": self.name,
            "capability": self.capability,
            "summary": self.summary,
            "args": fields,
        }


OPERATIONS: dict[str, Operation] = {}


def operation(
    name: str,
    capability: str | None,
    summary: str,
    args: type[Args],
    available: Callable[[AgentNode], bool] | None = None,
):
    def wrap(fn: Handler) -> Handler:
        OPERATIONS[name] = Operation(name, capability, summary, args, fn, available)
        return fn

    return wrap


# ---------------------------------------------------------------------- helpers


def find_node(state: GraphState, ref: str, what: str = "node"):
    """Resolve a node by id, or by exact name when that name is unique."""
    if ref in state.nodes:
        return state.nodes[ref]
    matches = [n for n in state.nodes.values() if n.name == ref]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        ids = ", ".join(n.id for n in matches)
        raise ControlError(f"{what} name {ref!r} is ambiguous; use one of the ids: {ids}")
    raise ControlError(f"no {what} {ref!r}; run `anet ctl network.read` to see the network")


def find_agent(state: GraphState, ref: str) -> AgentNode:
    node = find_node(state, ref, "agent")
    if not isinstance(node, AgentNode):
        raise ControlError(f"{ref!r} is a group, not an agent")
    return node


def clip(text: Any, limit: int = TEXT_LIMIT) -> Any:
    if isinstance(text, str) and len(text) > limit:
        return text[:limit] + f"... [{len(text) - limit} more characters]"
    return text


def agent_summary(agent: AgentNode, state: GraphState) -> dict[str, Any]:
    return {
        "id": agent.id,
        "kind": "agent",
        "name": agent.name,
        "parent": agent.parent,
        "preset": agent.preset,
        "state": agent.state,
        "runtime": agent.runtime,
        "level": state.level(agent.id),
        "role": agent.options.role,
        "capabilities": sorted(effective_capabilities(agent)),
        "skills": list(agent.skills),
        "wake_interval_s": agent.options.wake_interval_s,
        "channels": state.channels_of(agent.id),
    }


def check_target(call: Call, state: GraphState, node: Any, action: str) -> None:
    """PLAN.md 11.6: an operation that targets a node is bounded by the caller's scope.

    The target must be in the caller's scope (its siblings and everything inside sibling
    groups), must not be the caller, and must not hold more than the caller: no capability the
    caller cannot use, no higher role (plain < coordinator < manager), no ``unrestricted`` the
    caller lacks. A manager at the caller's own level (or above) is never a target: managers
    manage what is below them, not each other. For a group, every agent inside it counts.
    Otherwise steering a more capable agent (rewriting its instructions, queueing prompts into
    it) would bypass the rule that an agent never grants what it does not hold.
    """
    caller = call.caller
    if node.id == caller.id:
        raise ControlDenied(f"{action} cannot be used on yourself")
    if node.id not in state.scope(caller.id):
        raise ControlDenied(
            f"{node.name} is outside your scope: you may only {action} your siblings and nodes "
            "inside sibling groups"
        )
    held = effective_capabilities(caller)
    level = state.level(caller.id)
    agents = [node] if isinstance(node, AgentNode) else []
    if isinstance(node, GroupNode):
        agents = [state.nodes[a] for a in state.descendant_agents(node.id)]
    for agent in agents:
        if agent.id == caller.id:
            raise ControlDenied(f"{node.name} contains you; {action} cannot be used on yourself")
        role = agent.options.role
        if ROLE_RANK[role] > ROLE_RANK[caller.options.role]:
            raise ControlDenied(
                f"{agent.name} is a {role}, which you are not; you may not {action} it"
            )
        if agent.options.manager and state.level(agent.id) <= level:
            raise ControlDenied(
                f"{agent.name} is a manager at your own level; managers do not {action} each "
                "other. Message it instead, or ask the user."
            )
        extra = sorted(effective_capabilities(agent) - held)
        if extra and not is_orchestrator(caller):
            raise ControlDenied(
                f"{agent.name} holds capabilities you do not hold ({', '.join(extra)}); you "
                f"may not {action} an agent whose capabilities exceed yours"
            )
        if agent.options.cross_project and not caller.options.cross_project:
            raise ControlDenied(
                f"{agent.name} reaches other projects and you do not; you may not {action} it"
            )
        if agent.unrestricted and not caller.unrestricted:
            raise ControlDenied(
                f"{agent.name} runs unrestricted and you do not; you may not {action} it"
            )


def check_roles(
    call: Call, state: GraphState, coordinator: bool, manager: bool, level: int, what: str
) -> None:
    """Refuse handing out a role the caller may not give (PLAN.md 11.6).

    ``level`` is the hierarchy level of the agent that would get the role.
    """
    caller = call.caller
    if coordinator and caller.options.role == "plain":
        raise ControlDenied(
            f"{what} would make a coordinator, which you are not; only a coordinator, a manager "
            "or the user may do that"
        )
    if manager:
        if not caller.options.manager:
            raise ControlDenied(
                f"{what} would make a manager; only a manager or the user may do that"
            )
        own = state.level(caller.id)
        if level <= own:
            raise ControlDenied(
                f"{what} would make a manager at level {level}; you are a manager at level "
                f"{own} and may make managers only below your level, inside a group in your "
                "scope." + (" Only the user creates a manager at level 0." if level == 0 else "")
            )


def channel_name(state: GraphState, channel_id: str) -> str:
    channel = state.channels.get(channel_id)
    return channel.name if channel else channel_id


async def resolve(value: Any) -> Any:
    """Await ``value`` if a service returned an awaitable (sync and async services both work)."""
    return await value if inspect.isawaitable(value) else value


def dump(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [dump(v) for v in value]
    return value


# ---------------------------------------------------------------------- control


class NoArgs(Args):
    pass


@operation(
    "control.list", None, "List the control operations you may call, with arguments.", NoArgs
)
async def control_list(call: Call, args: NoArgs) -> dict[str, Any]:
    held = effective_capabilities(call.caller)
    allowed = [
        op.usage(call.caller) for op in OPERATIONS.values() if op.usable_by(call.caller, held)
    ]
    return {
        "role": call.caller.options.role,
        "capabilities": sorted(held),
        "operations": allowed,
    }


# ---------------------------------------------------------------------- network.read


@operation(
    "network.read",
    "network.read",
    "Nodes, groups, channels with their members, agent states and open attention items.",
    NoArgs,
)
async def network_read(call: Call, args: NoArgs) -> dict[str, Any]:
    state = call.state()
    nodes = []
    for node in sorted(state.nodes.values(), key=lambda n: (state.level(n.id), n.name)):
        if isinstance(node, AgentNode):
            nodes.append(agent_summary(node, state))
        else:
            nodes.append(
                {
                    "id": node.id,
                    "kind": "group",
                    "name": node.name,
                    "parent": node.parent,
                    "skills": list(node.skills),
                    "members": [c.id for c in state.children(node.id)],
                }
            )
    channels = [
        {
            "id": ch.id,
            "name": ch.name,
            "kind": ch.kind,
            "open": ch.open,
            "options": dump(ch.options),
            "members": sorted(state.resolve_members(ch.id)),
        }
        for ch in state.channels.values()
    ]
    edges = [
        {"id": e.id, "channel": e.channel, "scope": e.scope, "a": dump(e.a), "b": dump(e.b)}
        for e in state.edges.values()
    ]
    attention: list[Any] = []
    try:
        attention = dump(
            list(
                await resolve(
                    call.services.get("attention").list(open_only=True, project=call.caller.project)
                )
            )
        )
    except LookupError:
        pass
    return {
        "you": call.caller.id,
        "nodes": nodes,
        "channels": channels,
        "edges": edges,
        "attention": attention,
    }


class AgentRef(Args):
    agent: str = Field(min_length=1, max_length=200, description="agent id or unique name")


@operation(
    "network.agent", "network.read", "One agent in detail: settings, state, queue.", AgentRef
)
async def network_agent(call: Call, args: AgentRef) -> dict[str, Any]:
    state = call.state()
    agent = find_agent(state, args.agent)
    result = agent_summary(agent, state)
    result["role_instructions"] = clip(agent.role_instructions)
    result["options"] = agent.options.model_dump(mode="json")
    status = await call.services.sessions.status(agent.id)
    result["queue"] = [{"source": e.source, "text": clip(e.text, 300)} for e in status.queue]
    result["turn_running"] = status.turn_running
    result["last_turn_end"] = status.last_turn_end
    result["reported"] = status.reported
    try:
        effective = call.services.get("skills").effective(agent.id)
        result["effective_skills"] = [e.name for e in effective]
    except LookupError:
        pass
    return result


# ---------------------------------------------------------------------- tasks.spawn


class SpawnArgs(Args):
    preset: str = Field(min_length=1, max_length=64, description="preset id, e.g. worker")
    name: str | None = Field(
        None,
        min_length=1,
        max_length=80,
        description="name of its part of the work, e.g. 'Mesh walk tests' (needed with a prompt)",
    )
    prompt: str | None = Field(
        None, max_length=64_000, description="initial task, delegated once it runs"
    )
    parent: str | None = Field(
        None, description="group id or name to place it in (default: your group)"
    )
    skills: list[str] = Field(default_factory=list, max_length=32, description="extra skills")
    start: bool = Field(True, description="start it now")
    connect: bool = Field(True, description="open a channel between you and it")


def check_grant(caller: AgentNode, capabilities: set[str], what: str) -> None:
    """Refuse handing out what ``may_hand_out`` does not allow, with the reason."""
    refused = sorted(c for c in capabilities if not may_hand_out(caller, c))
    if not refused:
        return
    orchestrator = is_orchestrator(caller)
    user = [c for c in refused if c in USER_GRANTED or (orchestrator and c in OPTION_OF)]
    if user:
        raise ControlDenied(
            f"{what} would switch on {', '.join(user)}, which only the user does, in the "
            "agent's settings (Capabilities)."
        )
    raise ControlDenied(
        f"{what} would grant capabilities you do not hold: {', '.join(refused)}. "
        "Ask the user (anet blocker) or an agent that holds them."
    )


@operation(
    "tasks.spawn",
    "tasks.spawn",
    "Create an agent from a preset next to you, connect it to you, start it, delegate a prompt.",
    SpawnArgs,
)
async def tasks_spawn(call: Call, args: SpawnArgs) -> dict[str, Any]:
    presets = call.service("presets")
    preset = presets.find(args.preset, call.caller.project)
    if preset is None:
        visible = presets.all() + presets.for_project(call.caller.project).all()
        ids = ", ".join(p.id for p in visible)
        raise ControlError(f"unknown preset {args.preset!r}; available: {ids}")
    if args.prompt and not (args.name and args.name.strip()):
        raise ControlError(
            "name the agent after its part of the work (e.g. 'Grid error message'), so the "
            "user and the other agents can tell it from the rest; preset names say nothing"
        )
    check_grant(call.caller, set(preset.capabilities), f"preset {preset.id!r}")
    spawns = call.caller.options.spawns
    if spawns is not None and preset.id not in spawns:
        allowed = ", ".join(spawns) or "none"
        raise ControlDenied(
            f"you may create only these presets: {allowed}. Ask the orchestrator or a manager "
            "for other agents."
        )
    skills_service = call.service("skills")
    for skill in args.skills:
        if not skills_service.store.exists(skill):
            raise ControlError(f"unknown skill {skill!r}; see `anet ctl skills.list`")
    state = call.state()
    if sum(isinstance(n, AgentNode) for n in state.nodes.values()) >= MAX_AGENTS:
        raise ControlError(f"the network already has {MAX_AGENTS} agents; stop or reuse one")
    parent = call.caller.parent
    if args.parent is not None:
        group = find_node(state, args.parent, "group")
        if not isinstance(group, GroupNode):
            raise ControlError(f"{args.parent!r} is an agent, not a group")
        if group.id != call.caller.parent and group.id not in state.scope(call.caller.id):
            raise ControlDenied(f"group {group.name!r} is outside your scope")
        parent = group.id
    level = state.level(parent) + 1 if parent is not None else 0
    check_roles(call, state, preset.coordinator, preset.manager, level, f"preset {preset.id!r}")
    board = call.services.extras.get("board")
    if board is not None:
        board.check_spawn(parent)  # a task item's agent limit (PLAN.md 11.17)
    fanout = call.services.extras.get("fanout")
    fanout_note = (
        fanout.check(
            call.caller.id,
            f"tasks.spawn of a {preset.id} agent",
            spawn=True,
            listed_spawns=spawns is not None,
        )
        if fanout is not None
        else None
    )
    siblings = len(state.children(parent))
    base = call.caller.position if parent == call.caller.parent else Position()
    position = Position(x=base.x + 260 * (1 + siblings % 4), y=base.y + 160 * (siblings // 4))
    runtime_options = dict(call.caller.runtime_options)

    def apply(s: GraphState) -> tuple[AgentNode, str | None]:
        agent = presets.build_agent(
            preset,
            s,
            name=args.name,
            parent=parent,
            position=position,
            runtime=call.caller.runtime,
            runtime_options=runtime_options,
            project=call.caller.project,
        )
        agent.skills = list(dict.fromkeys(args.skills))
        s.add_node(agent)
        channel_id = None
        if args.connect:
            # Extend a channel that already leads to the new agent's group, else a new one.
            existing = s.channel_toward(call.caller.id, agent.id)
            channel_id = s.connect(call.caller.id, agent.id, channel_id=existing).id
        return agent.model_copy(deep=True), channel_id

    agent, channel_id = call.services.graph.mutate(apply)
    result: dict[str, Any] = {
        "agent": agent.id,
        "name": agent.name,
        "preset": preset.id,
        "channel": None,
        "started": False,
        "delegated": False,
    }
    if fanout_note:
        result["fanout"] = fanout_note
    if args.name is None:
        result["rename"] = (
            f"{agent.name} carries its preset's name; before it gets work, name it after its "
            f'part: agents.configure {{"node": "{agent.id}", "name": "<part>"}}'
        )
    if channel_id:
        result["channel"] = {"id": channel_id, "name": channel_name(call.state(), channel_id)}
    if args.start:
        start_in_background(call, agent, args.prompt, result["channel"])
        result["starting"] = True
        result["delegated"] = bool(args.prompt)
        result["note"] = (
            f"{agent.name} is starting; this can take minutes for an isolated agent. "
            f"`anet ctl network.agent {agent.id}` shows its state (idle once it runs, error if the "
            "start failed)"
            + (", and the prompt is delegated as soon as it runs" if args.prompt else "")
            + ". If the start fails you get a [network] notice."
        )
    elif args.prompt:
        result["note"] = "not started, so the prompt was not delegated; use tasks.delegate later"
    return result


def start_in_background(
    call: Call, agent: AgentNode, prompt: str | None = None, channel: dict[str, Any] | None = None
) -> asyncio.Task:
    """Start ``agent`` without holding the control request open; delegate ``prompt`` once it
    runs. A failed start is reported to the caller as a system prompt (and shows as the agent's
    ``error`` state)."""
    services, caller = call.services, call.caller

    async def run() -> None:
        try:
            await services.sessions.start_agent(agent.id)
        except Exception as exc:  # noqa: BLE001 - reported to the caller below
            log.warning("background start of %s for %s failed: %s", agent.id, caller.id, exc)
            if services.sessions.is_running(caller.id):
                services.sessions.enqueue(
                    caller.id,
                    f"[network] Starting {agent.name} ({agent.id}) failed: {exc}",
                    "system",
                )
            return
        if prompt:
            enqueue_delegation(call, agent, prompt, channel)

    # Visible at once to the caller (network.agent) and on the canvas.
    services.graph.set_agent_state(agent.id, "starting")
    task = asyncio.create_task(run(), name=f"control-start-{agent.id}")
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


def enqueue_delegation(
    call: Call, agent: AgentNode, prompt: str, channel: dict[str, Any] | None
) -> None:
    via = f" Reply on channel {channel['name']}." if channel else ""
    text = f"[delegated by {call.caller.name} ({call.caller.id})]{via}\n\n{prompt}"
    fanout = call.services.extras.get("fanout")
    if fanout is not None:
        fanout.note(agent.id, prompt, call.caller.id)
    call.services.sessions.enqueue(agent.id, text, "message")


@operation(
    "tasks.start",
    "tasks.spawn",
    "Start a stopped agent (in the background: network.agent shows when it runs).",
    AgentRef,
)
async def tasks_start(call: Call, args: AgentRef) -> dict[str, Any]:
    state = call.state()
    agent = find_agent(state, args.agent)
    check_target(call, state, agent, "start")
    if call.services.sessions.is_running(agent.id):
        return {"agent": agent.id, "state": agent.state, "starting": False}
    start_in_background(call, agent)
    return {
        "agent": agent.id,
        "state": "starting",
        "starting": True,
        "note": f"`anet ctl network.agent {agent.id}` shows when it runs (idle) or failed (error).",
    }


@operation("tasks.stop", "tasks.spawn", "Stop a running agent (not yourself).", AgentRef)
async def tasks_stop(call: Call, args: AgentRef) -> dict[str, Any]:
    state = call.state()
    agent = find_agent(state, args.agent)
    if agent.id == call.caller.id:
        raise ControlDenied("you cannot stop yourself; set `anet status idle` and end your turn")
    check_target(call, state, agent, "stop")
    agent = await call.services.sessions.stop_agent(agent.id)
    return {"agent": agent.id, "state": agent.state}


class RestartArgs(Args):
    agent: str = Field(min_length=1, max_length=200, description="agent id or unique name")
    reason: str = Field("", max_length=500, description="why (told to the agent afterwards)")
    force: bool = Field(False, description="also restart an agent that is in the middle of a turn")


def restarts(agent: AgentNode) -> bool:
    """Managers and coordinators restart agents in their scope; so does a tasks.spawn holder."""
    return agent.options.role != "plain" or "tasks.spawn" in effective_capabilities(agent)


@operation(
    "tasks.restart",
    None,
    "Restart an agent in your scope (managers and coordinators): its conversation resumes, its "
    "MCP servers (compute bridges) reconnect, and a container marked for new mounts is "
    "recreated. Refuses an agent mid-turn unless force.",
    RestartArgs,
    available=restarts,
)
async def tasks_restart(call: Call, args: RestartArgs) -> dict[str, Any]:
    caller = call.caller
    if not restarts(caller):
        raise ControlDenied(
            "tasks.restart is for managers and coordinators (or tasks.spawn); ask one in your "
            "scope or the user"
        )
    state = call.state()
    agent = find_agent(state, args.agent)
    if agent.id == caller.id:
        raise ControlDenied("you cannot restart yourself; ask a manager or the user")
    check_target(call, state, agent, "restart")
    sessions = call.services.sessions
    if agent.state in ("working", "starting") and not args.force:
        raise ControlError(
            f"{agent.name} is {agent.state}; restarting now interrupts it. Wait until it is idle "
            "or waiting, or pass force: true."
        )
    services = call.services
    note = (
        f"[network] You were restarted by {caller.name} ({caller.id})"
        + (f": {args.reason.strip()}" if args.reason.strip() else "")
        + ". Your conversation resumed; MCP servers (bridges) were reconnected."
    )

    async def run() -> None:
        try:
            await sessions.restart_agent(agent.id)
        except Exception as exc:  # noqa: BLE001 - reported to the caller below
            log.warning("restart of %s for %s failed: %s", agent.id, caller.id, exc)
            if sessions.is_running(caller.id):
                sessions.enqueue(
                    caller.id,
                    f"[network] Restarting {agent.name} ({agent.id}) failed: {exc}",
                    "system",
                )
            return
        if sessions.is_running(agent.id):
            sessions.enqueue(agent.id, note, "system")

    services.graph.set_agent_state(agent.id, "starting")
    task = asyncio.create_task(run(), name=f"control-restart-{agent.id}")
    _background.add(task)
    task.add_done_callback(_background.discard)
    return {
        "agent": agent.id,
        "state": "starting",
        "note": f"`anet ctl network.agent {agent.id}` shows when it runs again (idle) or failed.",
    }


class DelegateArgs(Args):
    agent: str = Field(min_length=1, max_length=200, description="agent id or unique name")
    prompt: str = Field(min_length=1, max_length=64_000, description="the task to hand over")


@operation(
    "tasks.delegate",
    "tasks.spawn",
    "Queue a prompt for a running agent (it runs after the agent's current turn).",
    DelegateArgs,
)
async def tasks_delegate(call: Call, args: DelegateArgs) -> dict[str, Any]:
    state = call.state()
    agent = find_agent(state, args.agent)
    if agent.id == call.caller.id:
        raise ControlError("you cannot delegate to yourself")
    check_target(call, state, agent, "delegate to")
    if not call.services.sessions.is_running(agent.id):
        raise ControlError(f"{agent.name} is not running; call tasks.start first")
    shared = set(state.channels_of(call.caller.id)) & set(state.channels_of(agent.id))
    channel = None
    if shared:
        cid = sorted(shared)[0]
        channel = {"id": cid, "name": channel_name(state, cid)}
    enqueue_delegation(call, agent, args.prompt, channel)
    return {"agent": agent.id, "queued": True, "channel": channel}


@operation(
    "tasks.command",
    "tasks.command",
    "Stop what a running agent does and make your prompt its next one (cancel, then queue "
    "first). Only for what cannot wait: tasks.delegate queues without interrupting.",
    DelegateArgs,
)
async def tasks_command(call: Call, args: DelegateArgs) -> dict[str, Any]:
    state = call.state()
    agent = find_agent(state, args.agent)
    if agent.id == call.caller.id:
        raise ControlError("you cannot command yourself")
    check_target(call, state, agent, "command")
    if not call.services.sessions.is_running(agent.id):
        raise ControlError(f"{agent.name} is not running; call tasks.start first")
    text = (
        f"[command from {call.caller.name} ({call.caller.id})] Your previous work was "
        f"interrupted. Concentrate on this first.\n\n{args.prompt}"
    )
    entry = await call.services.sessions.command(agent.id, text, "message")
    return {"agent": agent.id, "commanded": True, "entry": entry.id}


# ---------------------------------------------------------------------- channels.manage


class ConnectArgs(Args):
    a: str = Field(min_length=1, max_length=200, description="node id or unique name")
    b: str = Field(min_length=1, max_length=200, description="node id or unique name")


@operation(
    "channels.connect",
    "channels.manage",
    "Add a static channel between two nodes (routed through group ports as needed).",
    ConnectArgs,
)
async def channels_connect(call: Call, args: ConnectArgs) -> dict[str, Any]:
    state = call.state()
    a, b = find_node(state, args.a), find_node(state, args.b)
    for end in (a, b):
        if end.id != call.caller.id:  # connecting yourself to a peer in scope is allowed
            check_target(call, state, end, "connect")
    channel = call.services.graph.mutate(lambda s: s.connect(a.id, b.id))
    return {"channel": channel.id, "name": channel.name, "a": a.id, "b": b.id}


class DisconnectArgs(Args):
    edge: str | None = Field(None, description="edge id to remove")
    channel: str | None = Field(None, description="channel id or name: remove all its edges")


@operation(
    "channels.disconnect",
    "channels.manage",
    "Delete one edge, or a whole channel with all its edges.",
    DisconnectArgs,
)
async def channels_disconnect(call: Call, args: DisconnectArgs) -> dict[str, Any]:
    if (args.edge is None) == (args.channel is None):
        raise ControlError("give exactly one of 'edge' or 'channel'")
    state = call.state()
    if args.edge is not None:
        if args.edge not in state.edges:
            raise ControlError(f"no edge {args.edge!r}")
        edge_ids = [args.edge]
    else:
        matches = [c for c in state.channels.values() if args.channel in (c.id, c.name)]
        if len(matches) != 1:
            raise ControlError(f"no unique channel {args.channel!r}")
        edge_ids = [e.id for e in state.edges_of_channel(matches[0].id)]
    scope = state.scope(call.caller.id) | {call.caller.id}
    for edge_id in edge_ids:
        edge = state.edges[edge_id]
        ends = [ep.node for ep in (edge.a, edge.b) if getattr(ep, "node", None)]
        if edge.scope is not None:
            ends.append(edge.scope)
        outside = [state.nodes[n].name for n in ends if n not in scope and n in state.nodes]
        if outside:
            raise ControlDenied(
                f"edge {edge_id} touches {', '.join(sorted(outside))}, outside your scope"
            )

    def apply(s: GraphState) -> None:
        for edge_id in edge_ids:
            if edge_id in s.edges:
                s.remove_edge(edge_id)

    call.services.graph.mutate(apply)
    return {"removed_edges": edge_ids}


class ChannelConfigureArgs(Args):
    channel: str = Field(min_length=1, max_length=200, description="channel id or name")
    direction: Literal["both", "one_way"] | None = Field(
        None, description="one_way: each edge delivers from its a end to its b end only"
    )
    files: bool | None = Field(None, description="may messages on it carry files")
    max_file_mb: int | None = Field(None, ge=1, le=1000, description="files per message, MB")
    paused: bool | None = Field(None, description="a paused channel delivers nothing")
    flip: bool = Field(False, description="reverse the direction of every edge")


@operation(
    "channels.configure",
    "channels.manage",
    "Change a channel's options (direction, files, size limit, paused) or flip it.",
    ChannelConfigureArgs,
)
async def channels_configure(call: Call, args: ChannelConfigureArgs) -> dict[str, Any]:
    from agent_dashboard.graph.core import apply_channel_options

    state = call.state()
    matches = [
        c
        for c in state.channels.values()
        if args.channel in (c.id, c.name) and call.caller.project in (c.project, c.peer_project)
    ]
    if len(matches) != 1:
        raise ControlError(f"no unique channel {args.channel!r}")
    channel_id = matches[0].id
    # Inside the caller's scope: every end and every group the channel passes through.
    scope = state.scope(call.caller.id) | {call.caller.id}
    for edge in state.edges_of_channel(channel_id):
        ends = [ep.node for ep in (edge.a, edge.b) if getattr(ep, "node", None)]
        if edge.scope is not None:
            ends.append(edge.scope)
        outside = [state.nodes[n].name for n in ends if n not in scope and n in state.nodes]
        if outside:
            raise ControlDenied(
                f"channel {matches[0].name} touches {', '.join(sorted(outside))}, outside "
                "your scope"
            )
    changes = args.model_dump(exclude_none=True, exclude={"channel", "flip"})

    def apply(s: GraphState) -> Any:
        channel = s.channel(channel_id)
        apply_channel_options(s, channel, changes)
        if args.flip:
            s.flip(channel_id)
        return channel.model_copy(deep=True)

    channel = call.services.graph.mutate(apply)
    return {"channel": channel.id, "name": channel.name, "options": dump(channel.options)}


# ---------------------------------------------------------------------- agents.configure


class OptionsPatch(Args):
    wake_interval_s: int | None = Field(None, ge=0, le=7 * 86400)
    wake_prompt: str | None = Field(None, max_length=8000)
    coordinator: bool | None = None
    manager: bool | None = None
    cross_project: bool | None = Field(
        None, description="level 0 only; you must have it yourself (PLAN.md 11.3)"
    )
    rank: Literal["worker", "mid", "top"] | None = Field(
        None, description="place in the chain of command, not above yours"
    )
    spawns: list[str] | None = Field(
        None, max_length=64, description="the only presets it may create with tasks.spawn"
    )
    spawns_any: bool = Field(False, description="lift the spawns limit")
    autocompact_enabled: bool | None = None
    autocompact_threshold: float | None = Field(None, ge=0.3, le=0.95)


class ConfigureArgs(Args):
    node: str = Field(min_length=1, max_length=200, description="agent or group id or name")
    name: str | None = Field(None, min_length=1, max_length=80)
    role_instructions: str | None = Field(None, max_length=64_000)
    skills: list[str] | None = Field(None, max_length=64, description="replaces the list")
    add_skills: list[str] | None = Field(None, max_length=64)
    remove_skills: list[str] | None = Field(None, max_length=64)
    capabilities: list[str] | None = Field(None, max_length=64, description="replaces the set")
    options: OptionsPatch | None = None
    restart: bool = Field(False, description="restart a running agent so changes take effect")


@operation(
    "agents.configure",
    "agents.configure",
    "Change another agent's name, instructions, skills, capabilities or options, or a "
    "group's name and skills.",
    ConfigureArgs,
)
async def agents_configure(call: Call, args: ConfigureArgs) -> dict[str, Any]:
    state = call.state()
    node = find_node(state, args.node)
    if node.id == call.caller.id:
        raise ControlDenied("agents.configure cannot be used on yourself")
    check_target(call, state, node, "configure")
    if args.skills is not None and (args.add_skills or args.remove_skills):
        raise ControlError("give either 'skills' or 'add_skills'/'remove_skills', not both")
    is_group = isinstance(node, GroupNode)
    if is_group and (
        args.role_instructions is not None
        or args.capabilities is not None
        or args.options is not None
        or args.restart
    ):
        raise ControlError("a group only has 'name' and skills")
    skills = list(node.skills)
    if args.skills is not None:
        skills = list(dict.fromkeys(args.skills))
    for skill in args.remove_skills or []:
        if skill in skills:
            skills.remove(skill)
    for skill in args.add_skills or []:
        if skill not in skills:
            skills.append(skill)
    added_skills = set(skills) - set(node.skills)
    if added_skills:
        store = call.service("skills").store
        unknown = sorted(s for s in added_skills if not store.exists(s))
        if unknown:
            raise ControlError(f"unknown skills {unknown}; see `anet ctl skills.list`")
    changes: list[str] = []
    capabilities = None
    if isinstance(node, AgentNode) and args.capabilities is not None:
        unknown = sorted(set(args.capabilities) - CAPABILITIES.keys())
        if unknown:
            raise ControlError(f"unknown capabilities {unknown}; known: {sorted(CAPABILITIES)}")
        capabilities = sorted(set(args.capabilities))
        check_grant(call.caller, set(capabilities) - set(node.capabilities), "this change")
    options = None
    if isinstance(node, AgentNode) and args.options is not None:
        patch = args.options
        options = node.options.model_copy(deep=True)
        check_roles(
            call,
            state,
            bool(patch.coordinator) and not node.options.coordinator,
            bool(patch.manager) and not node.options.manager,
            state.level(node.id),
            f"configuring {node.name}",
        )
        if patch.wake_interval_s is not None:
            if 0 < patch.wake_interval_s < 60:
                raise ControlError("wake_interval_s must be 0 (off) or at least 60")
            options.wake_interval_s = patch.wake_interval_s
        if patch.wake_prompt is not None:
            options.wake_prompt = patch.wake_prompt
        if patch.coordinator is not None:
            options.coordinator = patch.coordinator
        if patch.manager is not None:
            options.manager = patch.manager
        if patch.cross_project and not node.options.cross_project:
            if not call.caller.options.cross_project:
                raise ControlDenied(
                    "cross-project reach can only be switched on by an agent that has it itself "
                    "(or by the user)"
                )
            if node.parent is not None:
                raise ControlError("cross-project reach is for level 0 agents only")
        if patch.cross_project is not None:
            options.cross_project = patch.cross_project
        if patch.rank is not None:
            if RANKS[patch.rank] > rank(call.caller):
                raise ControlDenied("you cannot rank an agent above yourself")
            options.rank = patch.rank
        if patch.spawns is not None or patch.spawns_any:
            if patch.spawns is not None and patch.spawns_any:
                raise ControlError("give either 'spawns' or 'spawns_any', not both")
            own = call.caller.options.spawns
            if own is not None and (patch.spawns is None or set(patch.spawns) - set(own)):
                raise ControlDenied(
                    f"you may create only {', '.join(own) or 'nothing'}, so you cannot let "
                    "another agent create more"
                )
            unknown = [
                p
                for p in patch.spawns or []
                if call.service("presets").find(p, call.caller.project) is None
            ]
            if unknown:
                raise ControlError(f"unknown presets {unknown}")
            options.spawns = patch.spawns
        if patch.autocompact_enabled is not None or patch.autocompact_threshold is not None:
            options.autocompact = AutocompactOptions(
                enabled=(
                    patch.autocompact_enabled
                    if patch.autocompact_enabled is not None
                    else options.autocompact.enabled
                ),
                threshold=patch.autocompact_threshold or options.autocompact.threshold,
            )

    def apply(s: GraphState) -> None:
        target = s.node(node.id)
        if args.name is not None and args.name != target.name:
            target.name = args.name
            changes.append("name")
        if skills != list(target.skills):
            target.skills = skills
            changes.append("skills")
        if isinstance(target, AgentNode):
            if args.role_instructions is not None:
                target.role_instructions = args.role_instructions
                changes.append("role_instructions")
            if capabilities is not None and capabilities != sorted(target.capabilities):
                target.capabilities = capabilities
                changes.append("capabilities")
            if options is not None and options != target.options:
                target.options = options
                changes.append("options")

    call.services.graph.mutate(apply)
    result: dict[str, Any] = {"node": node.id, "changed": changes, "restarted": False}
    if args.restart and call.services.sessions.is_running(node.id):
        await call.services.sessions.restart_agent(node.id)
        result["restarted"] = True
    elif changes and isinstance(node, AgentNode) and call.services.sessions.is_running(node.id):
        result["note"] = (
            "instructions and capabilities apply at the next start; pass restart=true to apply now"
        )
    return result


class NodeRef(Args):
    node: str = Field(min_length=1, max_length=200, description="agent or group id or name")


@operation(
    "agents.delete",
    "agents.delete",
    "Delete an agent, or a group with everything inside it (its agents are stopped first).",
    NodeRef,
)
async def agents_delete(call: Call, args: NodeRef) -> dict[str, Any]:
    state = call.state()
    node = find_node(state, args.node)
    check_target(call, state, node, "delete")
    for node_id in [node.id, *state.descendants(node.id)]:
        if isinstance(state.nodes[node_id], AgentNode):
            try:
                await call.services.sessions.dispose_agent(node_id)
            except RuntimeFailure as exc:
                raise ControlError(str(exc)) from None
    removed = call.services.graph.mutate(lambda s: s.remove_node(node.id))
    return {"node": node.id, "name": node.name, "removed": removed}


class GroupCreateArgs(Args):
    name: str = Field(min_length=1, max_length=80)
    parent: str | None = Field(
        None, description="group id or name to create it in (default: your group)"
    )
    members: list[str] = Field(
        default_factory=list,
        max_length=32,
        description="nodes (beside the new group) to move into it",
    )


@operation(
    "groups.create",
    "tasks.spawn",
    "Create a group in your scope, optionally moving nodes beside it into it.",
    GroupCreateArgs,
)
async def groups_create(call: Call, args: GroupCreateArgs) -> dict[str, Any]:
    state = call.state()
    parent = call.caller.parent
    if args.parent is not None:
        group = find_node(state, args.parent, "group")
        if not isinstance(group, GroupNode):
            raise ControlError(f"{args.parent!r} is an agent, not a group")
        if group.id != call.caller.parent and group.id not in state.scope(call.caller.id):
            raise ControlDenied(f"group {group.name!r} is outside your scope")
        parent = group.id
    members = []
    for ref in dict.fromkeys(args.members):
        member = find_node(state, ref)
        check_target(call, state, member, "move")
        if member.parent != parent:
            raise ControlError(f"{member.name} is not beside the new group; members must be")
        members.append(member)
    siblings = len(state.children(parent))
    base = call.caller.position if parent == call.caller.parent else Position()
    position = Position(x=base.x + 260 * (1 + siblings % 4), y=base.y + 160 * (siblings // 4))
    if members:
        position = members[0].position.model_copy()

    def apply(s: GraphState) -> GroupNode:
        # add_node takes the project from a parent group; a top-level group has none.
        group = GroupNode(
            id=new_id(),
            name=args.name,
            parent=parent,
            position=position,
            project=call.caller.project,
        )
        s.add_node(group)
        for member in members:
            s.move(member.id, group.id, s.free_slot(group.id))
        return group.model_copy(deep=True)

    group = call.services.graph.mutate(apply)
    return {"group": group.id, "name": group.name, "members": [m.id for m in members]}


# ---------------------------------------------------------------------- bridges


class BridgeArgs(Args):
    agent: str = Field(min_length=1, max_length=200, description="agent id or name (or yours)")
    target: str = Field(min_length=1, max_length=80, description="bridge id, e.g. hal, rosi")
    reason: str = Field(
        "", max_length=2000, description="sent to the agent; needed with bridges.manage"
    )
    force: bool = Field(False, description="with bridges.manage: also end running work")


def closes_bridges(agent: AgentNode) -> bool:
    """The orchestrator, and holders of ``bridges.spawn``: closing is the safe direction, so it
    needs no approval (PLAN.md 7.2)."""
    return is_orchestrator(agent) or "bridges.spawn" in effective_capabilities(agent)


@operation(
    "bridges.close",
    None,
    "Orchestrator or bridges.spawn: close a bridge of an agent in your scope or yourself; this "
    "ends its sessions and its own jobs there. Needs no approval. With bridges.manage it needs "
    "a reason, spares running work unless forced, and declines a waiting request.",
    BridgeArgs,
    available=closes_bridges,
)
async def bridges_close(call: Call, args: BridgeArgs) -> dict[str, Any]:
    """Opening needs the user: directly, by approving a ``bridges.open`` request, or once per
    machine for an agent that manages its bridges (``bridge/mandates.py``)."""
    if not closes_bridges(call.caller):
        raise ControlDenied(
            "bridges are closed by the orchestrator, an agent holding bridges.spawn or the user; "
            "ask one of them"
        )
    state = call.state()
    agent = find_agent(state, args.agent)
    if agent.id != call.caller.id:
        manages = "bridges.manage" in effective_capabilities(call.caller)
        mandates = call.service("bridge").mandates if manages else None
        if mandates is None or not mandates.covers(call.caller, agent, args.target):
            check_target(call, state, agent, "close bridges of")
        if mandates is not None:
            from agent_dashboard.bridge.requests import Refused  # noqa: PLC0415 - imports this

            try:
                done = await mandates.close(
                    call.caller, agent, args.target, args.reason, args.force
                )
            except Refused as exc:
                raise ControlDenied(f"bridges.close: {exc}") from None
            return {"agent": agent.id, "target": args.target, **done}
    try:
        status = await call.service("bridge").close(agent.id, args.target)
    except HTTPException as exc:
        raise ControlError(f"{agent.name}: {exc.detail}") from None
    return {
        "agent": agent.id,
        "status": status.status,
        "targets": {t.name: {"state": t.state, "wanted": t.wanted} for t in status.targets},
    }


# ---------------------------------------------------------------------- skills


@operation("skills.list", "skills.read", "List the skills in the shared repository.", NoArgs)
async def skills_list(call: Call, args: NoArgs) -> dict[str, Any]:
    store = call.service("skills").store
    return {
        "soft_limit_words": SOFT_LIMIT_WORDS,
        "skills": [
            {
                "name": i.name,
                "description": i.description,
                "updated_at": i.updated_at,
                "words": i.words,
                "files": len(i.files),
                "over_limit": i.words > SOFT_LIMIT_WORDS,
            }
            for i in store.list()
        ],
    }


class SkillRef(Args):
    name: str = Field(min_length=1, max_length=64)
    path: str = Field("SKILL.md", max_length=300, description="file inside the skill")


@operation("skills.read", "skills.read", "Read one file of a skill (default SKILL.md).", SkillRef)
async def skills_read(call: Call, args: SkillRef) -> dict[str, Any]:
    store = call.service("skills").store
    info = store.info(args.name)
    return {
        "name": info.name,
        "files": info.files,
        "path": args.path,
        "content": store.read_file(args.name, args.path),
    }


class SkillName(Args):
    name: str = Field(min_length=1, max_length=64)


@operation("skills.history", "skills.read", "The recorded changes of a skill.", SkillName)
async def skills_history(call: Call, args: SkillName) -> dict[str, Any]:
    revisions = call.service("skills").store.history(args.name)
    return {"name": args.name, "revisions": [vars(r) for r in revisions[:50]]}


class SkillWriteArgs(Args):
    name: str = Field(min_length=1, max_length=64)
    files: dict[str, str] = Field(
        default_factory=dict, max_length=50, description="path -> full new text"
    )
    delete: list[str] = Field(default_factory=list, max_length=50)
    why: str = Field(min_length=3, max_length=2000, description="what changed and why")


@operation(
    "skills.write",
    "skills.write",
    "Create a skill or change its files. SKILL.md needs frontmatter name and description; "
    "other files go under references/, scripts/ or agents/.",
    SkillWriteArgs,
)
async def skills_write(call: Call, args: SkillWriteArgs) -> dict[str, Any]:
    if not args.files and not args.delete:
        raise ControlError("nothing to change: give 'files' and/or 'delete'")
    store = call.service("skills").store
    created = not store.exists(args.name)
    if created and "SKILL.md" not in args.files:
        raise ControlError(f"skill {args.name!r} does not exist; a new skill needs a SKILL.md")
    info = store.update(args.name, args.files, args.delete, author=call.caller.id, why=args.why)
    call.services.bus.publish(
        f"skill.{'created' if created else 'updated'}",
        {"name": args.name, "author": call.caller.id},
    )
    return {"name": info.name, "created": created, "files": info.files, "revisions": info.revisions}


class RevertArgs(Args):
    name: str = Field(min_length=1, max_length=64)
    revision: str = Field(min_length=1, max_length=40, description="id from skills.history")
    why: str = Field(min_length=3, max_length=2000)


@operation(
    "skills.revert",
    "skills.write",
    "Restore the version of a skill that a recorded change replaced.",
    RevertArgs,
)
async def skills_revert(call: Call, args: RevertArgs) -> dict[str, Any]:
    exists = call.service("skills").store.revert(
        args.name, args.revision, author=call.caller.id, why=args.why
    )
    call.services.bus.publish(
        f"skill.{'updated' if exists else 'deleted'}", {"name": args.name, "author": call.caller.id}
    )
    return {"name": args.name, "exists": exists}


# ---------------------------------------------------------------------- transcripts.read


TranscriptKind = Literal[
    "user_message",
    "agent_text",
    "agent_thought",
    "tool_call",
    "tool_update",
    "permission_request",
    "usage",
    "turn_end",
    "error",
]


class TranscriptArgs(Args):
    agent: str = Field(min_length=1, max_length=200)
    after: int = Field(0, ge=0, description="only entries with seq greater than this")
    limit: int = Field(100, ge=1, le=500)
    kinds: list[TranscriptKind] | None = Field(None, description="only these event kinds")


@operation(
    "transcripts.read",
    "transcripts.read",
    "Read an agent's transcript (prompts, output, tool calls, errors), oldest first.",
    TranscriptArgs,
)
async def transcripts_read(call: Call, args: TranscriptArgs) -> dict[str, Any]:
    agent = find_agent(call.state(), args.agent)
    rows = call.services.sessions.transcript(agent.id, after=args.after, limit=2000)
    if args.kinds:
        rows = [r for r in rows if r.kind in args.kinds]
    rows = rows[: args.limit]
    entries = []
    for row in rows:
        data = {k: clip(v, 2000) for k, v in row.data.items()}
        entries.append({"seq": row.seq, "ts": row.ts, "kind": row.kind, "data": data})
    return {
        "agent": agent.id,
        "name": agent.name,
        "entries": entries,
        "next_after": entries[-1]["seq"] if entries else args.after,
    }


class MessagesArgs(Args):
    agent: str | None = Field(None, description="messages sent or received by this agent")
    channel: str | None = Field(None, description="channel id")
    limit: int = Field(50, ge=1, le=200)


@operation(
    "transcripts.messages",
    "transcripts.read",
    "Read network messages of an agent or channel, newest last.",
    MessagesArgs,
)
async def transcripts_messages(call: Call, args: MessagesArgs) -> dict[str, Any]:
    agent_id = find_agent(call.state(), args.agent).id if args.agent else None
    messaging = call.service("messaging")
    messages = await resolve(
        messaging.messages(
            agent=agent_id, channel=args.channel, limit=args.limit, project=call.caller.project
        )
    )
    result = []
    for message in dump(list(messages)):
        message["body"] = clip(message.get("body", ""), 2000)
        result.append(message)
    return {"messages": result}


# ---------------------------------------------------------------------- attention.manage


class AttentionListArgs(Args):
    open_only: bool = True


@operation("attention.list", "attention.manage", "List attention items.", AttentionListArgs)
async def attention_list(call: Call, args: AttentionListArgs) -> dict[str, Any]:
    items = await resolve(
        call.service("attention").list(open_only=args.open_only, project=call.caller.project)
    )
    return {"items": dump(list(items))}


class ResolveArgs(Args):
    id: str = Field(min_length=1, max_length=64)


@operation(
    "attention.resolve",
    "attention.manage",
    "Resolve an attention item once it no longer needs the user.",
    ResolveArgs,
)
async def attention_resolve(call: Call, args: ResolveArgs) -> dict[str, Any]:
    service = call.service("attention")
    item = await resolve(service.get(args.id)) if hasattr(service, "get") else None
    if item is not None and getattr(item, "project", "") not in ("", call.caller.project):
        raise ControlError(f"no attention item {args.id!r} in your project")
    result = await resolve(service.resolve(args.id))
    return {"resolved": args.id, "item": dump(result)}


def args_summary(args: dict[str, Any]) -> str:
    text = json.dumps(args, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= 4000 else text[:4000] + "...(truncated)"
