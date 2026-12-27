"""Control operations on what an agent costs: its model, thinking level and context, with the
``agents.tune`` option of ``agents.configure``.

A stronger model or a higher thinking level costs the user more, so it is an option the user
switches on (``registry.OPTION_OF``). The targets are those of ``agents.configure``
(``check_target``): in the caller's scope, never itself, never one that holds more.

The provider (agent CLI) stays the user's: another one needs its own sign-in and starts a new
session without the conversation. A model must be one the catalogue lists for the agent's
provider, so a misspelt name is refused here instead of failing at the agent's next turn.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from pydantic import Field

from agent_dashboard.capabilities.operations import (
    Args,
    Call,
    check_target,
    find_agent,
    operation,
)
from agent_dashboard.capabilities.registry import ControlDenied, ControlError
from agent_dashboard.domain.graph import AgentNode, AutocompactOptions
from agent_dashboard.domain.settings import MIN_AUTOCOMPACT_TOKENS
from agent_dashboard.domain.thinking import Thinking
from agent_dashboard.graph.core import GraphState
from agent_dashboard.settings import inherit

log = logging.getLogger(__name__)

CAPABILITY = "agents.tune"
# Compactions that outlive the request that asked for them; held so they are not collected.
_background: set[asyncio.Task] = set()


def _listed(call: Call, agent_cli: str) -> list[str]:
    found = inherit.catalogue(call.services)
    vendor = next((v for v in found.vendors if v.id == agent_cli), None) if found else None
    return [m.id for m in vendor.models] if vendor else []


def _values(call: Call, agent: AgentNode) -> dict[str, Any]:
    policy = call.services.sessions.compaction
    context = policy.context(agent.id) if policy is not None else None
    values: dict[str, Any] = {
        "agent": agent.id,
        "name": agent.name,
        "state": agent.state,
        "agent_cli": agent.agent_cli,
        "model": agent.model or "default",
        "model_inherited": bool(agent.model_inherited),
        "thinking": agent.thinking or agent.effort or "default",
        "thinking_inherited": bool(agent.thinking_inherited),
    }
    if context is not None:
        values["context_tokens"] = context.used
        values["context_size"] = context.size
        values["context_estimated"] = context.estimated
        values["compacts_at_tokens"] = context.cap or None
    own = agent.options.autocompact
    values["autocompact_at"] = own.threshold if own.enabled else 0
    return values


class TuningArgs(Args):
    agent: str | None = Field(
        None, min_length=1, max_length=200, description="agent id or name; default: your scope"
    )


@operation(
    "agents.tuning",
    CAPABILITY,
    "Model, thinking level and context use of the agents in your scope and yourself, and the "
    "models each provider offers.",
    TuningArgs,
)
async def agents_tuning(call: Call, args: TuningArgs) -> dict[str, Any]:
    state = call.state()
    reach = state.scope(call.caller.id) | {call.caller.id}
    if args.agent is not None:
        agents = [find_agent(state, args.agent)]
        if agents[0].id not in reach:
            raise ControlDenied(f"{agents[0].name} is outside your scope")
    else:
        agents = [n for n in state.nodes.values() if isinstance(n, AgentNode) and n.id in reach]
        agents.sort(key=lambda n: n.name)
    return {
        "agents": [_values(call, a) for a in agents],
        "models": {cli: _listed(call, cli) for cli in sorted({a.agent_cli for a in agents})},
    }


class TuneArgs(Args):
    agent: str = Field(min_length=1, max_length=200, description="agent id or name")
    model: str | None = Field(
        None,
        min_length=1,
        max_length=200,
        description="a model agents.tuning lists for its provider; 'default': the CLI's own",
    )
    thinking: Thinking | None = Field(None, description="low, medium, high, xhigh or max")
    inherit: bool = Field(
        False,
        description="follow the group's, project's or dashboard's setting again for whichever "
        "of model and thinking you do not give",
    )
    autocompact_at: float | None = Field(
        None,
        ge=0,
        le=0.95,
        description="compact at a turn end above this share of the context, up to 0.95; 0: only "
        "at the project's token limit",
    )


@operation(
    "agents.tune",
    CAPABILITY,
    "Change another agent's model, thinking level or when it compacts; a running agent gets it "
    "at once where its CLI can switch. The provider stays the user's.",
    TuneArgs,
)
async def agents_tune(call: Call, args: TuneArgs) -> dict[str, Any]:
    services = call.services
    state = call.state()
    agent = find_agent(state, args.agent)
    check_target(call, state, agent, "tune")
    given = (args.model, args.thinking, args.autocompact_at)
    if not args.inherit and all(value is None for value in given):
        raise ControlError("give 'model', 'thinking', 'autocompact_at' or 'inherit'")
    policy = services.sessions.compaction
    if args.autocompact_at and policy is not None:
        size = policy.context(agent.id).size
        if args.autocompact_at * size < MIN_AUTOCOMPACT_TOKENS:
            raise ControlError(
                f"autocompact_at {args.autocompact_at} of {size} tokens would compact after nearly "
                f"every turn; give 0 (off) or at least {MIN_AUTOCOMPACT_TOKENS / size:.2f}"
            )
    if args.model not in (None, "default"):
        listed = _listed(call, agent.agent_cli)
        if args.model not in listed:
            known = ", ".join(listed) or "none yet; the agent's first start reports them"
            raise ControlError(
                f"{agent.agent_cli} offers no model {args.model!r}; known models: {known}"
            )
    follows_model = args.inherit and args.model is None
    if follows_model:
        settings = services.settings.for_project(agent.project)
        above = inherit.inherited(state, agent.parent, agent.runtime, settings)["agent_cli"]
        if above != agent.agent_cli:
            raise ControlError(
                f"{agent.name} runs {agent.agent_cli}, but would inherit {above}; only the user "
                "changes the provider. Give 'model' as well"
            )

    def apply(s: GraphState) -> None:
        target = s.nodes[agent.id]
        assert isinstance(target, AgentNode)
        if args.model is not None:
            target.model = None if args.model == "default" else args.model
            target.model_inherited = False
        elif follows_model:
            target.model_inherited = True
        if args.thinking is not None:
            target.thinking = args.thinking
            target.thinking_inherited = False
        elif args.inherit:
            target.thinking_inherited = True
        if args.autocompact_at is not None:
            target.options.autocompact = AutocompactOptions(
                enabled=args.autocompact_at > 0,
                threshold=args.autocompact_at or target.options.autocompact.threshold,
            )

    services.graph.mutate(apply)
    inherit.reapply(services, agent.project)  # what is inherited, and the CLI's effort stage
    tuned = services.graph.get_agent(agent.id)
    changed = [
        name
        for name, before, after in (
            ("model", (agent.model, agent.model_inherited), (tuned.model, tuned.model_inherited)),
            (
                "thinking",
                (agent.thinking, agent.effort, agent.thinking_inherited),
                (tuned.thinking, tuned.effort, tuned.thinking_inherited),
            ),
            ("autocompact_at", agent.options.autocompact, tuned.options.autocompact),
        )
        if before != after
    ]
    result = {"changed": changed, **_values(call, tuned)}
    if (agent.model, agent.effort) != (tuned.model, tuned.effort):
        # A session of another provider waits for the user's switch; it would start a new one.
        if tuned.session_cli not in (None, tuned.agent_cli):
            result["note"] = "saved; applies once the user has switched its provider"
        else:
            result["note"] = (await call.service("models").apply(agent.id)).detail
    return result


class CompactArgs(Args):
    agent: str = Field(min_length=1, max_length=200, description="agent id or name")


@operation(
    "agents.compact",
    CAPABILITY,
    "Compact another agent's context now, or at the end of its running turn. It keeps a summary "
    "and forgets the details.",
    CompactArgs,
)
async def agents_compact(call: Call, args: CompactArgs) -> dict[str, Any]:
    sessions = call.services.sessions
    state = call.state()
    agent = find_agent(state, args.agent)
    check_target(call, state, agent, "compact")
    if not sessions.is_running(agent.id):
        raise ControlError(f"{agent.name} is not running; only a running agent can be compacted")
    if sessions.turn_running(agent.id):
        await sessions.compact(agent.id)  # only notes it for the turn's end
        when = "at the end of its running turn"
    else:
        # It can take minutes, longer than an agent waits for a reply.
        task = asyncio.create_task(_compact(call, agent), name=f"control-compact-{agent.id}")
        _background.add(task)
        task.add_done_callback(_background.discard)
        when = "now"
    return {
        "agent": agent.id,
        "compacts": when,
        "note": "`anet ctl agents.tuning` shows its context afterwards; its transcript shows a "
        "failure",
    }


async def _compact(call: Call, agent: AgentNode) -> None:
    try:
        await call.services.sessions.compact(agent.id)
    except Exception as exc:  # noqa: BLE001 - it stopped meanwhile; the policy records the rest
        log.warning("compacting %s for %s failed: %s", agent.id, call.caller.id, exc)
