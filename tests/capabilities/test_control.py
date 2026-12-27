"""Control operations: allowed and denied for every capability, escalation rules, validation."""

from __future__ import annotations

import asyncio

import pytest

from agent_dashboard.capabilities import CAPABILITIES, ControlDenied, ControlError
from agent_dashboard.capabilities.operations import OPERATIONS
from agent_dashboard.capabilities.registry import OPTION_OF
from agent_dashboard.modelcatalog import operations  # noqa: F401 - registers agents.tune
from agent_dashboard.testing import add_agent, await_until, shared_root

ALL = sorted(CAPABILITIES)

# One valid call per operation, given a network with "target" (agent), "grp" (group) and the
# skill "network-messaging". Values may name nodes; ids are filled in by the test.
VALID_CALLS: dict[str, dict] = {
    "network.read": {},
    "network.agent": {"agent": "target"},
    "tasks.spawn": {"preset": "worker", "start": False, "connect": False},
    "tasks.start": {"agent": "target"},
    "tasks.stop": {"agent": "target"},
    "tasks.delegate": {"agent": "target", "prompt": "hello"},
    "tasks.command": {"agent": "target", "prompt": "now"},
    "channels.connect": {"a": "target", "b": "grp"},
    "channels.disconnect": {"channel": "@channel"},
    "channels.configure": {"channel": "@channel", "direction": "one_way"},
    "agents.configure": {"node": "target", "add_skills": ["network-messaging"]},
    "agents.tuning": {},
    "agents.tune": {"agent": "target", "thinking": "low"},
    "agents.compact": {"agent": "target"},
    "agents.delete": {"node": "target"},
    "groups.create": {"name": "team"},
    "skills.list": {},
    "skills.read": {"name": "network-messaging"},
    "skills.history": {"name": "network-messaging"},
    "skills.write": {
        "name": "network-messaging",
        "files": {"references/extra.md": "more"},
        "why": "test write",
    },
    "skills.revert": {"name": "network-messaging", "revision": "@revision", "why": "test"},
    "transcripts.read": {"agent": "target"},
    "transcripts.messages": {"agent": "target"},
    "attention.list": {},
    "attention.resolve": {"id": "@attention"},
}


@pytest.fixture
async def net(services):
    skills = services.get("skills")
    skills.seed_builtins()
    target = add_agent(services, "target", capabilities=[])
    group = services.graph.mutate(lambda s: s.add_node(_group("grp")))
    channel = services.graph.mutate(lambda s: s.connect(target.id, group.id))
    revision = skills.store.history("network-messaging")[0].id
    item = services.get("attention").raise_item(target.id, "blocker", "need a token")
    return {
        "target": target,
        "group": group,
        "@channel": channel.id,
        "@revision": revision,
        "@attention": item.id,
    }


def _group(name: str):
    from agent_dashboard.domain.graph import GroupNode
    from agent_dashboard.store import new_id

    return GroupNode(id=new_id(), name=name)


def _args(op: str, net: dict) -> dict:
    args = dict(VALID_CALLS[op])
    for key, value in args.items():
        if isinstance(value, str) and value.startswith("@"):
            args[key] = net[value]
    return args


def test_every_operation_has_a_case():
    # The repos.* and bundles.* operations need a repo and a mirror; tests/repos covers them.
    repos = {op for op in OPERATIONS if op.startswith(("repos.", "bundles."))}
    # tasks.restart and bridges.close are role-gated (no capability); test_roles covers them.
    repos |= {"tasks.restart"}
    # The other bridges.* operations need a gateway; tests/bridge/test_requests covers them.
    repos |= {op for op in OPERATIONS if op.startswith("bridges.")}
    # So do the folders.* operations; tests/bridge/test_folders covers them.
    repos |= {op for op in OPERATIONS if op.startswith("folders.")}
    # The board.* operations need task items; tests/board covers them.
    repos |= {op for op in OPERATIONS if op.startswith("board.")}
    # The presets.* operations write presets; tests/presets/test_operations covers them.
    repos |= {op for op in OPERATIONS if op.startswith("presets.")}
    assert set(VALID_CALLS) == set(OPERATIONS) - {"control.list"} - repos


