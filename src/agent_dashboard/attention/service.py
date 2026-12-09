"""Attention items: things that need the user (PLAN.md section 3 and 11.1).

Service ``attention``: ``raise_item(agent_id, kind, summary)``, ``list(open_only)``,
``resolve(id)``. Events ``attention.created`` and ``attention.resolved`` carry the item.
An open item with the same agent, kind and summary is returned instead of a duplicate.
"""

from __future__ import annotations

from typing import get_args

from agent_dashboard.domain.messages import AttentionItem, AttentionKind
from agent_dashboard.events import EventBus, now_iso
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.store import Store, new_id

MAX_SUMMARY = 2000
KINDS = set(get_args(AttentionKind))


def _item(row) -> AttentionItem:
    return AttentionItem(
        id=row["id"],
        agent=row["agent"],
        kind=row["kind"],
        summary=row["summary"],
        created_at=row["created_at"],
        resolved_at=row["resolved_at"],
        project=row["project"],
    )


class AttentionService:
    def __init__(self, store: Store, bus: EventBus, project_of=None) -> None:
        self.store = store
        self.bus = bus
        # agent id -> its project (PLAN.md 11.3); "" when unknown.
        self.project_of = project_of or (lambda agent_id: "")

    def raise_item(self, agent_id: str, kind: str, summary: str) -> AttentionItem:
        if kind not in KINDS:
            raise GraphError(f"unknown attention kind {kind!r}")
        summary = summary.strip()[:MAX_SUMMARY] or "(no summary)"
        existing = self.store.query_one(
            "SELECT * FROM attention WHERE agent=? AND kind=? AND summary=? "
            "AND resolved_at IS NULL",
            [agent_id, kind, summary],
        )
        if existing is not None:
            return _item(existing)
        item = AttentionItem(
            id=new_id(),
            agent=agent_id,
            kind=kind,
            summary=summary,
            created_at=now_iso(),
            project=self.project_of(agent_id),
        )
        self.store.execute(
            "INSERT INTO attention(id, agent, kind, summary, created_at, project) "
            "VALUES(?,?,?,?,?,?)",
            [item.id, item.agent, item.kind, item.summary, item.created_at, item.project],
        )
        self.bus.publish("attention.created", item)
        return item

    def get(self, item_id: str) -> AttentionItem:
        row = self.store.query_one("SELECT * FROM attention WHERE id=?", [item_id])
        if row is None:
            raise NotFound(f"unknown attention item {item_id}")
        return _item(row)

    def list(
        self,
        open_only: bool = True,
        agent: str | None = None,
        limit: int = 500,
        project: str | None = None,
    ) -> list[AttentionItem]:
        sql = "SELECT * FROM attention WHERE 1=1"
        params: list = []
        if project:
            sql += " AND project=?"
            params.append(project)
        if open_only:
            sql += " AND resolved_at IS NULL"
        if agent:
            sql += " AND agent=?"
            params.append(agent)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [_item(r) for r in self.store.query(sql, params)]

    def resolve(self, item_id: str) -> AttentionItem:
        item = self.get(item_id)
        if item.resolved_at is None:
            item.resolved_at = now_iso()
            self.store.execute(
                "UPDATE attention SET resolved_at=? WHERE id=?", [item.resolved_at, item.id]
            )
            self.bus.publish("attention.resolved", item)
        return item

    def resolve_for_agent(self, agent_id: str, kind: str | None = None) -> list[AttentionItem]:
        """Resolve every open item of an agent (optionally one kind), e.g. when it is deleted."""
        return [
            self.resolve(i.id)
            for i in self.list(open_only=True, agent=agent_id)
            if kind is None or i.kind == kind
        ]
