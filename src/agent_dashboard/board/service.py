"""The ``board`` service: task items, their lifecycle and their views (PLAN.md 11.17).

An item starts in To do, is assigned to a project (a group is created for it, or an existing
group adopted), gets agents and starts: every member is started and the brief goes to the lead,
the member that ranks highest. Membership is derived: the agents in the group's subtree plus
``agents``. Only explicit calls (``joined``, ``start``, ``tell``, ...) start agents or prompt
them; agents that an agent spawns, or nodes the user drags on the canvas, change who is a
member but never trigger anything.

Events: ``board.updated`` (a ``TaskView``) and ``board.deleted`` ``{id}``. Graph, agent state,
attention, message and usage events republish the views they touch, debounced.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from agent_dashboard.board import brief
from agent_dashboard.board.models import (
    OPEN_STATES,
    USER,
    Board,
    BoardGroup,
    BoardProject,
    CleanupAsk,
    CleanupPlan,
    LogEntry,
    LogMember,
    LogPage,
    Milestone,
    TaskItem,
    TaskMember,
    TaskMetrics,
    TaskView,
    WarningCode,
)
from agent_dashboard.board.tokens import TokenEstimate
from agent_dashboard.capabilities.registry import ControlError, reaches_scope
from agent_dashboard.domain.graph import LIVE_STATES, AgentNode, GroupNode, Position
from agent_dashboard.domain.ranks import TIER_NAMES, rank
from agent_dashboard.events import Event, now_iso
from agent_dashboard.graph.core import GraphError, GraphState, NotFound, free_name
from agent_dashboard.sessions.service import SessionError
from agent_dashboard.store import dumps, new_id

if TYPE_CHECKING:
    from agent_dashboard.services import Services

log = logging.getLogger(__name__)

# Agents that lead a running item now. ``Operation.available`` gets only the agent, so the
# service keeps this set for ``control.list`` to offer ``board.progress`` to leads.
LEADS: set[str] = set()

DEBOUNCE_S = 0.4
GROUP_NAME_CHARS = 40
# A new group stands this far right of the rightmost top-level node.
GROUP_GAP_X = 360
KEEP_MILESTONES = 20


class BoardConflict(Exception):
    """The request does not fit the item's state (HTTP 409)."""


class NeedsConfirm(Exception):
    """Answered with 409 and ``needs_confirm`` until the user agreed to the message."""


def group_name(title: str) -> str:
    """A group name from a title: its first words, at most ``GROUP_NAME_CHARS`` characters."""
    text = re.sub(r"\s+", " ", title).strip()
    if len(text) > GROUP_NAME_CHARS:
        cut = text[:GROUP_NAME_CHARS].rsplit(" ", 1)[0]
        text = (cut or text[:GROUP_NAME_CHARS]).rstrip(" .,;:-")
    return text or "Task"


@dataclass
class _Context:
    """What every view of one refresh shares: one graph load and one query each."""

    state: GraphState
    attention: dict[str, int] = field(default_factory=dict)
    messages: dict[str, int] = field(default_factory=dict)
    # agent -> ids of the open items it is a member of
    open_of: dict[str, list[str]] = field(default_factory=dict)


