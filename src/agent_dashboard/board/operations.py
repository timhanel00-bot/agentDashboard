"""Control operations behind ``anet ctl board.*`` (PLAN.md 11.17).

``board.list``, ``board.raise`` and ``board.describe`` need ``tasks.observe`` (which counts only
with ``transcripts.read``). ``board.progress`` needs no capability: the lead of a running item
reports on it, and observers note milestones of items in their scope. Every operation sees only
the caller's project, and items that touch the caller's scope.

Agents write what the board shows the user, so the limits are tight: short milestones, at most
one per item and caller every ten minutes, a few raised items per hour, and nothing the user
wrote is ever overwritten.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from agent_dashboard.board.models import OPEN_STATES, USER, TaskItem
from agent_dashboard.board.service import LEADS, BoardService
from agent_dashboard.capabilities.operations import Args, Call, clip, find_agent, operation
from agent_dashboard.capabilities.registry import (
    ControlDenied,
    ControlError,
    effective_capabilities,
)
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.events import now_iso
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


@operation(
    "board.raise",
    OBSERVE,
    "Put work that runs in manual mode on the Tasks board: an abstract goal and the agents in "
    "your scope that work on it. Not for work that already has an item.",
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
        order=(max(orders) + 1) if orders else 0,
        created_at=now,
        started_at=now,
    )
    board.save(item)
    return {"task": item.id, "title": item.title, "agents": agents}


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
