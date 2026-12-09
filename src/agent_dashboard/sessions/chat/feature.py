"""Chat backend (WP-F): installs the compaction policy and the permission attention hook, and
serves paged transcript history and the context usage the chat header shows."""

from __future__ import annotations

from fastapi import APIRouter

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.sessions import TranscriptEntry
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.sessions.chat.compaction import CompactionPolicy, ContextUsage
from agent_dashboard.sessions.chat.permissions import PermissionAttention
from agent_dashboard.sessions.fanout import fanout_policy

router = APIRouter(tags=["chat"])


class HistoryPage(DomainModel):
    entries: list[TranscriptEntry]
    # True when entries older than the first returned one exist.
    has_more: bool


def register(services: Services) -> None:
    policy = CompactionPolicy(services)
    services.sessions.compaction = policy
    services.extras["_chat_compaction"] = policy
    services.extras["_chat_permissions"] = PermissionAttention(services)
    fanout = fanout_policy(services)

    async def forget(agent) -> None:  # noqa: ANN001
        policy.forget(agent.id)
        fanout.forget(agent.id)

    services.sessions.on_stopped.append(forget)


async def startup(services: Services) -> None:
    await services.extras["_chat_permissions"].resolve_stale()


@router.get("/api/agents/{agent_id}/history", response_model=HistoryPage)
async def history(
    agent_id: str, services: ServicesDep, before: int | None = None, limit: int = 200
) -> HistoryPage:
    """The newest ``limit`` transcript entries older than ``before`` (all when omitted),
    oldest first."""
    services.graph.get_agent(agent_id)
    limit = max(1, min(limit, 2000))
    rows = services.store.query(
        "SELECT seq FROM transcript WHERE agent=? AND seq<? ORDER BY seq DESC LIMIT ?",
        [agent_id, before if before is not None else 2**62, limit + 1],
    )
    if not rows:
        return HistoryPage(entries=[], has_more=False)
    has_more = len(rows) > limit
    first = rows[min(len(rows), limit) - 1]["seq"]
    last = rows[0]["seq"]
    entries = services.sessions.transcript(agent_id, after=first - 1, limit=last - first + 1)
    return HistoryPage(entries=[e for e in entries if e.seq <= last], has_more=has_more)


@router.get("/api/agents/{agent_id}/context", response_model=ContextUsage)
async def context(agent_id: str, services: ServicesDep) -> ContextUsage:
    """Context usage (reported, or estimated from the transcript) and auto-compaction state."""
    return services.extras["_chat_compaction"].context(agent_id)
