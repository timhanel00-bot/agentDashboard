"""Control operations behind ``anet ctl board.*`` (PLAN.md 11.17).

``board.list``, ``board.raise``, ``board.describe``, ``board.group``, ``board.rate`` and
``board.history`` need ``tasks.observe`` (which counts only with ``transcripts.read``). The
orchestrator holds it, so it rates items and reads the log book. Every item an agent raises
lives in a group, as items the user assigns do: one the caller names, the team's own, or a new
one named after the item, into which the caller moves the agents beside it when it may manage
them.
``board.progress`` needs no capability: the lead of a running item reports on it, and observers
note milestones of items in their scope. Every operation sees only the caller's project, and
items that touch the caller's scope.

Agents write what the board shows the user, so the limits are tight: short milestones, at most
one per item and caller every ten minutes, a few raised items per hour, and nothing the user
wrote is ever overwritten.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field

from agent_dashboard.board.models import OPEN_STATES, USER, TaskItem
from agent_dashboard.board.service import LEADS, BoardService, group_name
from agent_dashboard.capabilities.operations import (
    Args,
    Call,
    check_target,
    clip,
    find_agent,
    find_node,
    operation,
)
from agent_dashboard.capabilities.registry import (
    ControlDenied,
    ControlError,
    effective_capabilities,
)
from agent_dashboard.domain.graph import AgentNode, GroupNode, Position
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphState, free_name
from agent_dashboard.store import new_id

OBSERVE = "tasks.observe"
MILESTONE_CHARS = 280
MILESTONE_EVERY_S = 600
MAX_OBSERVED = 20
RAISES_PER_HOUR = 6


def observes(agent: AgentNode) -> bool:
    return OBSERVE in effective_capabilities(agent)


def reports(agent: AgentNode) -> bool:
    """Who ``board.progress`` is for: leads of running items and observers."""
    return agent.id in LEADS or observes(agent)


def _service(call: Call) -> BoardService:
    return call.service("board")


def _item(call: Call, ref: str) -> TaskItem:
    """An item of the caller's project that touches its scope (else as if it did not exist)."""
    board = _service(call)
    try:
        item = board.get(ref)
    except Exception:  # noqa: BLE001 - NotFound; the message below is the same either way
        item = None
    state = call.state()
    if (
        item is None
        or item.project != call.caller.project
        or not (item.lead == call.caller.id or board.in_reach(item, state, call.caller.id))
    ):
        raise ControlError(f"no task item {ref!r} in your scope; `anet ctl board.list` lists them")
    return item


def _agents(call: Call, refs: list[str]) -> list[str]:
    state = call.state()
    scope = state.scope(call.caller.id)
    ids: list[str] = []
    for ref in refs:
        agent = find_agent(state, ref)
        if agent.id not in scope:
            raise ControlDenied(f"{agent.name} is outside your scope")
        if agent.id not in ids:
            ids.append(agent.id)
    return ids


class NoArgs(Args):
    pass


GROUP_FIELD = Field(
    None,
    max_length=200,
    description="id or name of a group in your scope that carries no open item, to hold it",
)
PARENT_FIELD = Field(
    None,
    max_length=200,
    description="group to create the item's group in, e.g. one for the whole effort "
    "(default: beside you)",
)


def _scoped_group(call: Call, state: GraphState, ref: str) -> GroupNode:
    group = find_node(state, ref, "group")
    if not isinstance(group, GroupNode):
        raise ControlError(f"{ref!r} is an agent, not a group")
    if group.id != call.caller.parent and group.id not in state.scope(call.caller.id):
        raise ControlDenied(f"group {group.name!r} is outside your scope")
    return group


def _may_move(call: Call, state: GraphState, agent: AgentNode) -> bool:
    if "tasks.spawn" not in effective_capabilities(call.caller):
        return False
    try:
        check_target(call, state, agent, "move")
    except ControlDenied:
        return False
    return True


