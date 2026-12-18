"""Skill size and growth (PLAN.md 11.3, Skill maintenance)."""

from __future__ import annotations

from agent_dashboard.skills.store import SOFT_LIMIT_WORDS, SkillStore, body_words
from agent_dashboard.testing import add_agent


def skill_md(name: str, words: int) -> str:
    return f"---\nname: {name}\ndescription: Many words here.\n---\n\n" + "w " * words + "\n"


def test_body_words_skip_the_frontmatter():
    assert body_words(skill_md("x", 7)) == 7
    assert body_words("no frontmatter at all") == 4


def test_history_records_the_size_each_change_replaced(tmp_path):
    store = SkillStore(tmp_path / "skills")
    for words in (10, 50, 700):
        store.update("grow", {"SKILL.md": skill_md("grow", words)}, author="a", why="more")
    assert store.info("grow").words == 700
    assert [r.words for r in store.history("grow")] == [50, 10, None]


def test_api_and_skills_list_show_size_and_limit(client):
    big = skill_md("big", SOFT_LIMIT_WORDS + 1)
    assert client.post("/api/skills", json={"name": "big", "content": big}).status_code < 300
    skill = next(s for s in client.get("/api/skills").json() if s["name"] == "big")
    assert skill["words"] == SOFT_LIMIT_WORDS + 1 and skill["over_limit"] is True
    assert skill["soft_limit"] == SOFT_LIMIT_WORDS
    history = client.get("/api/skills/big/history").json()
    assert history[0]["words"] is None  # the creation replaced nothing


async def test_skills_list_operation_reports_size(services):
    services.get("skills").seed_builtins()
    reader = add_agent(services, "reader", capabilities=["skills.read"])
    result = await services.get("control").handle(reader.id, "skills.list", {})
    assert result["soft_limit_words"] == SOFT_LIMIT_WORDS
    sizes = {s["name"]: s for s in result["skills"]}
    assert sizes["network-coordination"]["words"] < 300
    assert sizes["network-management"]["words"] < 300
    assert not sizes["skill-authoring"]["over_limit"]
    assert not sizes["repo-control"]["over_limit"]