@pytest.mark.parametrize("op", sorted(VALID_CALLS))
async def test_operation_allowed_with_capability(services, net, op):
    control = services.get("control")
    cap = OPERATIONS[op].capability
    base = [OPTION_OF[cap]] if cap in OPTION_OF else []
    caller = add_agent(services, "caller", capabilities=[*base, cap])
    if op in ("tasks.delegate", "tasks.command", "agents.compact"):
        await services.sessions.start_agent(net["target"].id)
    result = await control.handle(caller.id, op, _args(op, net))
    assert isinstance(result, dict)
    audit = control.audit(agent=caller.id)
    assert audit[0].operation == op and audit[0].outcome == "ok"


@pytest.mark.parametrize("op", sorted(VALID_CALLS))
async def test_operation_denied_without_capability(services, net, op):
    control = services.get("control")
    cap = OPERATIONS[op].capability
    caller = add_agent(services, "caller", capabilities=[c for c in ALL if c != cap])
    with pytest.raises(ControlDenied, match=cap):
        await control.handle(caller.id, op, _args(op, net))
    audit = control.audit(agent=caller.id)
    assert audit[0].operation == op and audit[0].outcome == "denied"


async def test_control_list_shows_only_held_operations(services):
    caller = add_agent(services, "caller", capabilities=["skills.read"])
    result = await services.get("control").handle(caller.id, "control.list", {})
    names = {o["operation"] for o in result["operations"]}
    assert names == {
        "control.list",
        "skills.list",
        "skills.read",
        "skills.history",
        "repos.list",
        "repos.submit",
        "presets.list",
        "presets.read",
    }


async def test_unknown_operation_and_caller(services):
    control = services.get("control")
    caller = add_agent(services, "caller", capabilities=ALL)
    with pytest.raises(ControlError, match="unknown operation"):
        await control.handle(caller.id, "network.destroy", {})
    with pytest.raises(ControlDenied, match="unknown caller"):
        await control.handle("nobody", "network.read", {})


@pytest.mark.parametrize(
    "op,args,message",
    [
        ("network.agent", {}, "agent: required"),
        ("network.agent", {"agent": 5}, "agent: Input should be a valid string"),
        ("network.read", {"extra": 1}, "extra: unknown argument"),
        ("tasks.spawn", {"preset": "worker", "start": "yes"}, "start: Input should be"),
        ("tasks.spawn", {"preset": "nope"}, "unknown preset 'nope'; available:"),
        ("transcripts.read", {"agent": "x", "limit": 100000}, "limit: Input should be less"),
        ("skills.write", {"name": "x", "files": {"SKILL.md": "x"}}, "why: required"),
        ("channels.disconnect", {}, "exactly one of"),
        ("network.agent", {"agent": "ghost"}, "no agent 'ghost'"),
    ],
)
async def test_argument_validation(services, op, args, message):
    caller = add_agent(services, "caller", capabilities=ALL)
    with pytest.raises(ControlError, match=message.replace("(", r"\(")):
        await services.get("control").handle(caller.id, op, args)


async def test_arguments_must_be_an_object(services):
    caller = add_agent(services, "caller", capabilities=ALL)
    with pytest.raises(ControlError, match="JSON object"):
        await services.get("control").handle(caller.id, "network.read", ["x"])
    entry = services.get("control").audit(agent=caller.id)[0]
    assert entry.outcome == "error" and '"_raw"' in entry.args


# ---------------------------------------------------------------------- escalation rules


async def test_configure_cannot_target_self(services):
    caller = add_agent(services, "plumber", capabilities=["agents.configure"])
    with pytest.raises(ControlDenied, match="yourself"):
        await services.get("control").handle(
            caller.id, "agents.configure", {"node": caller.id, "name": "x"}
        )
    assert services.graph.get_agent(caller.id).name == "plumber"


