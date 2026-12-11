"""What the lead of a task item is told (PLAN.md 11.17).

Every prompt stays in the lead's context and is re-read on each model call, so the texts are
dense: what the item is, who works on it, and the exact commands to report. Lead selection is
here too, since the brief and the handover lines depend on it.
"""

from __future__ import annotations

from agent_dashboard.board.models import TaskItem
from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import ROLE_RANK, AgentNode
from agent_dashboard.domain.ranks import TIER_NAMES, rank


def standing(agent: AgentNode) -> tuple[int, int]:
    """How an agent ranks for the lead: tier first, then role (manager > coordinator > plain)."""
    return rank(agent), ROLE_RANK[agent.options.role]


def pick_lead(members: list[AgentNode], pin: str | None = None) -> AgentNode | None:
    """The user's pin while it is a member, else the highest standing; ties go to the name and
    then the id, so the choice is stable."""
    if pin is not None:
        for member in members:
            if member.id == pin:
                return member
    if not members:
        return None
    return min(members, key=lambda a: (-rank(a), -ROLE_RANK[a.options.role], a.name, a.id))


def _command(item_id: str, fields: str) -> str:
    return f'anet ctl board.progress \'{{"task":"{item_id}",{fields}}}\''


def brief(item: TaskItem, lead: AgentNode, members: list[AgentNode], group_name: str | None) -> str:
    """The user prompt that hands the item to its lead."""
    others = [m for m in members if m.id != lead.id]
    team = (
        "Team: " + ", ".join(f"{m.name} ({TIER_NAMES[rank(m)]})" for m in others) + "."
        if others
        else "You work on it alone."
    )
    lines = [f"[task] {item.title}"]
    if item.description.strip():
        lines.append(item.description.strip())
    lines.append(
        f"You lead this item (board id {item.id})."
        + (f" Group: {group_name}." if group_name else "")
        + f" {team}"
    )
    if item.max_agents is not None:
        limit = f"Agent limit: {item.max_agents} in all."
        if "tasks.spawn" in effective_capabilities(lead):
            limit += " You may add agents up to it (tasks.spawn into the group)."
        lines.append(limit)
    lines += [
        "Report only steps the user would care about:",
        f"- milestone: {_command(item.id, '"milestone":"…","percent":40')}",
        f"- difficulty 1-5, once you can judge it: {_command(item.id, '"difficulty":3')}",
        f"- finished: {_command(item.id, '"state":"done"')}",
        "Blockers go through `anet blocker` as usual.",
    ]
    return "\n".join(lines)


def takeover(old: AgentNode | None) -> str:
    """First line of the brief of a lead that takes over."""
    if old is None:
        return "[task] You take over the lead of this item."
    return (
        f"[task] You take over the lead of this item from {old.name} ({old.id}); it reports its "
        "state to you."
    )


def handed_over(item: TaskItem, new: AgentNode) -> str:
    """The one line the previous lead gets."""
    return (
        f"[task] {new.name} ({new.id}) now leads {item.title!r}. Send it your state of the work "
        "(anet send) and follow its lead."
    )


def joined_note(item: TaskItem, agent: AgentNode) -> str:
    """The one line a lead gets when the user adds an agent it keeps leading."""
    return (
        f"[task] The user added {agent.name} ({agent.id}, {TIER_NAMES[rank(agent)]}) to "
        f"{item.title!r}."
    )
