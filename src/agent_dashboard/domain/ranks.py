"""Rank of an agent in the chain of command (token economy).

Three tiers, from ``options.rank`` and what the agent may do:

* ``TOP`` (2): runs the network. Managers, the orchestrator, the plumber.
* ``MID`` (1): oversees others. Coordinators, agents that read the network or other agents'
  work, and those whose ``options.rank`` says so (reviewers, repo controllers).
* ``WORKER`` (0): does the work. Anything else.

The user ranks above every agent. The tier is the highest one suggested by the role options,
the capabilities and ``options.rank``; without ``options.rank`` the name counts too. The preset
an agent started from never counts: presets only fill in these settings.
"""

from __future__ import annotations

import re

from agent_dashboard.domain.graph import AgentNode

WORKER, MID, TOP = 0, 1, 2
USER_RANK = 3
TIER_NAMES = {WORKER: "worker", MID: "mid-level", TOP: "top-level", USER_RANK: "user"}

RANKS: dict[str, int] = {"worker": WORKER, "mid": MID, "top": TOP}
# Capabilities that only overseeing roles hold.
_TOP_CAPABILITIES = {"agents.configure", "agents.delete"}
_MID_CAPABILITIES = {
    "network.read",
    "messages.scope",
    "transcripts.read",
    "skills.write",
    "attention.manage",
    "tasks.observe",
}
_NAME_RANK = [
    (re.compile(r"orchestrat|manager|plumber", re.I), TOP),
    (re.compile(r"coordinat|review|repo.?controller|skill|reporter", re.I), MID),
]
# Names that say "worker" even when they contain a mid-level word ("skill fix worker").
_WORKER_NAME = re.compile(r"\bworker\b", re.I)


def rank(agent: AgentNode) -> int:
    """The agent's tier: ``WORKER``, ``MID`` or ``TOP``."""
    tiers = [RANKS[agent.options.rank] if agent.options.rank else WORKER]
    if agent.options.manager:
        tiers.append(TOP)
    elif agent.options.coordinator:
        tiers.append(MID)
    caps = set(agent.capabilities)
    if caps & _TOP_CAPABILITIES:
        tiers.append(TOP)
    elif caps & _MID_CAPABILITIES:
        tiers.append(MID)
    if agent.options.rank is None and not _WORKER_NAME.search(agent.name):
        for pattern, tier in _NAME_RANK:
            if pattern.search(agent.name):
                tiers.append(tier)
                break
    return max(tiers)


def sender_rank(sender: str, nodes: dict, user: str = "user") -> int | None:
    """Rank of a message sender: ``USER_RANK`` for the user, ``None`` for unknown nodes."""
    if sender == user:
        return USER_RANK
    node = nodes.get(sender)
    return rank(node) if isinstance(node, AgentNode) else None