async def test_configure_cannot_grant_unheld_capability(services):
    caller = add_agent(services, "plumber", capabilities=["agents.configure", "skills.read"])
    target = add_agent(services, "target")
    control = services.get("control")
    with pytest.raises(ControlDenied, match="tasks.spawn"):
        await control.handle(
            caller.id, "agents.configure", {"node": "target", "capabilities": ["tasks.spawn"]}
        )
    assert services.graph.get_agent(target.id).capabilities == []
    # Granting a held capability works.
    await control.handle(
        caller.id, "agents.configure", {"node": "target", "capabilities": ["skills.read"]}
    )
    assert services.graph.get_agent(target.id).capabilities == ["skills.read"]
    # A target holding a capability the caller lacks is out of reach entirely (PLAN.md 11.6),
    # even for removing that capability.
    services.graph.update_agent(target.id, capabilities=["skills.read", "tasks.spawn"])
    with pytest.raises(ControlDenied, match="exceed"):
        await control.handle(
            caller.id, "agents.configure", {"node": "target", "capabilities": ["skills.read"]}
        )
    assert services.graph.get_agent(target.id).capabilities == ["skills.read", "tasks.spawn"]


async def test_configure_coordinator_needs_coordinator(services):
    caller = add_agent(services, "plumber", capabilities=["agents.configure"])
    add_agent(services, "target")
    with pytest.raises(ControlDenied, match="coordinator"):
        await services.get("control").handle(
            caller.id, "agents.configure", {"node": "target", "options": {"coordinator": True}}
        )


async def test_spawn_cannot_escalate_through_preset(services):
    caller = add_agent(services, "orch", capabilities=["tasks.spawn", "network.read"])
    with pytest.raises(ControlDenied, match="agents.configure"):
        await services.get("control").handle(caller.id, "tasks.spawn", {"preset": "plumber"})
    assert len(services.graph.agents()) == 1


async def test_spawn_into_a_group_extends_the_channel_that_enters_it(services):
    caller = add_agent(services, "orch", capabilities=["tasks.spawn"])
    group = services.graph.mutate(lambda s: s.add_node(_group("bench")))
    add_agent(services, "old", parent=group.id)
    channel = services.graph.mutate(lambda s: s.connect(caller.id, group.id))
    result = await services.get("control").handle(
        caller.id, "tasks.spawn", {"preset": "worker", "parent": "bench", "start": False}
    )
    assert result["channel"]["id"] == channel.id
    state = services.graph.load()
    assert len(state.channels) == 1
    assert state.recipients_from(channel.id, caller.id) >= {result["agent"]}


async def test_spawns_limits_what_an_agent_creates_whatever_its_preset(services):
    caller = services.get("presets").instantiate("ci-fix")
    assert caller.options.spawns == ["worker"]
    control = services.get("control")
    with pytest.raises(ControlDenied, match="only these presets: worker"):
        await control.handle(caller.id, "tasks.spawn", {"preset": "ci-fix", "start": False})
    result = await control.handle(
        caller.id, "tasks.spawn", {"preset": "worker", "name": "fixer", "start": False}
    )
    assert result["preset"] == "worker" and result["channel"]

    # The limit is a setting of the agent: turned into something else, it is gone.
    def lift(state):
        state.nodes[caller.id].options.spawns = None

    services.graph.mutate(lift)
    await control.handle(
        caller.id, "tasks.spawn", {"preset": "worker", "name": "second", "start": False}
    )
    plain = add_agent(services, "plain", capabilities=["tasks.spawn"], preset="ci-fix")
    await control.handle(plain.id, "tasks.spawn", {"preset": "reviewer", "start": False})


async def test_configure_rank_and_spawns_never_above_the_caller(services):
    control = services.get("control")
    limited = add_agent(
        services, "limited", capabilities=["agents.configure"], options={"spawns": ["worker"]}
    )
    target = add_agent(services, "target")

    async def configure(**options):
        await control.handle(
            limited.id, "agents.configure", {"node": target.id, "options": options}
        )
        return services.graph.get_agent(target.id).options

    assert (await configure(rank="mid", spawns=["worker"])).rank == "mid"
    for options in ({"spawns": ["reviewer"]}, {"spawns_any": True}):
        with pytest.raises(ControlDenied, match="cannot let another agent create more"):
            await configure(**options)


