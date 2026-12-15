"""Priority, the board.rate and board.history operations, and the log book (PLAN.md 11.17)."""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities import ControlError
from agent_dashboard.testing import add_agent

OBSERVER = ["tasks.observe", "transcripts.read"]


def call(services, agent, op: str, args: dict | None = None):
    return services.get("control").handle(agent.id, op, args or {})


async def test_rate_keeps_what_the_user_set(services):
    board = services.get("board")
    boss = add_agent(services, "Boss", capabilities=OBSERVER)
    item = board.create("Speed up", priority=4)
    assert (item.priority, item.priority_by) == (4, "user")
    item = board.assign(item.id, project=services.projects.default_id())
    result = await call(
        services, boss, "board.rate", {"task": item.id, "difficulty": 3, "priority": 2}
    )
    assert result["changed"] == ["difficulty"] and result["kept"] == ["priority"]
    item = board.get(item.id)
    assert (item.difficulty, item.difficulty_by, item.priority) == (3, boss.id, 4)
    board.patch(item.id, {"priority": None})
    await call(services, boss, "board.rate", {"task": item.id, "priority": 5})
    assert board.get(item.id).priority_by == boss.id
    with pytest.raises(ControlError, match="difficulty, a priority"):
        await call(services, boss, "board.rate", {"task": item.id})


async def test_closing_writes_the_log_book(services):
    board = services.get("board")
    project = services.projects.default_id()
    boss = add_agent(services, "Boss", capabilities=OBSERVER)
    item = board.assign(board.create("Grid limits", "Name the 8-region limit").id, project=project)
    worker = add_agent(services, "Error text", parent=item.group)
    board.joined(item.id, worker.id)
    await board.drain()
    noted = board.get(item.id)
    board.note_progress(noted, worker.id, "Message names cellScale", 90)
    board.save(noted)
    board.patch(item.id, {"priority": 3})
    board.close(item.id)
    other = board.assign(board.create("Arc A770").id, project=project)
    board.close(other.id)
    page = board.log()
    assert [e.title for e in page.entries] == ["Arc A770", "Grid limits"]  # newest first
    entry = page.entries[1]
    assert entry.members[0].name == "Error text" and entry.members[0].lead
    assert entry.priority == 3 and entry.priority_by == "user"
    assert entry.milestones[-1].text == "Message names cellScale"
    assert [e.title for e in board.log(pattern=r"cell\s*SCALE").entries] == ["Grid limits"]
    assert [e.title for e in board.log(pattern="^arc").entries] == ["Arc A770"]
    # Reopened and closed again: one entry, counted twice; deleting the item keeps it.
    board.reopen(item.id)
    board.close(item.id)
    assert board.log().total == 2 and board.log(pattern="Grid").entries[0].closed == 2
    await board.delete(item.id)
    assert board.log(pattern="Grid").total == 1
    history = await call(services, boss, "board.history", {"search": "grid|arc"})
    # Closed again later, so now the newest.
    assert [e["title"] for e in history["entries"]] == ["Grid limits", "Arc A770"]
    assert history["entries"][0]["team"] == ["Error text"]
    with pytest.raises(ControlError, match="not a regular expression"):
        await call(services, boss, "board.history", {"search": "("})
    board.forget(other.id)
    assert board.log().total == 1


def test_log_book_over_http(client):
    project = client.get("/api/projects").json()[0]["id"]
    item = client.post(
        "/api/board/tasks", json={"title": "Via HTTP", "project": project, "priority": 5}
    ).json()
    assert item["priority"] == 5 and item["priority_by"] == "user"
    patched = client.patch(f"/api/board/tasks/{item['id']}", json={"priority": 1}).json()
    assert patched["priority"] == 1
    client.post(f"/api/board/tasks/{item['id']}/close", json={})
    page = client.get("/api/board/log", params={"q": "via"}).json()
    assert page["total"] == 1 and page["entries"][0]["priority"] == 1
    assert client.get("/api/board/log", params={"q": "["}).status_code == 400
    assert client.get("/api/board/log", params={"project": "elsewhere"}).json()["total"] == 0
    assert client.delete(f"/api/board/log/{item['id']}").status_code == 204
    assert client.get("/api/board/log").json()["total"] == 0
