"""Effective skills through groups and presets, the shared-folder views, and the skills API."""

from __future__ import annotations

from agent_dashboard.domain.graph import GroupNode
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent, await_until, create_agent, shared_root, wait_until


def skill_md(name: str, body: str = "body") -> str:
    return f"---\nname: {name}\ndescription: About {name}.\n---\n\n{body}\n"


def add_group(services, name, parent=None, skills=()):
    group = GroupNode(id=new_id(), name=name, parent=parent, skills=list(skills))
    return services.graph.mutate(lambda s: s.add_node(group))


def make_skills(services, *names):
    store = services.get("skills").store
    for name in names:
        store.update(name, {"SKILL.md": skill_md(name)})


async def test_effective_through_nested_groups(services):
    make_skills(services, "own", "inner", "outer", "network-messaging")
    outer = add_group(services, "outer", skills=["outer", "own"])
    inner = add_group(services, "inner", parent=outer.id, skills=["inner"])
    agent = add_agent(services, "a", parent=inner.id, skills=["own", "ghost"])
    effective = services.get("skills").effective(agent.id)
    assert [e.name for e in effective] == [
        "own",
        "ghost",
        "inner",
        "outer",
        "network-messaging",
    ]
    by_name = {e.name: e for e in effective}
    assert [s.kind for s in by_name["own"].sources] == ["agent", "group"]
    assert by_name["own"].sources[1].id == outer.id
    assert by_name["ghost"].missing
    # A base skill shows one source, "every agent".
    assert [s.kind for s in by_name["network-messaging"].sources] == ["network"]
    # A group's effective set includes its ancestors' skills.
    group_effective = services.get("skills").effective_for(services.graph.load(), inner.id)
    assert [e.name for e in group_effective] == ["inner", "outer", "own"]


async def test_blank_agent_gets_the_messaging_skill(services):
    """An agent without a preset still gets network-messaging, or it cannot use its channels."""
    make_skills(services, "network-messaging")
    agent = add_agent(services, "blank")
    effective = services.get("skills").effective(agent.id)
    assert [e.name for e in effective] == ["network-messaging"]
    assert [s.kind for s in effective[0].sources] == ["network"]
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake")
    shared = shared_root(services)
    assert (shared / "agents" / agent.id / "skills" / "network-messaging" / "SKILL.md").is_file()
    assert "## Agent network" in fake.instructions[agent.id]
    assert (shared / "bin" / "anet").is_file()


async def test_sync_at_start_and_on_change(services):
    skills = services.get("skills")
    skills.debounce_s = 0.01
    make_skills(services, "alpha", "beta")
    group = add_group(services, "team", skills=["beta"])
    agent = add_agent(services, "a", parent=group.id, skills=["alpha"])
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake")
    box = shared_root(services) / "agents" / agent.id / "skills"
    assert sorted(p.name for p in box.iterdir()) == ["alpha", "beta"]
    # The skill index is in the installed instructions and names the shared folder.
    assert "`alpha`: About alpha." in fake.instructions[agent.id]
    assert f"{shared_root(services)}/skills/beta/SKILL.md" in fake.instructions[agent.id]

    # Editing a skill re-syncs and re-installs the instructions.
    skills.store.update("alpha", {"SKILL.md": skill_md("alpha", "v2")})
    services.bus.publish("skill.updated", {"name": "alpha"})
    await await_until(lambda: "v2" in (box / "alpha" / "SKILL.md").read_text())

    # Removing a group skill removes it from the mailbox.
    services.graph.mutate(lambda s: setattr(s.group(group.id), "skills", []))
    await await_until(lambda: not (box / "beta").exists())

    # Adding a skill to the agent adds it, and the index follows.
    make_skills(services, "gamma")
    services.graph.update_agent(agent.id, skills=["alpha", "gamma"])
    await await_until(lambda: (box / "gamma" / "SKILL.md").is_file())
    await await_until(lambda: "`gamma`" in fake.instructions[agent.id])
    await skills.wait_idle()


async def test_sync_after_agent_writes_skill(services):
    skills = services.get("skills")
    skills.debounce_s = 0.01
    make_skills(services, "alpha")
    user = add_agent(services, "user-of-alpha", skills=["alpha"])
    writer = add_agent(services, "sm", capabilities=["skills.write"])
    await services.sessions.start_agent(user.id)
    await services.get("control").handle(
        writer.id,
        "skills.write",
        {"name": "alpha", "files": {"SKILL.md": skill_md("alpha", "improved")}, "why": "clarify"},
    )
    shared = shared_root(services)
    await await_until(lambda: "improved" in (shared / "skills/alpha/SKILL.md").read_text())
    await skills.wait_idle()