async def test_configure_options_and_group_skills(services):
    services.get("skills").seed_builtins()
    caller = add_agent(services, "plumber", capabilities=["agents.configure"])
    target = add_agent(services, "target")
    group = services.graph.mutate(lambda s: s.add_node(_group("team")))
    control = services.get("control")
    result = await control.handle(
        caller.id,
        "agents.configure",
        {
            "node": "target",
            "role_instructions": "be brief",
            "options": {"wake_interval_s": 600, "wake_prompt": "check"},
        },
    )
    assert set(result["changed"]) == {"role_instructions", "options"}
    agent = services.graph.get_agent(target.id)
    assert agent.options.wake_interval_s == 600 and agent.role_instructions == "be brief"
    with pytest.raises(ControlError, match="at least 60"):
        await control.handle(
            caller.id, "agents.configure", {"node": "target", "options": {"wake_interval_s": 5}}
        )
    with pytest.raises(ControlError, match="only has"):
        await control.handle(
            caller.id, "agents.configure", {"node": "team", "role_instructions": "x"}
        )
    with pytest.raises(ControlError, match="unknown skills"):
        await control.handle(
            caller.id, "agents.configure", {"node": "team", "add_skills": ["ghost"]}
        )
    await control.handle(
        caller.id, "agents.configure", {"node": "team", "add_skills": ["network-messaging"]}
    )
    assert services.graph.get_node(group.id).skills == ["network-messaging"]


# ---------------------------------------------------------------------- tasks.spawn


async def test_spawn_creates_connects_starts_and_delegates(services):
    services.get("skills").seed_builtins()
    caller = add_agent(
        services,
        "orch",
        capabilities=["tasks.spawn", "network.read", "channels.manage", "attention.manage"],
    )
    await services.sessions.start_agent(caller.id)
    result = await services.get("control").handle(
        caller.id, "tasks.spawn", {"preset": "worker", "name": "Builder", "prompt": "build it"}
    )
    # The reply comes before the start finishes; the prompt follows once the agent runs.
    assert result["starting"] and result["delegated"]
    await await_until(lambda: services.sessions.is_running(result["agent"]))
    child = services.graph.get_agent(result["agent"])
    assert child.preset == "worker" and child.name == "Builder" and child.runtime == "fake"
    assert child.role_instructions  # the preset's instructions
    state = services.graph.load()
    assert state.resolve_members(result["channel"]["id"]) == {caller.id, child.id}
    fake = services.runtimes.get("fake")
    prompts = await await_until(
        lambda: fake.sessions.get(child.id) and fake.sessions[child.id].prompts
    )
    assert "build it" in prompts[0] and "delegated by orch" in prompts[0]
    assert result["channel"]["name"] in prompts[0]
    # The preset's skill is in the new agent's view of the shared folder at start.
    view = shared_root(services) / "agents" / child.id / "skills"
    assert (view / "network-messaging" / "SKILL.md").is_file()


async def test_spawn_replies_before_a_slow_start_and_reports_failure(services, monkeypatch):
    caller = add_agent(services, "orch", capabilities=["tasks.spawn"])
    await services.sessions.start_agent(caller.id)
    fake = services.runtimes.get("fake")
    release = asyncio.Event()
    original = fake.start

    async def slow_failing_start(agent):
        await release.wait()
        raise RuntimeError("vault locked")

    monkeypatch.setattr(fake, "start", slow_failing_start)
    result = await asyncio.wait_for(
        services.get("control").handle(caller.id, "tasks.spawn", {"preset": "worker"}), 2
    )
    assert result["starting"] and not services.sessions.is_running(result["agent"])
    assert services.graph.get_agent(result["agent"]).state == "starting"
    release.set()
    await await_until(lambda: services.graph.get_agent(result["agent"]).state == "error")
    notices = await await_until(
        lambda: [p for p in fake.sessions[caller.id].prompts if "failed" in p]
    )
    assert "vault locked" in notices[0] and result["agent"] in notices[0]
    monkeypatch.setattr(fake, "start", original)


