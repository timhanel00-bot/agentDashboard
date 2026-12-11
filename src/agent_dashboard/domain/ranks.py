"""Rank of an agent in the chain of command (token economy).

Three tiers, guessed from what an agent is rather than set by hand:

* ``TOP`` (2): runs the network. Managers, the orchestrator, the plumber.
* ``MID`` (1): oversees others. Coordinators, reviewers, the RepoController, the skill
  manager, the reporter.
* ``WORKER`` (0): does the work. Workers, CI fix, benchmark and anything not recognised.

The user ranks above every agent. The heuristic looks at, in order: the role options, the
preset the agent was made from, its capabilities, and finally its name, and takes the highest
tier any of them suggests.
"""

from __future__ import annotations

import re

from agent_dashboard.domain.graph import AgentNode

WORKER, MID, TOP = 0, 1, 2
USER_RANK = 3
TIER_NAMES = {WORKER: "worker", MID: "mid-level", TOP: "top-level", USER_RANK: "user"}

_PRESET_RANK = {
    "orchestrator": TOP,
    "manager": TOP,
    "plumber": TOP,
    "coordinator": MID,
    "reviewer": MID,
    "repo-controller": MID,
    "skill-manager": MID,
    "reporter": MID,
}
# Capabilities that only overseeing roles hold.
_TOP_CAPABILITIES = {"agents.configure", "agents.delete"}
_MID_CAPABILITIES = {
    "network.read",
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
    tiers = [WORKER]
    if agent.options.manager:
        tiers.append(TOP)
    elif agent.options.coordinator:
        tiers.append(MID)
    preset = (agent.preset or "").strip().lower()
    if preset in _PRESET_RANK:
        tiers.append(_PRESET_RANK[preset])
    caps = set(agent.capabilities)
    if caps & _TOP_CAPABILITIES:
        tiers.append(TOP)
    elif caps & _MID_CAPABILITIES:
        tiers.append(MID)
    if not preset and not _WORKER_NAME.search(agent.name):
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