def _place(
    call: Call, item: TaskItem, group_ref: str | None, parent_ref: str | None
) -> dict[str, Any]:
    """Give ``item`` its group (PLAN.md 11.17): the named one, else the group that holds
    exactly its team when that carries no open item, else a new group named after the item.
    Into a new group go the members beside it that the caller may manage (``tasks.spawn``); the
    others stay where they are and count as members from outside."""
    board = _service(call)
    state = call.state()

    def free(group: GroupNode) -> bool:
        carrier = board.open_item_of_group(group.id)
        return carrier is None or carrier.id == item.id

    if group_ref is not None:
        group = _scoped_group(call, state, group_ref)
        if not free(group):
            carrier = board.open_item_of_group(group.id)
            raise ControlError(
                f"group {group.name!r} already carries {carrier.title!r}; name another group or "
                "leave out 'group' to get a new one"
            )
        item.group, item.created_group = group.id, False
        return {"id": group.id, "name": group.name, "created": False, "moved": []}
    agents = [a for a in (state.nodes.get(i) for i in item.agents) if isinstance(a, AgentNode)]
    parents = {a.parent for a in agents}
    if parent_ref is None and len(parents) == 1 and None not in parents:
        shared = state.nodes.get(next(iter(parents)))
        if (
            isinstance(shared, GroupNode)
            and shared.id != call.caller.parent
            and set(state.descendant_agents(shared.id)) == {a.id for a in agents}
            and free(shared)
        ):
            item.group, item.created_group = shared.id, False
            return {"id": shared.id, "name": shared.name, "created": False, "moved": []}
    parent = call.caller.parent
    if parent_ref is not None:
        parent = _scoped_group(call, state, parent_ref).id
    movable = [a for a in agents if a.parent == parent and _may_move(call, state, a)]
    siblings = state.children(parent, call.caller.project if parent is None else None)
    name = free_name(group_name(item.title), {n.name for n in siblings})
    base = call.caller.position if parent == call.caller.parent else Position()
    position = Position(
        x=base.x + 260 * (1 + len(siblings) % 4), y=base.y + 160 * (len(siblings) // 4)
    )
    if movable:
        position = movable[0].position.model_copy()

    def apply(s: GraphState) -> str:
        node = GroupNode(
            id=new_id(), name=name, parent=parent, position=position, project=call.caller.project
        )
        s.add_node(node)
        for agent in movable:
            s.move(agent.id, node.id, s.free_slot(node.id))
        return node.id

    item.group, item.created_group = call.services.graph.mutate(apply), True
    return {"id": item.group, "name": name, "created": True, "moved": [a.name for a in movable]}


def _preset_named(call: Call, agent_ids: list[str]) -> list[str]:
    """Agents still called after their preset ("Worker (Small) 2"): nobody can tell their
    part from that name."""
    state = call.state()
    presets = call.service("presets")
    named = []
    for agent_id in agent_ids:
        agent = state.nodes.get(agent_id)
        if not isinstance(agent, AgentNode) or agent.preset is None:
            continue
        preset = presets.find(agent.preset, agent.project)
        if preset is not None and agent.name.casefold().startswith(preset.name.casefold()):
            named.append(agent.name)
    return named


def _naming_note(call: Call, agent_ids: list[str]) -> dict[str, Any]:
    named = _preset_named(call, agent_ids)
    if not named:
        return {}
    return {
        "rename": named,
        "note": "these agents still carry their preset's name; give each the name of its part "
        'with agents.configure {"node": "<name>", "name": "<part>"}',
    }


@operation(
    "board.list",
    OBSERVE,
    "Open task items of your project that touch your scope: state, team, lead, progress, last "
    "milestone, and whether one lacks a description.",
    NoArgs,
)
async def board_list(call: Call, args: NoArgs) -> dict[str, Any]:
    board = _service(call)
    state = call.state()
    tasks = []
    for item in board.items():
        if item.state not in OPEN_STATES or item.project != call.caller.project:
            continue
        if not board.in_reach(item, state, call.caller.id):
            continue
        members = board.members(item, state)
        lead = state.nodes.get(item.lead) if item.lead else None
        tasks.append(
            {
                "id": item.id,
                "title": item.title,
                "state": item.state,
                "origin": item.origin,
                "description": clip(item.description, 300),
                "no_description": not item.description.strip(),
                "members": [m.name for m in members],
                "lead": lead.name if lead is not None else None,
                "difficulty": item.difficulty,
                "priority": item.priority,
                "progress": item.progress,
                "last_milestone": item.milestones[-1].text if item.milestones else None,
            }
        )
    return {"tasks": tasks}


class RaiseArgs(Args):
    title: str = Field(min_length=3, max_length=120, description="short name of the goal")
    goal: str = Field(min_length=3, max_length=2000, description="what the work is for")
    agents: list[str] = Field(
        min_length=1, max_length=16, description="ids or names of the agents working on it"
    )
    difficulty: int | None = Field(None, ge=1, le=5, description="1 (small) to 5 (large)")
    priority: int | None = Field(None, ge=1, le=5, description="1 (low) to 5 (urgent)")
    group: str | None = GROUP_FIELD
    parent: str | None = PARENT_FIELD


@operation(
    "board.raise",
    OBSERVE,
    "Put work that runs in manual mode on the Tasks board: an abstract goal and the agents in "
    "your scope that work on it. It lives in a group: the team's own, the one you name, or a "
    "new one named after it, into which the agents beside it move. Not for work that already "
    "has an item.",
    RaiseArgs,
)
async def board_raise(call: Call, args: RaiseArgs) -> dict[str, Any]:
    board = _service(call)
    caller = call.caller
    agents = _agents(call, args.agents)
    state = call.state()
    open_items = [
        i for i in board.items() if i.state in OPEN_STATES and i.project == caller.project
    ]
    title = args.title.strip()
    for item in open_items:
        same_title = item.title.casefold() == title.casefold()
        same_team = {m.id for m in board.members(item, state)} == set(agents)
        if same_title or same_team:
            raise ControlError(
                f"task item {item.id} ({item.title!r}) already covers this "
                f"({'same title' if same_title else 'same agents'}). Note progress with "
                "board.progress, or improve its text with board.describe."
            )
    if sum(i.origin == "observed" for i in open_items) >= MAX_OBSERVED:
        raise ControlError(
            f"the project already has {MAX_OBSERVED} open observed items; the user closes them. "
            "Note progress on those instead."
        )
    if not board.may_raise(caller.id, RAISES_PER_HOUR):
        raise ControlError(
            f"you raised {RAISES_PER_HOUR} items within the last hour; only clear, lasting goals "
            "belong on the board. Try again later."
        )
    orders = [i.order for i in board.items()]
    now = now_iso()
    item = TaskItem(
        id=new_id(),
        title=title,
        description=args.goal.strip(),
        description_by=caller.id,
        title_by=caller.id,
        origin="observed",
        created_by=caller.id,
        project=caller.project,
        agents=agents,
        state="running",
        difficulty=args.difficulty,
        difficulty_by=caller.id if args.difficulty is not None else None,
        priority=args.priority,
        priority_by=caller.id if args.priority is not None else None,
        order=(max(orders) + 1) if orders else 0,
        created_at=now,
        started_at=now,
    )
    group = _place(call, item, args.group, args.parent)
    board.save(item)
    return {
        "task": item.id,
        "title": item.title,
        "agents": agents,
        "group": group,
        **_naming_note(call, agents),
    }


class GroupArgs(Args):
    task: str = Field(min_length=1, max_length=64, description="task item id")
    group: str | None = GROUP_FIELD
    parent: str | None = PARENT_FIELD


@operation(
    "board.group",
    OBSERVE,
    "Give an open item that has no group one, as board.raise does: the team's own group, the "
    "one you name, or a new one named after it.",
    GroupArgs,
)
async def board_group(call: Call, args: GroupArgs) -> dict[str, Any]:
    item = _item(call, args.task)
    if item.state not in OPEN_STATES:
        raise ControlError(f"{item.title!r} is {item.state}; only open items get a group")
    if item.group is not None:
        name = getattr(call.state().nodes.get(item.group), "name", item.group)
        raise ControlError(f"{item.title!r} already lives in group {name!r}")
    group = _place(call, item, args.group, args.parent)
    _service(call).save(item)
    return {"task": item.id, "group": group, **_naming_note(call, item.agents)}


class DescribeArgs(Args):
    task: str = Field(min_length=1, max_length=64, description="task item id")
    title: str | None = Field(None, min_length=3, max_length=120)
    description: str | None = Field(None, min_length=3, max_length=2000)
    agents: list[str] | None = Field(
        None, min_length=1, max_length=16, description="observed items: who works on it"
    )
    difficulty: int | None = Field(None, ge=1, le=5)


@operation(
    "board.describe",
    OBSERVE,
    "Write the title, description, agents or difficulty of an observed item, or the "
    "description of an item that has none. What the user wrote stays.",
    DescribeArgs,
)
async def board_describe(call: Call, args: DescribeArgs) -> dict[str, Any]:
    item = _item(call, args.task)
    caller = call.caller
    if item.origin != "observed" and item.description.strip():
        raise ControlError(
            f"{item.title!r} has a description; note progress with board.progress instead"
        )
    changed: list[str] = []
    kept: list[str] = []
    if args.title is not None:
        if item.title_by == USER:
            kept.append("title")
        else:
            item.title, item.title_by = args.title.strip(), caller.id
            changed.append("title")
    if args.description is not None:
        if item.description_by == USER and item.description.strip():
            kept.append("description")
        else:
            item.description, item.description_by = args.description.strip(), caller.id
            changed.append("description")
    if args.difficulty is not None:
        if item.difficulty_by == USER:
            kept.append("difficulty")
        else:
            item.difficulty, item.difficulty_by = args.difficulty, caller.id
            changed.append("difficulty")
    if args.agents is not None:
        if item.origin != "observed":
            raise ControlError(
                "only an observed item's agents can be changed; the user staffs the others"
            )
        item.agents = _agents(call, args.agents)
        changed.append("agents")
    if changed:
        _service(call).save(item)
    result: dict[str, Any] = {"task": item.id, "changed": changed}
    if kept:
        result["kept"] = kept
        result["note"] = "the user wrote these; they stay as they are"
    return result


class RateArgs(Args):
    task: str = Field(min_length=1, max_length=64, description="task item id")
    difficulty: int | None = Field(None, ge=1, le=5, description="1 (small) to 5 (large)")
    priority: int | None = Field(None, ge=1, le=5, description="1 (low) to 5 (urgent)")


@operation(
    "board.rate",
    OBSERVE,
    "Rate an open item's difficulty and priority, which the board shows on its card. What the "
    "user rated stays.",
    RateArgs,
)
async def board_rate(call: Call, args: RateArgs) -> dict[str, Any]:
    item = _item(call, args.task)
    if item.state not in OPEN_STATES:
        raise ControlError(f"{item.title!r} is {item.state}; only open items are rated")
    if args.difficulty is None and args.priority is None:
        raise ControlError("give a difficulty, a priority or both")
    changed: list[str] = []
    kept: list[str] = []
    for key, value in (("difficulty", args.difficulty), ("priority", args.priority)):
        if value is None:
            continue
        if getattr(item, f"{key}_by") == USER:
            kept.append(key)
        else:
            setattr(item, key, value)
            setattr(item, f"{key}_by", call.caller.id)
            changed.append(key)
    if changed:
        _service(call).save(item)
    result: dict[str, Any] = {"task": item.id, "changed": changed}
    if kept:
        result["kept"] = kept
        result["note"] = "the user rated these; they stay as they are"
    return result


class HistoryArgs(Args):
    search: str | None = Field(None, max_length=200, description="regular expression, case ignored")
    limit: int = Field(20, ge=1, le=100)


@operation(
    "board.history",
    OBSERVE,
    "The log book of your project: finished items, newest first, with their goal, team and "
    "last milestones. Look here before raising work that may have been done.",
    HistoryArgs,
)
async def board_history(call: Call, args: HistoryArgs) -> dict[str, Any]:
    try:
        page = _service(call).log(call.caller.project, args.search, args.limit)
    except re.error as exc:
        raise ControlError(f"not a regular expression: {exc}") from exc
    return {
        "total": page.total,
        "entries": [
            {
                "id": e.id,
                "title": e.title,
                "done_at": e.done_at,
                "goal": clip(e.description, 300),
                "team": [m.name for m in e.members],
                "difficulty": e.difficulty,
                "priority": e.priority,
                "milestones": [m.text for m in e.milestones[-3:]],
            }
            for e in page.entries
        ],
    }


class ProgressArgs(Args):
    task: str = Field(min_length=1, max_length=64, description="task item id")
    milestone: str | None = Field(
        None, min_length=3, max_length=MILESTONE_CHARS, description="a step the user would name"
    )
    percent: int | None = Field(None, ge=0, le=100, description="how far the whole item is")
    difficulty: int | None = Field(None, ge=1, le=5, description="1 (small) to 5 (large)")
    state: Literal["done"] | None = Field(None, description="done: the item goes to review")


@operation(
    "board.progress",
    None,
    "Report on a task item you lead (or observe, with tasks.observe): a milestone, percent, "
    "difficulty, or state done (the user then reviews and closes it).",
    ProgressArgs,
    available=reports,
)
async def board_progress(call: Call, args: ProgressArgs) -> dict[str, Any]:
    caller = call.caller
    board = _service(call)
    is_lead = False
    try:
        candidate = board.get(args.task)
        is_lead = candidate.lead == caller.id and candidate.project == caller.project
    except Exception:  # noqa: BLE001 - unknown items are refused below
        pass
    if not is_lead and not observes(caller):
        raise ControlDenied(
            "board.progress is for the lead of a task item and for agents with tasks.observe; "
            "tell your lead instead"
        )
    item = _item(call, args.task)
    if item.state not in ("running", "review"):
        raise ControlError(f"{item.title!r} is {item.state}; nothing to report on")
    if (
        args.milestone is None
        and args.percent is None
        and args.difficulty is None
        and not args.state
    ):
        raise ControlError("give a milestone, percent, difficulty or state")
    if args.state == "done" and not (is_lead or (item.origin == "observed" and item.lead is None)):
        raise ControlDenied("only the item's lead reports it done; tell the lead what you saw")
    if args.milestone is not None:
        since = board.last_note_by(item, caller.id)
        if since is not None and since < MILESTONE_EVERY_S:
            raise ControlError(
                "you noted a milestone on this item less than 10 minutes ago; only bigger steps "
                "count. Fold this one into the next."
            )
    result: dict[str, Any] = {"task": item.id}
    board.note_progress(item, caller.id, (args.milestone or "").strip() or None, args.percent)
    if args.difficulty is not None:
        if item.difficulty_by == USER:
            result["note"] = "the user set the difficulty; it stays"
        else:
            item.difficulty, item.difficulty_by = args.difficulty, caller.id
    if args.state == "done":
        item.state = "review"
        result["note"] = "the item is in review; the user closes it"
        if board.ask_cleanup(item, caller.id):
            result["cleanup"] = (
                "the user was asked whether to remove the item's team (its agents, group and "
                "channels). Do not delete agents yourself for that; the user decides."
            )
    view = board.save(item)
    result.update({"state": view.state, "progress": view.progress})
    return result
