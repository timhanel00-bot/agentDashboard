"""Asking the user for a switched-off capability option (PLAN.md 6.1).

An option (``registry.OPTION_OF``) widens a capability the agent already holds and is off until
the user switches it on. When an agent needs one for its work, the host shows the user which one,
once: an attention item of kind ``option`` with a button that switches it on. Leaving it off is
an answer too, so a resolved item is not raised again. When the option comes on, the agent is
told and the item is resolved, whichever way the user did it.
"""

from __future__ import annotations

import logging
from typing import Any

from agent_dashboard.capabilities.registry import (
    CAPABILITIES,
    OPTION_OF,
    effective_capabilities,
)
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.graph.core import NotFound

log = logging.getLogger(__name__)
KIND = "option"


def _tag(option: str) -> str:
    return f"[option {option}]"


def ask_for(services: Any, agent: AgentNode, option: str) -> str:
    """Tell the user that ``agent`` needs ``option``; returns what to tell the agent."""
    off = f"{option} is switched off for you"
    try:
        attention = services.get("attention")
    except LookupError:
        return f"{off}; the user can switch it on in your settings (Capabilities)."
    asked = [
        item
        for item in attention.list(open_only=False, agent=agent.id)
        if item.kind == KIND and item.summary.endswith(_tag(option))
    ]
    if any(item.resolved_at is None for item in asked):
        return f"{off}. The user was already asked to switch it on; you get a message when it is."
    if asked:
        return (
            f"{off}. The user was asked before and it is off, so they are not asked again. If "
            "they explicitly want this from you, tell them to switch it on in your settings "
            "(Capabilities)."
        )
    attention.raise_item(
        agent.id,
        KIND,
        f"{agent.name} needs an option that is switched off: {CAPABILITIES[option]} {_tag(option)}",
    )
    return (
        f"{off}. The user now sees this with a button to switch it on, and you get a message "
        "when they do. Do not raise a blocker for it and do not retry before that; go on with "
        "other work."
    )


def on_node_updated(services: Any, event: Any) -> None:
    data = event.data if isinstance(event.data, dict) else {}
    agent_id = data.get("id")
    if event.type != "node.updated" or data.get("kind") != "agent" or not agent_id:
        return
    try:
        attention = services.get("attention")
        items = [i for i in attention.list(agent=agent_id) if i.kind == KIND]
        if not items:
            return
        agent = services.graph.get_agent(agent_id)
    except (LookupError, NotFound):
        return
    held = effective_capabilities(agent)
    for item in items:
        option = next((o for o in OPTION_OF if item.summary.endswith(_tag(o))), None)
        if option not in held:
            continue
        attention.resolve(item.id)
        try:
            services.get("messaging").send(
                "user",
                agent_id,
                f"[options] {option} is switched on for you: {CAPABILITIES[option]} Go on with "
                "what needed it; `anet ctl control.list` shows its operations.",
                project=agent.project,
            )
        except Exception as exc:  # noqa: BLE001 - a note must never fail the change
            log.info("option note to %s not delivered: %s", agent_id, exc)