def test_skills_api(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(tmp_path))
    services = client.app.state.services
    names = {s["name"] for s in client.get("/api/skills").json()}
    assert "network-messaging" in names  # seeded at startup
    created = client.post("/api/skills", json={"name": "demo", "description": "A demo."})
    assert created.status_code == 201, created.text
    assert "description: A demo." in created.json()["content"]
    assert client.post("/api/skills", json={"name": "demo"}).status_code == 409
    assert client.post("/api/skills", json={"name": "Bad Name"}).status_code == 400
    updated = client.put(
        "/api/skills/demo",
        json={"files": {"references/r.md": "ref"}, "why": "add a reference"},
    ).json()
    assert updated["files"] == ["SKILL.md", "references/r.md"]
    bad = client.put("/api/skills/demo", json={"files": {"../x": "y"}})
    assert bad.status_code == 400
    assert (
        client.get("/api/skills/demo/file", params={"path": "references/r.md"}).json()["content"]
        == "ref"
    )
    history = client.get("/api/skills/demo/history").json()
    assert [h["action"] for h in history] == ["write", "create"]
    old = client.get(f"/api/skills/demo/history/{history[0]['id']}").json()
    assert [f["path"] for f in old] == ["SKILL.md"]
    reverted = client.post("/api/skills/demo/revert", json={"revision": history[0]["id"]})
    assert reverted.json()["files"] == ["SKILL.md"]
    assert client.get("/api/skills/nope").status_code == 404

    agent = create_agent(client, "a", skills=["demo"], preset="worker")
    group = client.post("/api/nodes", json={"kind": "group", "name": "g", "skills": ["demo"]})
    usage = client.get("/api/skills/demo/usage").json()
    assert {(u["kind"], u["direct"]) for u in usage} == {("agent", True), ("group", True)}
    usage = client.get("/api/skills/network-messaging/usage").json()
    assert ("preset", "worker") in {(u["kind"], u["id"]) for u in usage}
    assert ("agent", agent["id"], False) in {(u["kind"], u["id"], u["direct"]) for u in usage}
    effective = client.get(f"/api/effective-skills/{agent['id']}").json()
    assert [e["name"] for e in effective] == ["demo", "network-messaging"]
    assert client.get(f"/api/effective-skills/{group.json()['id']}").status_code == 200

    # Import from a host directory.
    host = tmp_path / "host"
    (host / "imp").mkdir(parents=True)
    (host / "imp" / "SKILL.md").write_text(skill_md("imp"))
    (host / "broken").mkdir()
    (host / "broken" / "SKILL.md").write_text("nothing")
    scan = {
        c["name"]: c
        for c in client.get("/api/skills/import/scan", params={"path": str(host)}).json()
    }
    assert scan["imp"]["valid"] and not scan["broken"]["valid"]
    outcomes = client.post("/api/skills/import", json={"path": str(host)}).json()
    assert {o["name"]: o["outcome"] for o in outcomes} == {"imp": "imported", "broken": "error"}
    assert services.get("skills").store.exists("imp")
    assert client.get("/api/skills/import/scan", params={"path": "relative"}).status_code == 400

    assert client.delete("/api/skills/demo").status_code == 204
    assert client.get("/api/skills/demo").status_code == 404
    wait_until(lambda: True)


async def test_builtin_refresh_preserves_direct_edits(services, tmp_path):
    skills = services.get("skills")
    source = tmp_path / "source"
    bundled = source / "rules" / "SKILL.md"
    bundled.parent.mkdir(parents=True)
    bundled.write_text(skill_md("rules", "original"))
    assert skills.seed_builtins(source) == ["rules"]
    bundled.write_text(skill_md("rules", "revised"))
    assert skills.seed_builtins(source) == ["rules"]
    live = skills.store.root / "rules" / "SKILL.md"
    live.write_text(skill_md("rules", "local rule"))
    bundled.write_text(skill_md("rules", "third"))
    assert skills.seed_builtins(source) == []
    assert "local rule" in live.read_text()


async def test_first_upgrade_preserves_untracked_builtin_edits(services, tmp_path):
    skills = services.get("skills")
    original = {"SKILL.md": skill_md("rules", "manual edit").encode()}
    skills.store.put("rules", original, "builtin")
    source = tmp_path / "source"
    bundled = source / "rules" / "SKILL.md"
    bundled.parent.mkdir(parents=True)
    bundled.write_text(skill_md("rules", "changed upstream"))
    assert skills.seed_builtins(source) == []
    assert skills.store.files("rules") == original
