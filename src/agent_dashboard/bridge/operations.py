"""Control operations of ``bridges.spawn`` (PLAN.md 7.2): asking the host for compute bridges.

``bridges.list`` shows what the caller may ask for; ``bridges.open``, ``bridges.create`` and
``bridges.delete`` make a request that waits for the user (``requests.py``). ``bridges.close``
needs no approval and stays with the other operations (``capabilities/operations.py``).
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, ValidationError

from agent_dashboard.bridge.models import EnvironmentSpec, GpuKind, NewEnvironment
from agent_dashboard.bridge.requests import CAPABILITY, MAX_PENDING, BridgeRequests, Refused
from agent_dashboard.capabilities.operations import (
    Args,
    Call,
    check_target,
    find_agent,
    operation,
)
from agent_dashboard.capabilities.registry import ControlDenied, ControlError
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.graph.core import GraphState

WAITING = (
    "The user was asked and decides; you get a [bridges] message with the outcome. Do not raise "
    "a blocker for it and do not ask again meanwhile; go on with other work."
)


def _requests(call: Call) -> BridgeRequests:
    return call.service("bridge").requests


def _reachable(call: Call, state: GraphState, agent: AgentNode) -> bool:
    if agent.id == call.caller.id:
        return True
    try:
        check_target(call, state, agent, "ask for bridges of")
    except ControlDenied:
        return False
    return True


def _for(call: Call, ref: str) -> AgentNode:
    """The caller itself, or an agent it may act for (``check_target``)."""
    state = call.state()
    agent = find_agent(state, ref)
    if agent.id != call.caller.id:
        check_target(call, state, agent, "ask for bridges of")
    return agent


def _summary(requests: BridgeRequests, req: Any) -> dict[str, Any]:
    return {
        "request": req.id,
        "action": req.action,
        "target": req.target,
        "for_agent": req.for_agent,
        "state": req.state,
        "what": requests.what(req),
    }


async def _ask(
    call: Call,
    action: str,
    agent: AgentNode,
    target: str,
    reason: str,
    env: EnvironmentSpec | None = None,
) -> dict[str, Any]:
    requests = _requests(call)
    try:
        req, waiting = await requests.ask(call.caller, action, agent, target, reason, env)
    except Refused as exc:
        raise ControlDenied(f"bridges.{action}: {exc}") from None
    result = _summary(requests, req)
    if waiting:
        result["result"] = "already waiting for the user"
        result["note"] = "The same request waits already; it was not made twice. " + WAITING
    else:
        result["result"] = "waiting for the user"
        result["note"] = WAITING
    return result


class NoArgs(Args):
    pass


@operation(
    "bridges.list",
    CAPABILITY,
    "What you may ask the host for: the bridges offered to you and the agents in your scope, "
    "the machines you may ask an environment on, and your pending requests.",
    NoArgs,
)
async def bridges_list(call: Call, args: NoArgs) -> dict[str, Any]:
    bridge = call.service("bridge")
    requests: BridgeRequests = bridge.requests
    info, configs = await bridge._target_info()
    state = call.state()
    offers, names = bridge.offers(), bridge.registry.names()
    agents = [call.caller] + sorted(
        (
            n
            for n in state.nodes.values()
            if isinstance(n, AgentNode)
            and n.id in state.scope(call.caller.id)
            and _reachable(call, state, n)
        ),
        key=lambda a: a.name,
    )
    listed, machines = [], {}
    for agent in agents:
        offered = [u for u in offers.to_agent(agent.id) if u in configs]
        listed.append(
            {
                "agent": agent.id,
                "name": agent.name,
                "terok": agent.runtime == "terok",
                "bridges": [
                    {
                        "id": unit,
                        "name": names.get(unit, unit),
                        "machine": configs[unit].environment_of or unit,
                        "open": unit in agent.bridge_targets,
                        "made_by_request": bridge.registry.made_for(unit) is not None,
                        "slurm_jobs": bridge._job_limit(configs[unit])
                        if configs[unit].multijob
                        else None,
                    }
                    for unit in offered
                ],
            }
        )
        if agent.runtime != "terok" or not info.environments:
            continue
        for machine in {configs[u].environment_of or u for u in offered}:
            cfg = configs.get(machine)
            if (
                cfg is None
                or cfg.multijob  # a unit there is a shared job on the cluster: the user's
                or not cfg.can_have_environments
                or not bridge._own_file(machine)
            ):
                continue
            entry = machines.setdefault(
                machine, {"id": machine, "name": names.get(machine, machine), "for_agents": []}
            )
            entry["for_agents"].append(agent.name)
    pending = [_summary(requests, r) for r in requests.pending_of(call.caller.id)]
    result: dict[str, Any] = {
        "agents": listed,
        "machines": sorted(machines.values(), key=lambda m: m["id"]),
        "pending": pending,
        "pending_limit": MAX_PENDING,
    }
    if not info.available:
        result["gateway"] = info.detail or "the compute gateway does not work"
    return result


class OpenArgs(Args):
    agent: str = Field(min_length=1, max_length=200, description="agent id or name (or yours)")
    target: str = Field(min_length=1, max_length=80, description="bridge id, e.g. hal")
    reason: str = Field(min_length=1, max_length=2000, description="what the work needs it for")


@operation(
    "bridges.open",
    CAPABILITY,
    "Ask the user to open a bridge offered to you or an agent in your scope.",
    OpenArgs,
)
async def bridges_open(call: Call, args: OpenArgs) -> dict[str, Any]:
    agent = _for(call, args.agent)
    if args.target in agent.bridge_targets:
        return {"result": "already open", "agent": agent.id, "target": args.target}
    return await _ask(call, "open", agent, args.target, args.reason)


class CreateArgs(Args):
    machine: str = Field(min_length=1, max_length=80, description="machine id, e.g. hal")
    name: str = Field(min_length=1, max_length=60, description="name of the new environment")
    image: str | None = Field(
        None, max_length=255, description="container image; null: the machine's"
    )
    gpus: list[GpuKind] | None = Field(
        None, max_length=3, description="nvidia, amd, intel; null: the machine's"
    )
    idle_stop: int = Field(0, ge=0, le=31_536_000, description="stop when unused (s); 0: never")
    for_agent: str = Field(min_length=1, max_length=200, description="agent id or name (or yours)")
    reason: str = Field(min_length=1, max_length=2000, description="what the work needs it for")


@operation(
    "bridges.create",
    CAPABILITY,
    "Ask the user for a new environment on a machine whose bridges the agent is offered; it is "
    "offered to that agent only and opened for it.",
    CreateArgs,
)
async def bridges_create(call: Call, args: CreateArgs) -> dict[str, Any]:
    agent = _for(call, args.for_agent)
    try:
        # The very checks of the user's own route (POST /api/bridges/{machine}/environments).
        checked = NewEnvironment(
            name=args.name, image=args.image, gpus=args.gpus, idle_stop=args.idle_stop
        )
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ControlError(f"bridges.create: {problems}") from None
    env = EnvironmentSpec(
        name=checked.name, image=checked.image, gpus=checked.gpus, idle_stop=checked.idle_stop
    )
    return await _ask(call, "create", agent, args.machine, args.reason, env)


class DeleteArgs(Args):
    target: str = Field(min_length=1, max_length=80, description="environment id, e.g. hal.rocm")
    reason: str = Field(min_length=1, max_length=2000, description="why it can go")


@operation(
    "bridges.delete",
    CAPABILITY,
    "Ask the user to remove an environment that an approved request made for you or an agent "
    "in your scope.",
    DeleteArgs,
)
async def bridges_delete(call: Call, args: DeleteArgs) -> dict[str, Any]:
    bridge = call.service("bridge")
    made_for = bridge.registry.made_for(args.target)
    if made_for is None:
        raise ControlDenied(
            f"bridges.delete: {args.target} was not made by a request of an agent; only the user "
            "removes it"
        )
    state = call.state()
    agent = state.nodes.get(made_for)
    if not isinstance(agent, AgentNode):
        raise ControlDenied(
            f"bridges.delete: the agent {args.target} was made for is gone; ask the user"
        )
    if agent.id != call.caller.id:
        check_target(call, state, agent, "remove bridges of")
    return await _ask(call, "delete", agent, args.target, args.reason)
