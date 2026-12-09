"""Skills are published once into the host-owned shared folder (PLAN.md 7.1), never synced into
an agent's mailbox; import respects the path policy; history is pruned."""

from __future__ import annotations

import os

import pytest

from agent_dashboard.skills.store import MAX_REVISIONS
from agent_dashboard.testing import add_agent, await_until, shared_root


def skill_md(name: str, body: str = "body") -> str:
    return f"---\nname: {name}\ndescription: About {name}.\n---\n\n{body}\n"


def snapshot(root):
    return sorted(
        (str(p.relative_to(root)), p.read_bytes() if p.is_file() and not p.is_symlink() else None)
        for p in root.rglob("*")
    )


async def test_planted_skills_symlink_in_mailbox_is_never_followed(services, tmp_path):
    """Finding 1: the agent replaces ``<mailbox>/skills`` by a symlink to a host folder."""
    store = services.get("skills").store
    store.update("demo", {"SKILL.md": skill_md("demo")})
    victim = tmp_path / "victim_home"
    (victim / "thesis").mkdir(parents=True)
    (victim / "thesis" / "ch1.tex").write_text("precious")
    (victim / "demo").mkdir()
    (victim / "demo" / "keep.txt").write_text("keep")
    before = snapshot(victim)

    agent = add_agent(services, "a", skills=["demo"])
    await services.sessions.start_agent(agent.id)
    fake = services.runtimes.get("fake")
    box = fake.mailbox_dir(services.graph.get_agent(agent.id))
    skills_dir = box / "skills"
    if skills_dir.is_dir() and not skills_dir.is_symlink():
        os.rmdir(skills_dir)
    os.symlink(victim, skills_dir)  # planted by the agent

    skills = services.get("skills")
    skills.debounce_s = 0.01
    store.update("demo", {"SKILL.md": skill_md("demo", "v2")})
    services.bus.publish("skill.updated", {"name": "demo"})
    await skills.wait_idle()
    await skills.sync(agent.id)
    await services.sessions.restart_agent(agent.id)
    assert snapshot(victim) == before


async def test_skills_live_in_the_shared_folder(services):
    skills = services.get("skills")
    skills.debounce_s = 0.01
    skills.store.update("alpha", {"SKILL.md": skill_md("alpha")})
    agent = add_agent(services, "a", skills=["alpha"])
    await services.sessions.start_agent(agent.id)
    shared = shared_root(services)
    fake = services.runtimes.get("fake")
    assert (shared / "skills" / "alpha" / "SKILL.md").is_file()
    assert (shared / "bin" / "anet").is_file()
    text = fake.instructions[agent.id]
    assert f"{shared}/skills/alpha/SKILL.md" in text
    # Nothing skill-related is written into the agent-writable mailbox.
    box = fake.mailbox_dir(services.graph.get_agent(agent.id))
    assert not (box / "skills").exists()
    assert not (box / "bin").exists()
    # The per-agent view lists exactly the effective skills.
    view = shared / "agents" / agent.id / "skills"
    await await_until(lambda: sorted(p.name for p in view.iterdir()) == ["alpha"])

    skills.store.update("alpha", {"SKILL.md": skill_md("alpha", "v2")})
    services.bus.publish("skill.updated", {"name": "alpha"})
    await await_until(lambda: "v2" in (shared / "skills/alpha/SKILL.md").read_text())
    skills.store.delete("alpha")
    services.bus.publish("skill.deleted", {"name": "alpha"})
    await await_until(lambda: not (shared / "skills/alpha").exists())
    await skills.wait_idle()


def test_import_respects_the_path_policy(client, tmp_path, monkeypatch):
    """Finding 14: scan and import refuse paths the files package's policy refuses."""
    allowed = tmp_path / "allowed"
    (allowed / "imp").mkdir(parents=True)
    (allowed / "imp" / "SKILL.md").write_text(skill_md("imp"))
    outside = tmp_path / "outside"
    (outside / "sec").mkdir(parents=True)
    (outside / "sec" / "SKILL.md").write_text(skill_md("sec"))
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(allowed))
    scan = client.get("/api/skills/import/scan", params={"path": str(outside)})
    assert scan.status_code == 403
    imported = client.post("/api/skills/import", json={"path": str(outside)})
    assert imported.status_code == 403
    # A symlink inside an allowed root that resolves outside it is refused too.
    os.symlink(outside, allowed / "via-link")
    assert (
        client.get(
            "/api/skills/import/scan", params={"path": str(allowed / "via-link")}
        ).status_code
        == 403
    )
    # The app's own state (protected) is refused even when it lies under an allowed root.
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(tmp_path))
    state_skills = client.app.state.services.config.skills_dir
    assert (
        client.get("/api/skills/import/scan", params={"path": str(state_skills)}).status_code == 403
    )
    ok = client.get("/api/skills/import/scan", params={"path": str(allowed)})
    assert ok.status_code == 200 and [c["name"] for c in ok.json()] == ["imp"]


@pytest.mark.parametrize("extra", [5])
def test_history_is_pruned(tmp_path, extra):
    """Finding 5: every write snapshots the skill; the history keeps a bounded number."""
    from agent_dashboard.skills.store import SkillStore

    store = SkillStore(tmp_path / "skills")
    for i in range(MAX_REVISIONS + extra):
        store.update("demo", {"SKILL.md": skill_md("demo", f"v{i}")}, author="a", why="w")
    assert len(store.history("demo")) == MAX_REVISIONS


async def test_inherited_skills_show_one_source_and_duplicates_are_cleaned(services):
    """A base or preset skill also in the agent's own list shows one source, and the own copy
    is removed at startup (older data)."""
    skills = services.get("skills")
    skills.store.update("network-messaging", {"SKILL.md": skill_md("network-messaging")})
    skills.store.update("extra", {"SKILL.md": skill_md("extra")})
    agent = add_agent(
        services, "orch", preset="orchestrator", skills=["network-messaging", "extra"]
    )
    [base] = [e for e in skills.effective(agent.id) if e.name == "network-messaging"]
    assert [s.kind for s in base.sources] == ["network"]
    assert skills.drop_inherited_duplicates() == [agent.id]
    assert services.graph.get_agent(agent.id).skills == ["extra"]
    assert skills.drop_inherited_duplicates() == []


def test_assigning_an_inherited_skill_does_not_duplicate_it(client):
    services = client.app.state.services
    node = client.post("/api/presets/orchestrator/instantiate", json={"name": "o"}).json()
    assert node["skills"] == []  # preset skills stay on the preset
    r = client.patch(f"/api/nodes/{node['id']}", json={"skills": ["network-messaging"]})
    assert r.status_code == 200 and r.json()["skills"] == []
    effective = services.get("skills").effective(node["id"])
    [base] = [e for e in effective if e.name == "network-messaging"]
    assert [s.kind for s in base.sources] == ["network"]
