"""Dynamic channels are temporary: at most 30 minutes, reopening restarts the time, the host
closes expired ones and tells the opener."""

from datetime import UTC, datetime, timedelta

import pytest

from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.messaging.router import DYNAMIC_MAX_MINUTES, Refused
from agent_dashboard.testing import add_agent as _add_agent


def add_agent(services, name="agent", parent=None, **fields):
    """Messages reach running agents only: these agents count as running."""
    fields.setdefault("state", "idle")
    return _add_agent(services, name, parent, **fields)


async def test_dynamic_channel_expires_and_can_be_reopened(services):
    boss = add_agent(services, "boss", options=AgentOptions(coordinator=True))
    add_agent(services, "x")
    router = services.get("messaging")
    with pytest.raises(Refused):
        router.open_channel(boss.id, "x", minutes=DYNAMIC_MAX_MINUTES + 1)
    ch = router.open_channel(boss.id, "x", minutes=5)
    until = datetime.fromisoformat(ch.expires_at)
    assert timedelta(minutes=4) < until - datetime.now(UTC) <= timedelta(minutes=5)
    # Reopening restarts the time; a send only reuses it.
    again = router.open_channel(boss.id, "x")
    assert again.id == ch.id and datetime.fromisoformat(again.expires_at) > until
    router.send(boss.id, "x", "hi")
    assert services.graph.load().channels[ch.id].expires_at == again.expires_at

    assert router.expire_channels() == []
    later = datetime.now(UTC) + timedelta(minutes=DYNAMIC_MAX_MINUTES + 1)
    assert router.expire_channels(later) == [ch.name]
    assert not services.graph.load().edges_of_channel(ch.id)
    note = [m for m in router.messages() if boss.id in m.recipients][-1]
    assert "anet open" in note.body
    assert router.open_channel(boss.id, "x").id != ch.id  # a new channel


async def test_dynamic_channels_from_before_expiry_are_closed(services):
    boss = add_agent(services, "boss", options=AgentOptions(coordinator=True))
    add_agent(services, "x")
    router = services.get("messaging")
    ch = router.open_channel(boss.id, "x")
    services.graph.mutate(lambda s: setattr(s.channels[ch.id], "expires_at", None))
    assert router.expire_channels() == [ch.name]
