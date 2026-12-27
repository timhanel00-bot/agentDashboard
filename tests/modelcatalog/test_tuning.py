"""agents.tuning, agents.tune and agents.compact, the ``agents.tune`` option of
``agents.configure``."""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.domain.settings import SettingsOverrides
from agent_dashboard.testing import add_agent, await_until


def _manager(services, capabilities=("agents.tune",)):
    return add_agent(
        services, "boss", capabilities=list(capabilities), options=AgentOptions(manager=True)
    )


def _worker(services, **fields):
    fields = {"agent_cli": "claude", "model": "opus", "thinking": "high", "effort": "high"} | fields
    return add_agent(services, "worker", model_inherited=False, thinking_inherited=False, **fields)


async def test_a_manager_without_the_option_asks_the_user_once(services):
    boss, worker = _manager(services, []), _worker(services)
    control = services.get("control")
    with pytest.raises(ControlDenied, match="switched off for you"):
        await control.handle(boss.id, "agents.tune", {"agent": "worker", "model": "haiku"})
    (item,) = services.get("attention").list(agent=boss.id)
    assert item.kind == "option" and "agents.tune" in item.summary
    # Its role brings agents.configure, so the option alone is enough.
    services.graph.update_agent(boss.id, capabilities=["agents.tune"])
    assert not services.get("attention").list(agent=boss.id)
    await control.handle(boss.id, "agents.tune", {"agent": "worker", "model": "haiku"})
    assert services.graph.get_agent(worker.id).model == "haiku"


def test_the_option_counts_only_with_its_base_and_never_for_a_coordinator(services):
    plain = add_agent(services, "plain", capabilities=["agents.tune"])
    assert "agents.tune" not in effective_capabilities(plain)
    both = ["agents.configure", "agents.tune"]
    coordinator = add_agent(
        services, "c", capabilities=both, options=AgentOptions(coordinator=True)
    )
    assert not effective_capabilities(coordinator) & set(both)


async def test_model_and_thinking_change_live_and_show_in_the_overview(services):
    boss, worker = _manager(services), _worker(services)
    await services.sessions.start_agent(worker.id)
    session = services.runtimes.get("fake").sessions[worker.id]
    control = services.get("control")
    result = await control.handle(
        boss.id, "agents.tune", {"agent": "worker", "model": "haiku", "thinking": "low"}
    )
    assert result["changed"] == ["model", "thinking"]
    assert result["note"] == "applied to the running session"
    assert session.model_changes == [("haiku", "low")]

    seen = await control.handle(boss.id, "agents.tuning", {})
    rows = {a["name"]: a for a in seen["agents"]}
    assert set(rows) == {"boss", "worker"} and "sonnet" in seen["models"]["claude"]
    assert (rows["worker"]["model"], rows["worker"]["thinking"]) == ("haiku", "low")
    assert rows["worker"]["context_size"] > 0

    # The same again changes nothing and leaves the session alone.
    again = await control.handle(boss.id, "agents.tune", {"agent": "worker", "model": "haiku"})
    assert again["changed"] == [] and "note" not in again and len(session.model_changes) == 1


async def test_inherit_follows_the_project_again_but_never_changes_the_provider(services):
    boss, worker = _manager(services), _worker(services)
    control = services.get("control")

    settings = SettingsOverrides(agent_cli="claude", model="sonnet", thinking="medium")
    services.projects.update(worker.project, settings=settings)
    await control.handle(boss.id, "agents.tune", {"agent": "worker", "inherit": True})
    agent = services.graph.get_agent(worker.id)
    assert (agent.model, agent.thinking, agent.effort) == ("sonnet", "medium", "medium")
    assert agent.model_inherited and agent.thinking_inherited

    other = add_agent(services, "other", agent_cli="codex", model_inherited=False)
    with pytest.raises(ControlError, match="only the user changes the provider"):
        await control.handle(boss.id, "agents.tune", {"agent": "other", "inherit": True})
    assert services.graph.get_agent(other.id).agent_cli == "codex"


@pytest.mark.parametrize(
    "args,message",
    [
        ({}, "give 'model'"),
        ({"model": "gpt-x"}, "offers no model 'gpt-x'; known models: .*haiku"),
        ({"thinking": "huge"}, "thinking: Input should be"),
        ({"autocompact_at": 0.001}, "after nearly every turn"),
        ({"agent_cli": "codex"}, "agent_cli: unknown argument"),
    ],
)
async def test_refused_values_change_nothing(services, args, message):
    boss, worker = _manager(services), _worker(services)
    with pytest.raises(ControlError, match=message):
        await services.get("control").handle(boss.id, "agents.tune", {"agent": "worker", **args})
    assert services.graph.get_agent(worker.id) == worker


async def test_only_agents_in_reach_and_never_itself(services):
    boss = _manager(services)
    peer = add_agent(services, "peer", options=AgentOptions(manager=True))
    control = services.get("control")
    for target, message in ((boss, "yourself"), (peer, "manager at your own level")):
        for op, args in (("agents.tune", {"thinking": "low"}), ("agents.compact", {})):
            with pytest.raises(ControlDenied, match=message):
                await control.handle(boss.id, op, {"agent": target.id, **args})


async def test_autocompact_limit_is_set_and_switched_off(services):
    boss, worker = _manager(services), _worker(services)
    control = services.get("control")
    await control.handle(boss.id, "agents.tune", {"agent": "worker", "autocompact_at": 0.2})
    own = services.graph.get_agent(worker.id).options.autocompact
    assert own.enabled and own.threshold == 0.2
    await control.handle(boss.id, "agents.tune", {"agent": "worker", "autocompact_at": 0})
    own = services.graph.get_agent(worker.id).options.autocompact
    assert not own.enabled and own.threshold == 0.2


async def test_compact_now_and_after_a_running_turn(services):
    boss, worker = _manager(services), _worker(services)
    sessions, control = services.sessions, services.get("control")
    with pytest.raises(ControlError, match="not running"):
        await control.handle(boss.id, "agents.compact", {"agent": "worker"})
    await sessions.start_agent(worker.id)

    def done():
        rows = [r.data for r in sessions.transcript(worker.id) if r.kind == "compaction"]
        return [r for r in rows if r["status"] == "done"]

    result = await control.handle(boss.id, "agents.compact", {"agent": "worker"})
    assert result["compacts"] == "now"
    await await_until(lambda: len(done()) == 1)

    sessions.enqueue(worker.id, "sleep 0.3")
    await await_until(lambda: sessions.turn_running(worker.id))
    result = await control.handle(boss.id, "agents.compact", {"agent": "worker"})
    assert result["compacts"] == "at the end of its running turn" and len(done()) == 1
    await await_until(lambda: len(done()) == 2)