async def test_stop_self_refused(services):
    caller = add_agent(services, "orch", capabilities=["tasks.spawn"])
    with pytest.raises(ControlDenied, match="yourself"):
        await services.get("control").handle(caller.id, "tasks.stop", {"agent": caller.id})


async def test_delegate_needs_running_target(services):
    caller = add_agent(services, "orch", capabilities=["tasks.spawn"])
    add_agent(services, "idle-one")
    with pytest.raises(ControlError, match="not running"):
        await services.get("control").handle(
            caller.id, "tasks.delegate", {"agent": "idle-one", "prompt": "go"}
        )


async def test_ambiguous_names_ask_for_ids(services):
    caller = add_agent(services, "orch", capabilities=["network.read"])
    add_agent(services, "twin")
    add_agent(services, "twin")
    with pytest.raises(ControlError, match="ambiguous"):
        await services.get("control").handle(caller.id, "network.agent", {"agent": "twin"})


# ---------------------------------------------------------------------- skills.write


@pytest.mark.parametrize(
    "path",
    ["../evil.md", "/etc/passwd", "references/../../x", "scripts/../../../x", ".hidden", "x.md"],
)
async def test_skill_write_cannot_escape(services, path, tmp_path):
    services.get("skills").seed_builtins()
    caller = add_agent(services, "sm", capabilities=["skills.write"])
    with pytest.raises(ControlError):
        await services.get("control").handle(
            caller.id,
            "skills.write",
            {"name": "network-messaging", "files": {path: "pwned"}, "why": "attack"},
        )
    root = services.config.skills_dir
    assert not (root / "evil.md").exists() and not (root.parent / "x").exists()


@pytest.mark.parametrize("name", ["../x", "Upper", "a/b", ".history", ""])
async def test_skill_write_rejects_bad_names(services, name):
    caller = add_agent(services, "sm", capabilities=["skills.write"])
    with pytest.raises(ControlError):
        await services.get("control").handle(
            caller.id,
            "skills.write",
            {"name": name, "files": {"SKILL.md": "---\nname: x\n---\n"}, "why": "attack"},
        )


async def test_skill_write_records_agent_as_author(services):
    caller = add_agent(services, "sm", capabilities=["skills.write"])
    text = "---\nname: new-skill\ndescription: Does a thing.\n---\n\n# New\n"
    result = await services.get("control").handle(
        caller.id,
        "skills.write",
        {"name": "new-skill", "files": {"SKILL.md": text}, "why": "agents kept forgetting"},
    )
    assert result["created"]
    history = services.get("skills").store.history("new-skill")
    assert history[0].author == caller.id and history[0].why == "agents kept forgetting"
    with pytest.raises(ControlError, match="frontmatter 'name'"):
        await services.get("control").handle(
            caller.id,
            "skills.write",
            {
                "name": "new-skill",
                "files": {"SKILL.md": text.replace("new-skill", "x")},
                "why": "bad",
            },
        )


def test_audit_endpoint(client):
    from agent_dashboard.testing import create_agent

    agent = create_agent(client, "a", capabilities=["network.read"])
    services = client.app.state.services
    control = services.get("control")
    client.portal.call(control.handle, agent["id"], "network.read", {})
    with pytest.raises(ControlDenied):
        client.portal.call(control.handle, agent["id"], "tasks.spawn", {"preset": "worker"})
    rows = client.get("/api/control/audit", params={"agent": agent["id"]}).json()
    assert [r["outcome"] for r in rows] == ["denied", "ok"]
    caps = client.get("/api/capabilities").json()
    assert {c["id"] for c in caps} == set(CAPABILITIES)
    assert all(c["description"] for c in caps)


async def test_spawn_with_a_task_needs_a_name(services):
    caller = add_agent(services, "Lead", capabilities=["tasks.spawn"])
    control = services.get("control")
    with pytest.raises(ControlError, match="name the agent after its part"):
        await control.handle(caller.id, "tasks.spawn", {"preset": "worker", "prompt": "fix it"})
    result = await control.handle(caller.id, "tasks.spawn", {"preset": "worker", "start": False})
    assert "agents.configure" in result["rename"]
