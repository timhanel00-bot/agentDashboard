"""The capability table of PLAN.md section 6.1, the roles of 11.6 and the control errors of 11.1.

How capabilities and roles combine (PLAN.md 6.1):

* A manager holds ``MANAGER_CAPABILITIES`` by its role, on top of its own capabilities.
* A coordinator holds ``COORDINATOR_CAPABILITIES`` by its role. One that is not a manager
  never uses ``CHANGE_CAPABILITIES``, even when its own list names them: it messages across
  its scope and changes nothing.
* Everyone else uses exactly the capabilities it holds.
* An *option* (``OPTION_OF``) widens another capability and counts only together with it. It is
  off until the user switches it on: no agent hands one out that it does not hold itself, the
  orchestrator included. Any agent can be given any option; no preset is special.
* A capability in ``REQUIRES`` counts only together with its base too, but it is no option:
  agents hand it on like any other capability.
* A *user-granted* capability (``USER_GRANTED``) is off by default too. Only the user grants it:
  no agent hands it out, not even one that holds it, and no agent spawns a preset that carries
  it. ``may_hand_out`` is the one question for all of this. Its options are user-granted as
  well, and an agent that lacks one is not told to ask for it: the base works without.

An orchestrator (a manager at level 0, ``is_orchestrator``) may hand out any capability but the
options and the user-granted ones, and manage agents holding any, so it can create every role but
another level-0 manager. It does not use the capabilities it lacks: the roles it creates do that
work.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_dashboard.domain.graph import AgentNode

CAPABILITIES: dict[str, str] = {
    "network.read": "List nodes, groups, channels, agent states and attention items.",
    "messages.scope": (
        "Message every agent and group in your scope, channel or not (anet send, open, broadcast)."
    ),
    "tasks.spawn": (
        "Create agents from presets and groups, start and stop agents, and delegate a prompt to "
        "them."
    ),
    "channels.manage": "Add and delete edges (message channels) between nodes.",
    "agents.configure": (
        "Change another agent's options, instructions, skills and capabilities "
        "(never its own, and never granting a capability the caller lacks)."
    ),
    "agents.tune": (
        "Choose the model and thinking level of the agents in your scope, see how full their "
        "context is and compact it (agents.tuning, agents.tune, agents.compact). The provider "
        "stays the user's."
    ),
    "agents.delete": (
        "Delete agents and groups (a group with everything inside); never yourself or a node "
        "that holds more than you."
    ),
    "presets.configure": (
        "Create, change and delete presets, the starting values of new agents: name, "
        "instructions, skills, capabilities and options, never more than you could hand out. "
        "Agents that exist keep their settings. Only the user grants it."
    ),
    "skills.read": "Read the shared skill repository and its history.",
    "skills.write": "Add and edit skills; every change is a recorded revision.",
    "transcripts.read": "Read other agents' transcripts, event logs and messages.",
    "attention.manage": "List and resolve attention items (blockers, questions, permissions).",
    "tasks.observe": (
        "Note task items and their progress on the Tasks board for the agents in your scope."
    ),
    "repos.manage": (
        "Read every repo of your project from its forge (fetch, CI results, pull and merge "
        "requests, with the user's token). For the repos of your level and below also drop "
        "handed-in branches and hand them (and bundles made by repo commands) over to your "
        "level and below. Writes nothing on the forge."
    ),
    "repos.configure": (
        "Dashboard internal: add, edit and remove the project's entries in the Repos view (URL, "
        "branches, where pull requests go, the forge account); nothing changes on the forge."
    ),
    "repos.publish": "Request pushes and branch deletions. Repeat fast-forwards need a route.",
    "repos.create": (
        "Create repositories on GitHub or GitLab with this machine's token; the user approves each."
    ),
    "repos.archive": "Archive or unarchive forge repositories; the user approves each.",
    "repos.delete": "Delete forge repositories for good; the user approves each.",
    "repos.pr": "Open pull or merge requests and edit their title, text and target.",
    "repos.close": "Close pull or merge requests without merging them.",
    "repos.comment": "Comment on pull or merge requests.",
    "repos.approve": "Approve pull or merge requests in the user's name.",
    "repos.automerge": (
        "Switch on auto-merge: the forge merges once its checks pass, at once if they have."
    ),
    "repos.merge": "Merge pull or merge requests.",
    "tasks.command": (
        "Command an agent in your scope: cancel what it is doing and run your prompt next. "
        "Only the user grants it."
    ),
    "bridges.spawn": (
        "Ask the host to open offered compute bridges for agents in your scope and to add or "
        "remove environments; without an option the user approves every request. Closes them "
        "without asking."
    ),
    "bridges.manage": (
        "Open and close offered bridges without asking each time, after one approval per "
        "machine. Adding and removing environments still asks every time."
    ),
    "bridges.inspect": (
        "Own access to every environment offered in your scope, on machines you have approval "
        "for. Has an effect only together with bridges.manage."
    ),
    "folders.request": (
        "Ask for folders of a Slurm cluster for your jobs there; the user or an agent holding "
        "folders.approve decides on each."
    ),
    "folders.approve": (
        "Approve or deny the folder requests of other agents in your scope and take folders away "
        "again; never your own requests. Only the user grants it."
    ),
}

# Options and the capability each one widens (module docstring).
OPTION_OF: dict[str, str] = {
    "agents.tune": "agents.configure",
    "repos.configure": "repos.manage",
    "repos.publish": "repos.manage",
    "repos.create": "repos.manage",
    "repos.archive": "repos.manage",
    "repos.delete": "repos.manage",
    "repos.pr": "repos.manage",
    "repos.close": "repos.manage",
    "repos.comment": "repos.manage",
    "repos.approve": "repos.manage",
    "repos.automerge": "repos.manage",
    "repos.merge": "repos.manage",
    "bridges.manage": "bridges.spawn",
    "bridges.inspect": "bridges.spawn",
    "folders.approve": "folders.request",
}

# Capabilities that work only together with another one. Unlike an option, any agent may hand
# one on that holds it (an orchestrator spawns a reporter that observes tasks), but it counts
# only while its base is held: ``tasks.observe`` judges progress from transcripts.
REQUIRES: dict[str, str] = {"tasks.observe": "transcripts.read"}

# Capabilities that only the user grants (module docstring).
USER_GRANTED: frozenset[str] = frozenset(
    {
        "bridges.spawn",
        "bridges.manage",
        "bridges.inspect",
        "folders.approve",
        "tasks.command",
        "presets.configure",
    }
)


# What options.coordinator implies, and options.manager on top of it (PLAN.md 11.6).
COORDINATOR_CAPABILITIES: frozenset[str] = frozenset({"messages.scope"})
MANAGER_CAPABILITIES: frozenset[str] = COORDINATOR_CAPABILITIES | {
    "network.read",
    "tasks.spawn",
    "agents.configure",
    "agents.delete",
    "channels.manage",
}
# Capabilities that change the network (agents, groups, channels): a coordinator never uses
# them. ``skills.write`` is not one of them: it edits the skill repository (with history), so a
# coordinator that also runs skill upkeep keeps it when it is granted explicitly.
CHANGE_CAPABILITIES: frozenset[str] = frozenset(
    {"tasks.spawn", "agents.configure", "agents.tune", "agents.delete", "channels.manage"}
)


def effective_capabilities(agent: AgentNode) -> set[str]:
    """The capabilities an agent can use: its own, adjusted by its role (module docstring)."""
    held = set(agent.capabilities)
    # A manager holds the base of an option by its role.
    bases = held | MANAGER_CAPABILITIES if agent.options.manager else held
    held -= {option for option, base in OPTION_OF.items() if base not in bases}
    held -= {cap for cap, base in REQUIRES.items() if base not in held}
    if agent.options.manager:
        return held | MANAGER_CAPABILITIES
    if agent.options.coordinator:
        return (held | COORDINATOR_CAPABILITIES) - CHANGE_CAPABILITIES
    return held


def reaches_scope(agent: AgentNode) -> bool:
    """Whether the agent may message anything in its scope without a drawn channel."""
    return "messages.scope" in effective_capabilities(agent)


def is_orchestrator(agent: AgentNode) -> bool:
    """A manager at level 0 (module docstring)."""
    return agent.options.manager and agent.parent is None


def may_hand_out(agent: AgentNode, capability: str) -> bool:
    """Whether ``agent`` may give ``capability`` to another agent (``agents.configure``, or
    ``tasks.spawn`` of a preset that carries it): never a user-granted one; what it can use
    itself; and, for an orchestrator, anything but an option (module docstring)."""
    if capability in USER_GRANTED:
        return False
    if capability in effective_capabilities(agent):
        return True
    return is_orchestrator(agent) and capability not in OPTION_OF


class ControlDenied(Exception):  # noqa: N818 - name fixed by PLAN.md 11.1
    """The caller lacks the capability, or a rule of section 6.1 forbids the request."""


class ControlError(Exception):
    """The request is invalid or failed; the message tells the agent what to fix."""
