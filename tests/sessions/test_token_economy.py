"""Token economy: ranks, the context cap, coordinator digests and the fan-out policy."""

from agent_dashboard.domain.graph import AgentNode, AgentOptions, AutocompactOptions
from agent_dashboard.domain.ranks import MID, TOP, USER_RANK, WORKER, rank, sender_rank
from agent_dashboard.messaging.instructions import network_instructions
from agent_dashboard.sessions.fanout import asks_for_fanout
from agent_dashboard.testing import add_agent, await_until


def node(name, preset=None, capabilities=(), **options):
    return AgentNode(
        id=name.lower().replace(" ", "-"),
        name=name,
        preset=preset,
        capabilities=list(capabilities),
        options=AgentOptions(**options),
    )


# ---------------------------------------------------------------------- ranks


def test_rank_from_options_role_capabilities_and_name():
    assert rank(node("Orchestrator", manager=True)) == TOP
    assert rank(node("Settings", capabilities=["agents.configure"])) == TOP
    assert rank(node("Second pair of eyes", rank="mid")) == MID
    assert rank(node("Watcher", coordinator=True)) == MID
    assert rank(node("Reader", capabilities=["network.read"])) == MID
    assert rank(node("CI fix", rank="worker", capabilities=["tasks.spawn"])) == WORKER
    # A rank set on the agent silences the name, never what the agent may do.
    assert rank(node("Reviewer", rank="worker")) == WORKER
    assert rank(node("Lead", rank="worker", manager=True)) == TOP
    # Without one the name counts; "worker" in the name wins over a mid-level word.
    assert rank(node("Reviewer for rand PRs")) == MID
    assert rank(node("Skill fix worker")) == WORKER
    assert rank(node("Benchmark")) == WORKER
    # The preset is only a look.
    assert rank(node("X", preset="manager")) == rank(node("X")) == WORKER


def test_sender_rank():
    nodes = {"r": node("Reviewer")}
    nodes["r"].id = "r"
    assert sender_rank("user", nodes) == USER_RANK
    assert sender_rank("r", nodes) == MID
    assert sender_rank("gone", nodes) is None


# ---------------------------------------------------------------------- context cap


async def _turn(services, agent_id, text):
    entry = services.sessions.enqueue(agent_id, text, "user")

    def ended():
        rows = services.sessions.transcript(agent_id)
        start = [r for r in rows if r.kind == "user_message" and r.data.get("entry") == entry.id]
        return bool(start) and services.sessions.is_idle(agent_id)

    await await_until(ended)


def _markers(services, agent_id):
    return [r.data for r in services.sessions.transcript(agent_id) if r.kind == "compaction"]


async def test_context_cap_compacts_every_agent(services):
    assert services.config.context_cap_tokens == 200_000
    options = AgentOptions(autocompact=AutocompactOptions(enabled=False))
    agent = add_agent(services, "big", options=options)
    await services.sessions.start_agent(agent.id)
    await _turn(services, agent.id, "usage 190000")
    assert _markers(services, agent.id) == []
    await _turn(services, agent.id, "usage 210000")
    markers = _markers(services, agent.id)
    assert [m["status"] for m in markers] == ["started", "done"]
    assert markers[0]["trigger"] == "auto"


# ---------------------------------------------------------------------- fan-out


def test_fanout_request_heuristic():
    for text in (
        "fan out over the three packages",
        "use subagents for the benchmarks",
        "run these in parallel",
        "spawn two workers for it",
        "split the work between helpers",
    ):
        assert asks_for_fanout(text), text
    for text in ("fix the CI failure", "spawn Breaker", "review PR 2758"):
        assert not asks_for_fanout(text), text


async def test_fanout_needs_a_request_from_above(services):
    policy = services.get("fanout")
    worker = add_agent(services, "w", preset="worker")
    peer = add_agent(services, "p", preset="worker")
    reviewer = add_agent(services, "r", options=AgentOptions(rank="mid"))
    boss = add_agent(services, "o", preset="orchestrator", options=AgentOptions(manager=True))
    # Same rank asking does not count; a higher rank or the user does.
    assert not policy.note(worker.id, "use subagents", peer.id)
    note = policy.check(worker.id, "subagent x")
    assert note and "Unrequested fan-out" in note
    items = [i for i in services.get("attention").list(open_only=True) if i.kind == "fanout"]
    assert [i.agent for i in items] == [worker.id]
    assert policy.note(worker.id, "use subagents", reviewer.id)
    assert policy.check(worker.id, "subagent x") is None
    assert policy.note(reviewer.id, "fan out please", "user")
    assert policy.check(reviewer.id, "subagent y") is None
    # Top-level agents build their team; agents whose spawns are listed are sanctioned.
    assert policy.check(boss.id, "tasks.spawn", spawn=True) is None
    assert policy.check(peer.id, "tasks.spawn", spawn=True, listed_spawns=True) is None
    assert policy.check(boss.id, "subagent z") is not None


async def test_users_chat_prompt_grants_fanout(services):
    policy = services.get("fanout")
    agent = add_agent(services, "w", preset="worker")
    await services.sessions.start_agent(agent.id)
    services.sessions.enqueue(agent.id, "echo run the tests in parallel", "user")
    assert policy.granted(agent.id)


async def test_unrequested_subagent_raises_attention(services):
    agent = add_agent(services, "w", preset="worker")
    await services.sessions.start_agent(agent.id)
    services.sessions.enqueue(agent.id, "spawn Breaker\n  say hi")
    found = await await_until(
        lambda: [i for i in services.get("attention").list(open_only=True) if i.kind == "fanout"]
    )
    assert found[0].agent == agent.id and "Breaker" in found[0].summary


# ---------------------------------------------------------------------- instructions


def test_instructions_carry_the_token_budget(services):
    worker = add_agent(services, "w", preset="worker")
    lead = add_agent(services, "l", options=AgentOptions(coordinator=True))
    text = network_instructions(services, worker)
    assert "## Token budget" in text and "worker" in text and "digest" not in text
    assert "compacted at 200,000 tokens" in text
    assert "digest at most every 10 minutes" in network_instructions(services, lead)