class BoardService:
    def __init__(self, services: Services, clock: Callable[[], float] = time.time) -> None:
        self.services = services
        self.store = services.store
        self.clock = clock
        self.tokens = TokenEstimate(services.store)
        # id -> JSON of the view last published, so a refresh publishes only what changed.
        self._published: dict[str, str] = {}
        self._flush_at: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Task] = set()
        # agent -> clock times of the items it raised (board.raise is limited per hour)
        self._raised: dict[str, list[float]] = {}
        self._refresh_leads()

    # ------------------------------------------------------------------ storage

    def get(self, item_id: str) -> TaskItem:
        row = self.store.query_one("SELECT data FROM board_tasks WHERE id=?", [item_id])
        if row is None:
            raise NotFound(f"unknown task item {item_id}")
        return TaskItem.model_validate_json(row["data"])

    def items(self) -> list[TaskItem]:
        rows = self.store.query("SELECT data FROM board_tasks ORDER BY ord, rowid")
        return [TaskItem.model_validate_json(r["data"]) for r in rows]

    def _write(self, item: TaskItem) -> None:
        self.store.execute(
            "INSERT INTO board_tasks(id, project, grp, state, ord, data) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET project=excluded.project, grp=excluded.grp, "
            "state=excluded.state, ord=excluded.ord, data=excluded.data",
            [
                item.id,
                item.project,
                item.group,
                item.state,
                item.order,
                dumps(item.model_dump(mode="json")),
            ],
        )

    def _save(self, item: TaskItem) -> TaskView:
        """Store the item and publish its view at once (the debounced refresh is for changes
        that happen elsewhere)."""
        self._write(item)
        self._refresh_leads()
        view = self.view(item)
        self._publish(view)
        return view

    def _remove(self, item_id: str) -> None:
        self.store.execute("DELETE FROM board_tasks WHERE id=?", [item_id])
        self._published.pop(item_id, None)
        self._refresh_leads()
        self.services.bus.publish("board.deleted", {"id": item_id})

    def _publish(self, view: TaskView) -> None:
        data = view.model_dump(mode="json")
        self._published[view.id] = json.dumps(data, sort_keys=True)
        self.services.bus.publish("board.updated", data)

    def _refresh_leads(self) -> None:
        rows = self.store.query(
            "SELECT json_extract(data, '$.lead') AS lead FROM board_tasks WHERE state='running'"
        )
        LEADS.clear()
        LEADS.update(r["lead"] for r in rows if r["lead"])

    # ------------------------------------------------------------------ membership

    def members(self, item: TaskItem, state: GraphState) -> list[AgentNode]:
        """Agents in the group's subtree at any depth, then ``agents`` outside it."""
        ids: list[str] = []
        if item.group is not None and item.group in state.nodes:
            ids = state.descendant_agents(item.group)
        ids += [a for a in item.agents if a not in ids]
        return [n for i in ids if isinstance(n := state.nodes.get(i), AgentNode)]

    def open_item_of_group(self, group_id: str) -> TaskItem | None:
        row = self.store.query_one(
            "SELECT data FROM board_tasks WHERE grp=? AND state != 'done'", [group_id]
        )
        return TaskItem.model_validate_json(row["data"]) if row else None

    def _open(self, project: str | None = None) -> list[TaskItem]:
        return [
            i
            for i in self.items()
            if i.state in OPEN_STATES and (project is None or i.project == project)
        ]

    def in_reach(self, item: TaskItem, state: GraphState, agent_id: str) -> bool:
        """Whether an item touches an agent's scope (or the agent itself)."""
        reach = state.scope(agent_id) | {agent_id}
        if item.group is not None and item.group in reach:
            return True
        return any(m.id in reach for m in self.members(item, state))

    # ------------------------------------------------------------------ views

    def _context(self, items: list[TaskItem]) -> _Context:
        ctx = _Context(state=self.services.graph.load())
        agents: set[str] = set()
        for item in items:
            ids = [m.id for m in self.members(item, ctx.state)]
            agents.update(ids)
            if item.state in OPEN_STATES:
                for agent_id in ids:
                    ctx.open_of.setdefault(agent_id, []).append(item.id)
        attention = self.services.extras.get("attention")
        if attention is not None:
            for entry in attention.list(open_only=True, limit=5000):
                ctx.attention[entry.agent] = ctx.attention.get(entry.agent, 0) + 1
        if agents:
            marks = ",".join("?" * len(agents))
            for row in self.store.query(
                f"SELECT sender, COUNT(*) AS n FROM messages WHERE sender IN ({marks}) "
                "GROUP BY sender",
                sorted(agents),
            ):
                ctx.messages[row["sender"]] = row["n"]
        return ctx

    def view(self, item: TaskItem, ctx: _Context | None = None) -> TaskView:
        ctx = ctx or self._context([*self._open(), item])
        state = ctx.state
        members = self.members(item, state)
        tallies = [self.tokens.tally(m.id) for m in members]
        lead = state.nodes.get(item.lead) if item.lead else None
        group = state.nodes.get(item.group) if item.group else None
        creator = state.nodes.get(item.created_by) if item.created_by != USER else None
        return TaskView(
            **item.model_dump(),
            members=[
                TaskMember(
                    id=m.id,
                    name=m.name,
                    preset=m.preset,
                    state=m.state,
                    tier=TIER_NAMES[rank(m)],
                    role=m.options.role,
                    lead=m.id == item.lead,
                    other_tasks=[i for i in ctx.open_of.get(m.id, []) if i != item.id],
                )
                for m in members
            ],
            metrics=TaskMetrics(
                agents=len(members),
                messages=sum(ctx.messages.get(m.id, 0) for m in members),
                tokens=sum(t.read for t in tallies),
                calls=sum(t.calls for t in tallies),
                tokens_new=sum(t.new for t in tallies),
            ),
            attention=sum(ctx.attention.get(m.id, 0) for m in members)
            + (item.cleanup is not None and item.cleanup.agent not in {m.id for m in members}),
            warnings=self.warnings(item, members, lead if isinstance(lead, AgentNode) else None),
            group_name=group.name if group is not None else None,
            created_by_name=creator.name if creator is not None else None,
        )

    def warnings(
        self, item: TaskItem, members: list[AgentNode], lead: AgentNode | None
    ) -> list[WarningCode]:
        found: list[WarningCode] = []
        if item.state == "staffing" and not members:
            found.append("no_agents")
        if len(members) >= 2 and item.state in OPEN_STATES:
            ids = {m.id for m in members}
            leading = lead if lead is not None and lead.id in ids else None
            leading = leading or brief.pick_lead(members, item.lead_pin)
            if leading is not None and not reaches_scope(leading):
                found.append("no_lead")
        if item.max_agents is not None and len(members) > item.max_agents:
            found.append("over_limit")
        if item.state == "running" and item.origin == "user":
            if lead is None or lead.state not in LIVE_STATES:
                found.append("lead_stopped")
        return found

    def board(self) -> Board:
        items = self.items()
        ctx = self._context(items)
        carried = {i.group for i in items if i.state in OPEN_STATES and i.group}
        projects = []
        for project in self.services.projects.list():
            groups = [
                BoardGroup(id=n.id, name=n.name, agents=len(ctx.state.descendant_agents(n.id)))
                for n in ctx.state.children(None, project.id)
                if isinstance(n, GroupNode) and n.id not in carried
            ]
            groups.sort(key=lambda g: g.name.lower())
            projects.append(BoardProject(id=project.id, name=project.name, groups=groups))
        return Board(tasks=[self.view(i, ctx) for i in items], projects=projects)

    # ------------------------------------------------------------------ the user's side

    def create(
        self,
        title: str,
        description: str = "",
        difficulty: int | None = None,
        max_agents: int | None = None,
        autostart: bool = True,
        priority: int | None = None,
    ) -> TaskView:
        orders = [i.order for i in self.items()]
        item = TaskItem(
            id=new_id(),
            title=title.strip(),
            description=description.strip(),
            description_by=USER if description.strip() else None,
            difficulty=difficulty,
            difficulty_by=USER if difficulty is not None else None,
            priority=priority,
            priority_by=USER if priority is not None else None,
            max_agents=max_agents,
            autostart=autostart,
            order=(max(orders) + 1) if orders else 0,
            created_at=now_iso(),
        )
        return self._save(item)

    def patch(self, item_id: str, changes: dict[str, Any]) -> TaskView:
        item = self.get(item_id)
        previous_lead = item.lead
        for key, value in changes.items():
            if key == "title":
                if value is None:
                    continue
                item.title, item.title_by = value.strip() or item.title, USER
            elif key == "description":
                item.description = (value or "").strip()
                item.description_by = USER
            elif key == "difficulty":
                item.difficulty, item.difficulty_by = value, USER if value is not None else None
            elif key == "priority":
                item.priority, item.priority_by = value, USER if value is not None else None
            elif key == "agents":
                state = self.services.graph.load()
                for agent_id in value or []:
                    node = state.nodes.get(agent_id)
                    if not isinstance(node, AgentNode):
                        raise GraphError(f"{agent_id} is not an agent")
                    if item.project is not None and node.project != item.project:
                        raise GraphError(f"{node.name} belongs to another project")
                item.agents = list(dict.fromkeys(value or []))
            elif key in ("max_agents", "lead_pin", "order", "autostart"):
                if key in ("order", "autostart") and value is None:
                    continue
                setattr(item, key, value)
        if item.lead_pin is not None:
            state = self.services.graph.load()
            if item.lead_pin not in {m.id for m in self.members(item, state)}:
                raise GraphError("the lead must be a member of the item")
        if "lead_pin" in changes and item.state == "running":
            state = self.services.graph.load()
            lead = brief.pick_lead(self.members(item, state), item.lead_pin)
            if lead is not None and lead.id != previous_lead:
                self._hand_over(item, state, lead)
        return self._save(item)

    def assign(
        self, item_id: str, project: str | None = None, group: str | None = None
    ) -> TaskView:
        item = self.get(item_id)
        if item.state != "todo":
            raise BoardConflict(f"{item.title!r} is not in To do; move it back there first")
        if (project is None) == (group is None):
            raise GraphError("give exactly one of 'project' or 'group'")
        if group is not None:
            node = self.services.graph.get_node(group)
            if not isinstance(node, GroupNode):
                raise GraphError(f"{node.name} is an agent, not a group")
            carrier = self.open_item_of_group(group)
            if carrier is not None:
                raise BoardConflict(f"group {node.name} already carries {carrier.title!r}")
            item.project, item.group, item.created_group = node.project, node.id, False
        else:
            self.services.projects.get(project)
            item.project = project
            item.group, item.created_group = self._new_group(item, project), True
        item.state = "staffing"
        state = self.services.graph.load()
        if item.autostart and self.members(item, state):
            return self.start(item)
        return self._save(item)

    def _new_group(self, item: TaskItem, project: str) -> str:
        """A group named after the item, at the top level beside the nodes already there."""

        def apply(s: GraphState) -> str:
            top = s.children(None, project)
            name = free_name(group_name(item.title), {n.name for n in top})
            position = Position()
            if top:
                position = Position(
                    x=max(n.position.x for n in top) + GROUP_GAP_X,
                    y=min(n.position.y for n in top),
                )
            node = GroupNode(id=new_id(), name=name, project=project, position=position)
            s.add_node(node)
            return node.id

        return self.services.graph.mutate(apply)

    def unassign(self, item_id: str) -> TaskView:
        item = self.get(item_id)
        if item.state != "staffing":
            raise BoardConflict("only an item that has not started goes back to To do")
        state = self.services.graph.load()
        if item.created_group and item.group in state.nodes and not state.descendants(item.group):
            group_id = item.group
            item.group = None  # before the node.deleted event reaches the handler
            self._write(item)
            self.services.graph.mutate(lambda s: s.remove_node(group_id))
        item.project, item.group, item.created_group = None, None, False
        item.state, item.lead = "todo", None
        return self._save(item)

    def start(self, item: TaskItem | str) -> TaskView:
        item = self.get(item) if isinstance(item, str) else item
        if item.state == "todo":
            raise BoardConflict("assign the item to a project first")
        if item.state not in ("staffing", "running"):
            raise BoardConflict(f"{item.title!r} is {item.state}; reopen it first")
        state = self.services.graph.load()
        members = self.members(item, state)
        if not members:
            raise BoardConflict("add an agent to the item first")
        lead = brief.pick_lead(members, item.lead_pin)
        assert lead is not None
        first = item.state == "staffing"
        item.state, item.lead = "running", lead.id
        item.started_at = item.started_at or now_iso()
        self._write(item)
        for member in members:
            if member.id != lead.id:
                self._start(member.id)
        text = brief.brief(item, lead, members, self._group_name(item, state)) if first else None
        self._start(lead.id, text)
        return self._save(item)

    def joined(self, item_id: str, agent_id: str) -> TaskView:
        item = self.get(item_id)
        if item.state == "todo":
            raise BoardConflict("assign the item to a project before adding agents")
        state = self.services.graph.load()
        agent = state.nodes.get(agent_id)
        if not isinstance(agent, AgentNode):
            raise NotFound(f"unknown agent {agent_id}")
        members = self.members(item, state)
        if agent.id not in {m.id for m in members}:
            if agent.project != item.project:
                raise GraphError(f"{agent.name} belongs to another project")
            item.agents.append(agent.id)
            members.append(agent)
        if item.state == "staffing":
            if item.autostart:
                return self.start(item)
            return self._save(item)
        if item.state != "running":
            return self._save(item)
        current = state.nodes.get(item.lead) if item.lead else None
        ids = {m.id for m in members}
        current = current if isinstance(current, AgentNode) and current.id in ids else None
        if current is None:
            new = brief.pick_lead(members, item.lead_pin)
            assert new is not None
            self._hand_over(item, state, new)
        elif (
            agent.id != current.id
            and item.lead_pin is None
            and brief.standing(agent) > brief.standing(current)
        ):
            self._hand_over(item, state, agent)
        else:
            self._prompt(current.id, brief.joined_note(item, agent), "system")
        if agent.id != item.lead:
            self._start(agent.id)
        return self._save(item)

    def _hand_over(self, item: TaskItem, state: GraphState, new: AgentNode) -> None:
        """Make ``new`` the lead: it gets the brief with a takeover line, the old lead (if it is
        still there) one line naming the new one."""
        old = state.nodes.get(item.lead) if item.lead else None
        old = old if isinstance(old, AgentNode) else None
        item.lead = new.id
        self._write(item)
        self._refresh_leads()
        members = self.members(item, state)
        text = (
            brief.takeover(old)
            + "\n"
            + brief.brief(item, new, members, self._group_name(item, state))
        )
        self._start(new.id, text)
        if old is not None and old.id != new.id and self.services.sessions.is_running(old.id):
            self._prompt(old.id, brief.handed_over(item, new), "system")

    def tell(self, item_id: str, text: str) -> TaskView:
        item = self.get(item_id)
        if item.state == "staffing":
            self.start(item)
            item = self.get(item_id)
        if item.state not in ("running", "review"):
            raise BoardConflict(f"{item.title!r} is {item.state}; there is no lead to tell")
        state = self.services.graph.load()
        members = self.members(item, state)
        lead = state.nodes.get(item.lead) if item.lead else None
        if not isinstance(lead, AgentNode) or lead.id not in {m.id for m in members}:
            new = brief.pick_lead(members, item.lead_pin)
            if new is None:
                raise BoardConflict("the item has no agents")
            self._hand_over(item, state, new)
            lead = new
        self._start(lead.id, f"[task {item.title}] {text.strip()}")
        return self._save(item)

    def close(self, item_id: str, stop_agents: bool = False) -> TaskView:
        item = self.get(item_id)
        if item.state == "done":
            return self.view(item)
        state = self.services.graph.load()
        members = self.members(item, state)
        item.state, item.done_at = "done", now_iso()
        self._drop_ask(item)  # the user decided about the team by hand
        view = self._save(item)
        self._log(view, state)
        if stop_agents:
            elsewhere = {m.id for other in self._open() for m in self.members(other, state)}
            for member in members:
                if member.id not in elsewhere and self.services.sessions.is_running(member.id):
                    self._spawn(self.services.sessions.stop_agent(member.id), f"stop-{member.id}")
        return view

    def reopen(self, item_id: str) -> TaskView:
        item = self.get(item_id)
        if item.state not in ("review", "done"):
            raise BoardConflict(f"{item.title!r} is {item.state}, not in review or done")
        if item.group is None and item.origin == "user" and not item.agents:
            raise BoardConflict("its group is gone; assign it to a project again")
        if item.group is not None:
            carrier = self.open_item_of_group(item.group)
            if carrier is not None and carrier.id != item.id:
                raise BoardConflict(f"its group now carries {carrier.title!r}")
        item.state, item.done_at = "running", None
        self._drop_ask(item)
        return self._save(item)

    def resume(self, item_id: str) -> TaskView:
        """Continue the item: reopen it from review or done, then start every member that does
        not run. Each one resumes its own session and gets no prompt; a lead that is gone is
        replaced with a handover. An item still being staffed starts as with ``start``."""
        item = self.get(item_id)
        if item.state == "todo":
            raise BoardConflict("assign the item to a project first")
        if item.state == "staffing":
            return self.start(item)
        if item.state in ("review", "done"):
            self.reopen(item.id)
            item = self.get(item.id)
        state = self.services.graph.load()
        members = self.members(item, state)
        if not members:
            raise BoardConflict("the item has no agents")
        new = None
        if item.lead not in {m.id for m in members}:
            new = brief.pick_lead(members, item.lead_pin)
            assert new is not None
        for member in members:
            if new is None or member.id != new.id:
                self._start(member.id)
        if new is not None:
            self._hand_over(item, state, new)  # starts the new lead with the brief
        return self._save(item)

    async def delete(
        self, item_id: str, delete_group: bool = False, confirm: bool = False
    ) -> list[str]:
        item = self.get(item_id)
        group = item.group
        state = self.services.graph.load()
        if delete_group and group is not None and group in state.nodes:
            agents = len(state.descendant_agents(group))
            if not confirm and agents:
                name = state.nodes[group].name
                raise NeedsConfirm(
                    f"This deletes the group {name} with its {agents} agent"
                    f"{'' if agents == 1 else 's'} and everything else inside it."
                )
        removed: list[str] = []
        if delete_group and group is not None and group in state.nodes:
            # The same path as DELETE /api/nodes/{id}: agents are disposed of first.
            from agent_dashboard.graph.feature import delete_node  # noqa: PLC0415

            removed = (await delete_node(group, self.services)).removed
        self._drop_ask(item)
        self._remove(item.id)
        return removed

    # ------------------------------------------------------------------ removing a finished team

    def cleanup_plan(self, item: TaskItem, state: GraphState) -> CleanupPlan:
        """What removing the item's team deletes now: the group with everything inside and the
        members outside it. Members also in another open item stay; a group holding one of them
        stays too, and its other agents go one by one."""
        members = self.members(item, state)
        elsewhere = {
            m.id
            for other in self._open()
            if other.id != item.id
            for m in self.members(other, state)
        }
        plan = CleanupPlan(kept=[m.id for m in members if m.id in elsewhere])
        inside: set[str] = set()
        group = state.nodes.get(item.group) if item.group else None
        if isinstance(group, GroupNode):
            inside = set(state.descendant_agents(group.id))
            if inside.isdisjoint(plan.kept):
                plan.group = group.id
                plan.group_agents = [m.id for m in members if m.id in inside]
                plan.group_groups = sum(
                    isinstance(state.nodes[n], GroupNode) for n in state.descendants(group.id)
                )
        plan.agents = [
            m.id
            for m in members
            if m.id not in elsewhere and not (plan.group is not None and m.id in inside)
        ]
        return plan

    def describe_cleanup(self, item: TaskItem, plan: CleanupPlan, state: GraphState) -> str:
        """What the removal deletes and keeps, in words for the user."""

        def names(ids: list[str]) -> str:
            found = [state.nodes[i].name for i in ids if i in state.nodes]
            return ", ".join(found[:-1]) + (" and " if len(found) > 1 else "") + found[-1]

        def count(n: int, word: str) -> str:
            return f"{n} {word}{'' if n == 1 else 's'}"

        parts: list[str] = []
        if plan.group is not None:
            inside = [count(len(plan.group_agents), "agent")] if plan.group_agents else []
            if plan.group_groups:
                inside.append(count(plan.group_groups, "nested group"))
            name = state.nodes[plan.group].name
            within = f" with the {' and '.join(inside)} inside it" if inside else ""
            parts.append(f"the group {name}{within}")
        if plan.agents:
            where = " outside it" if plan.group is not None else ""
            word = "agents" if len(plan.agents) > 1 else "agent"
            parts.append(f"the {word} {names(plan.agents)}{where}")
        text = (
            f"This deletes {' and '.join(parts)}, with their channels."
            if parts
            else "Nothing is left to delete."
        )
        if plan.kept:
            text += f" Kept, because they also work on another open task: {names(plan.kept)}."
        return text

    def ask_cleanup(self, item: TaskItem, agent_id: str) -> bool:
        """Ask the user, in the name of ``agent_id``, whether to remove the finished item's team
        (an attention item of kind ``cleanup``). False when nothing would go."""
        attention = self.services.extras.get("attention")
        if attention is None:
            return False
        state = self.services.graph.load()
        plan = self.cleanup_plan(item, state)
        if item.cleanup is not None and item.cleanup.plan.key() == plan.key():
            return True
        self._drop_ask(item)
        if plan.empty():
            return False
        summary = f"{item.title!r} is finished. Remove its team? " + self.describe_cleanup(
            item, plan, state
        )
        entry = attention.raise_item(agent_id, "cleanup", summary)
        item.cleanup = CleanupAsk(attention=entry.id, agent=agent_id, plan=plan)
        return True

    def _drop_ask(self, item: TaskItem) -> None:
        """Resolve the item's question about its team: it no longer applies."""
        ask, item.cleanup = item.cleanup, None
        if ask is None:
            return
        self._write(item)
        attention = self.services.extras.get("attention")
        if attention is not None:
            try:
                attention.resolve(ask.attention)
            except NotFound:
                pass

    async def cleanup(self, item_id: str, confirm: bool = False) -> tuple[TaskView, list[str]]:
        """Close the item and delete its team: the group with everything inside, and the members
        outside it that are in no other open item, through the path of ``DELETE /api/nodes``.
        A team that differs from what the user was asked about needs a confirmation (409)."""
        item = self.get(item_id)
        if item.state == "todo":
            raise BoardConflict(f"{item.title!r} is in To do; it has no team")
        state = self.services.graph.load()
        plan = self.cleanup_plan(item, state)
        asked = item.cleanup.plan if item.cleanup is not None else None
        if not confirm and not plan.empty() and (asked is None or plan.key() != asked.key()):
            changed = "Its team changed since you were asked. " if asked is not None else ""
            raise NeedsConfirm(changed + self.describe_cleanup(item, plan, state))
        self._drop_ask(item)
        logged = item.state == "done"
        if not logged:
            # Done first: the deleted group then leaves a done item, not one sent back to To do.
            item.state, item.done_at = "done", now_iso()
        view = self._save(item)
        if not logged:
            self._log(view, state)  # before the team goes, while its names are known
        removed = await self._remove_team(plan)
        return self.view(self.get(item_id)), removed

    async def _remove_team(self, plan: CleanupPlan) -> list[str]:
        from agent_dashboard.graph.feature import delete_node  # noqa: PLC0415

        removed: list[str] = []
        parents: set[str] = set()
        state = self.services.graph.load()
        for node_id in [*([plan.group] if plan.group else []), *plan.agents]:
            node = state.nodes.get(node_id)
            if node is None or node_id in removed:
                continue
            if node.parent is not None:
                parents.add(node.parent)
            removed += (await delete_node(node_id, self.services)).removed
        # A group the removal left empty goes too, and so on upwards.
        for parent in parents:
            current: str | None = parent
            while current is not None:
                state = self.services.graph.load()
                if current not in state.nodes or state.children(current):
                    break
                above = state.nodes[current].parent
                removed += (await delete_node(current, self.services)).removed
                current = above
        return removed

    def track(self, group_id: str) -> TaskView:
        node = self.services.graph.get_node(group_id)
        if not isinstance(node, GroupNode):
            raise GraphError(f"{node.name} is an agent, not a group")
        carrier = self.open_item_of_group(group_id)
        if carrier is not None:
            raise BoardConflict(f"group {node.name} already carries {carrier.title!r}")
        state = self.services.graph.load()
        members = [state.agent(a) for a in state.descendant_agents(group_id)]
        running = any(m.state in LIVE_STATES for m in members)
        orders = [i.order for i in self.items()]
        lead = brief.pick_lead(members) if running else None
        item = TaskItem(
            id=new_id(),
            title=node.name,
            project=node.project,
            group=group_id,
            state="running" if running else "staffing",
            lead=lead.id if lead is not None else None,
            order=(max(orders) + 1) if orders else 0,
            created_at=now_iso(),
            started_at=now_iso() if running else None,
        )
        return self._save(item)

    def _group_name(self, item: TaskItem, state: GraphState) -> str | None:
        node = state.nodes.get(item.group) if item.group else None
        return node.name if node is not None else None

    # ------------------------------------------------------------------ the log book

    def _log(self, view: TaskView, state: GraphState) -> None:
        """Keep what the finished item was (PLAN.md 11.17). Closing it again rewrites the
        entry and counts the closing."""
        previous = self.store.query_one("SELECT data FROM board_log WHERE id=?", [view.id])
        closed = LogEntry.model_validate_json(previous["data"]).closed + 1 if previous else 1
        project_name = None
        if view.project is not None:
            try:
                project_name = self.services.projects.get(view.project).name
            except Exception:  # noqa: BLE001 - a project that is going away keeps no name
                project_name = None
        entry = LogEntry(
            id=view.id,
            title=view.title,
            description=view.description,
            origin=view.origin,
            created_by_name=view.created_by_name,
            project=view.project,
            project_name=project_name,
            group_name=view.group_name,
            members=[LogMember(name=m.name, preset=m.preset, lead=m.lead) for m in view.members],
            difficulty=view.difficulty,
            difficulty_by=self._by_name(view.difficulty_by, state),
            priority=view.priority,
            priority_by=self._by_name(view.priority_by, state),
            progress=view.progress,
            milestones=view.milestones,
            metrics=view.metrics,
            created_at=view.created_at,
            started_at=view.started_at,
            done_at=view.done_at or now_iso(),
            closed=closed,
        )
        self.store.execute(
            "INSERT INTO board_log(id, project, done_at, data) VALUES(?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET project=excluded.project, done_at=excluded.done_at, "
            "data=excluded.data",
            [entry.id, entry.project, entry.done_at, dumps(entry.model_dump(mode="json"))],
        )
        self.services.bus.publish("board.logged", entry.model_dump(mode="json"))

    @staticmethod
    def _by_name(by: str | None, state: GraphState) -> str | None:
        """``user`` stays; an agent id becomes the agent's name, which outlives the agent."""
        if by is None or by == USER:
            return by
        node = state.nodes.get(by)
        return node.name if node is not None else by

    def log(
        self,
        project: str | None = None,
        pattern: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> LogPage:
        """Newest completion first. ``pattern`` is a regular expression (case ignored) searched
        in the title, description, milestones, team and group; a bad one raises ``re.error``."""
        regex = re.compile(pattern, re.IGNORECASE) if pattern else None
        where, params = ("WHERE project = ?", [project]) if project is not None else ("", [])
        rows = self.store.query(
            f"SELECT data FROM board_log {where} ORDER BY done_at DESC, id", params
        )
        entries = [LogEntry.model_validate_json(r["data"]) for r in rows]
        if regex is not None:
            entries = [e for e in entries if regex.search(_log_text(e))]
        return LogPage(entries=entries[offset : offset + limit], total=len(entries))

    def forget(self, entry_id: str) -> None:
        """Remove an entry from the log book (the user's choice)."""
        if self.store.query_one("SELECT 1 AS x FROM board_log WHERE id=?", [entry_id]) is None:
            raise NotFound(f"no log book entry {entry_id}")
        self.store.execute("DELETE FROM board_log WHERE id=?", [entry_id])
        self.services.bus.publish("board.unlogged", {"id": entry_id})

    # ------------------------------------------------------------------ starting and prompting

    def _spawn(self, coro: Any, name: str) -> None:
        task = asyncio.ensure_future(coro)
        task.set_name(f"board-{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _start(self, agent_id: str, prompt: str | None = None) -> None:
        """Start the agent unless it runs, then queue ``prompt`` as the user's. A start already
        under way is not doubled: ``start_agent`` waits for it and returns."""
        sessions = self.services.sessions
        if sessions.is_running(agent_id):
            if prompt:
                self._prompt(agent_id, prompt)
            return

        graph = self.services.graph
        before = graph.get_agent(agent_id).state

        async def run() -> None:
            try:
                await sessions.start_agent(agent_id)
            except Exception as exc:  # noqa: BLE001 - shown as the agent's error state
                log.warning("board: starting %s failed: %s", agent_id, exc)
                # A start refused before it began (a held project) leaves no state of its own.
                if (
                    not sessions.is_running(agent_id)
                    and graph.get_agent(agent_id).state == "starting"
                ):
                    graph.set_agent_state(agent_id, before)
                self.schedule()
                return
            if prompt:
                self._prompt(agent_id, prompt)

        # Visible at once, so the board never shows a freshly started lead as stopped.
        graph.set_agent_state(agent_id, "starting")
        self._spawn(run(), f"start-{agent_id}")

    def _prompt(self, agent_id: str, text: str, source: str = "user") -> None:
        sessions = self.services.sessions
        try:
            sessions.enqueue(agent_id, text, source)  # type: ignore[arg-type]
        except SessionError as exc:
            if source != "user" or not sessions.is_running(agent_id):
                log.warning("board: prompting %s failed: %s", agent_id, exc)
                return
            # A pending provider switch refuses chat; the brief still goes in as a message.
            sessions.enqueue(agent_id, text, "message")

    async def drain(self) -> None:
        """Wait for background starts (tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ------------------------------------------------------------------ the agents' side

    def check_spawn(self, parent: str | None) -> None:
        """Refuse a ``tasks.spawn`` into an item's group that would exceed its agent limit."""
        if parent is None:
            return
        state = self.services.graph.load()
        if parent not in state.nodes:
            return
        chain = {parent, *state.ancestors(parent)}
        for item in self._open():
            if item.group not in chain or item.max_agents is None:
                continue
            count = len(self.members(item, state))
            if count >= item.max_agents:
                raise ControlError(
                    f"the task {item.title!r} allows {item.max_agents} agent"
                    f"{'' if item.max_agents == 1 else 's'} and has {count}. Give the work to a "
                    "member that is already there, or ask the user to raise the limit on the "
                    "Tasks board (anet blocker)."
                )

    def note_progress(self, item: TaskItem, by: str, text: str | None, percent: int | None) -> None:
        if percent is not None:
            item.progress = percent
        if text:
            item.milestones.append(
                Milestone(id=new_id(), text=text, by=by, at=now_iso(), percent=percent)
            )
            del item.milestones[:-KEEP_MILESTONES]

    def last_note_by(self, item: TaskItem, by: str) -> float | None:
        """Seconds since ``by`` noted a milestone on the item, or None."""
        for milestone in reversed(item.milestones):
            if milestone.by == by:
                return self.clock() - _epoch(milestone.at)
        return None

    def may_raise(self, agent_id: str, per_hour: int) -> bool:
        """Count a raise by ``agent_id``; False when it already raised ``per_hour`` this hour."""
        now = self.clock()
        recent = [t for t in self._raised.get(agent_id, []) if now - t < 3600]
        allowed = len(recent) < per_hour
        if allowed:
            recent.append(now)
        self._raised[agent_id] = recent
        return allowed

    def save(self, item: TaskItem) -> TaskView:
        return self._save(item)

    # ------------------------------------------------------------------ events

    def attach(self) -> None:
        bus = self.services.bus
        bus.subscribe("node", self._on_node)
        bus.subscribe("agent.state", lambda _e: self.schedule())
        bus.subscribe("attention", self._on_attention)
        bus.subscribe("message", self._on_message)
        bus.subscribe("session.event", self._on_session_event)
        bus.subscribe("project.deleted", self._on_project_deleted)

    def _on_attention(self, event: Event) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        if event.type == "attention.resolved" and data.get("id"):
            # Keep, or the item resolved by hand: the question is answered.
            for item in self.items():
                if item.cleanup is not None and item.cleanup.attention == data["id"]:
                    item.cleanup = None
                    self._write(item)
        self.schedule()

    def _on_message(self, event: Event) -> None:
        if event.type == "message":
            self.schedule()

    def _on_session_event(self, event: Event) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        if data.get("kind") == "usage" and self.tokens.note(
            data.get("agent", ""), data.get("data") or {}, data.get("session_id")
        ):
            self.schedule()

    def _on_node(self, event: Event) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        if event.type == "node.deleted" and data.get("id"):
            self._node_gone(data["id"])
        self.schedule()

    def _node_gone(self, node_id: str) -> None:
        """A group deleted on the canvas sends its open item back to To do (project and text
        kept); a done item just loses it. A deleted agent leaves ``agents`` and the pin."""
        for item in self.items():
            changed = False
            if item.group == node_id:
                item.group, item.created_group = None, False
                if item.state in OPEN_STATES:
                    item.state, item.lead = "todo", None
                self._drop_ask(item)
                changed = True
            if node_id in item.agents:
                item.agents.remove(node_id)
                changed = True
            if item.lead_pin == node_id:
                item.lead_pin = None
                changed = True
            if (
                item.cleanup is not None
                and self.cleanup_plan(item, self.services.graph.load()).empty()
            ):
                self._drop_ask(item)  # removed some other way: nothing left to ask about
            if changed:
                self._write(item)
        self.tokens.forget(node_id)
        self._refresh_leads()

    def _on_project_deleted(self, event: Event) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        project = data.get("id")
        # The log book keeps the project's entries (with its name), now dashboard-wide.
        self.store.execute(
            "UPDATE board_log SET project=NULL, data=json_set(data, '$.project', NULL) "
            "WHERE project=?",
            [project],
        )
        for item in self.items():
            if item.project != project:
                continue
            if item.state == "done":
                self._remove(item.id)
                continue
            item.project, item.group, item.created_group = None, None, False
            item.state, item.lead = "todo", None
            self._write(item)
        self.schedule()

    def schedule(self) -> None:
        """Republish changed views shortly (many events arrive together)."""
        if self._flush_at is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.flush()
            return
        self._flush_at = loop.call_later(DEBOUNCE_S, self.flush)

    def flush(self) -> None:
        self._flush_at = None
        items = self.items()
        ctx = self._context(items)
        for item in items:
            view = self.view(item, ctx)
            text = json.dumps(view.model_dump(mode="json"), sort_keys=True)
            if self._published.get(item.id) != text:
                self._publish(view)


def _log_text(entry: LogEntry) -> str:
    """What the log book's search looks through, one field per line."""
    parts = [entry.title, entry.description, entry.group_name or "", entry.project_name or ""]
    parts += [m.text for m in entry.milestones]
    parts += [m.name for m in entry.members]
    return "\n".join(parts)


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
