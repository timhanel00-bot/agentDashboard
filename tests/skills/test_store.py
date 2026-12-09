"""Skill store: layout validation, revisions, revert, import and path escapes."""

from __future__ import annotations

import pytest

from agent_dashboard.skills.store import SkillError, SkillNotFound, SkillStore, check_rel_path


def skill_md(name: str, description: str = "Does things.", body: str = "body") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n"


@pytest.fixture
def store(tmp_path):
    return SkillStore(tmp_path / "skills")


def test_create_edit_history_and_revert(store):
    store.update("demo", {"SKILL.md": skill_md("demo", body="v1")}, author="user", why="new")
    store.update("demo", {"SKILL.md": skill_md("demo", body="v2")}, author="agent1", why="fix")
    store.update("demo", {"references/notes.md": "notes"}, author="agent2", why="add notes")
    info = store.info("demo")
    assert info.files == ["SKILL.md", "references/notes.md"] and info.revisions == 3
    history = store.history("demo")
    assert [(r.author, r.action, r.existed) for r in history] == [
        ("agent2", "write", True),
        ("agent1", "write", True),
        ("user", "create", False),
    ]
    # Revert the "fix" change: back to v1 without notes.
    assert store.revert("demo", history[1].id, author="user")
    assert "v1" in store.read_file("demo", "SKILL.md")
    assert store.info("demo").files == ["SKILL.md"]
    assert store.history("demo")[0].action == "revert"
    # Revert the revert: v2 with notes again.
    assert store.revert("demo", store.history("demo")[0].id)
    assert store.info("demo").files == ["SKILL.md", "references/notes.md"]
    # Reverting the creation deletes the skill; history stays.
    assert not store.revert("demo", history[2].id)
    assert not store.exists("demo")
    assert store.history("demo")[0].action == "delete"
    # ... and the deletion can be reverted.
    assert store.revert("demo", store.history("demo")[0].id)
    assert store.exists("demo")


def test_unchanged_write_records_nothing(store):
    store.update("demo", {"SKILL.md": skill_md("demo")})
    store.update("demo", {"SKILL.md": skill_md("demo")})
    assert len(store.history("demo")) == 1


@pytest.mark.parametrize(
    "files,message",
    [
        ({"SKILL.md": "no frontmatter"}, "frontmatter"),
        ({"SKILL.md": "---\nname: demo\n"}, "not closed"),
        ({"SKILL.md": skill_md("other")}, "must be 'demo'"),
        ({"SKILL.md": "---\nname: demo\n---\n"}, "description"),
        ({"SKILL.md": "---\nname: demo\ndescription: [unclosed\n---\n"}, "YAML"),
        ({"SKILL.md": skill_md("demo"), "notes.md": "x"}, "under references"),
        ({"SKILL.md": skill_md("demo"), "references/a/../../../x": "x"}, "'..'"),
        ({"SKILL.md": skill_md("demo"), "scripts/big.sh": "x" * 300_000}, "larger"),
    ],
)
def test_layout_validation(store, files, message):
    with pytest.raises(SkillError, match=message):
        store.update("demo", files)
    assert not store.exists("demo")


@pytest.mark.parametrize(
    "path", ["../x", "/abs", "references/../../x", "", ".git/config", "references\\..\\x", "a"]
)
def test_rel_path_rejects_escapes(path):
    with pytest.raises(SkillError):
        check_rel_path(path)


def test_read_file_cannot_escape(store, tmp_path):
    store.update("demo", {"SKILL.md": skill_md("demo")})
    (tmp_path / "secret.txt").write_text("secret")
    with pytest.raises(SkillError):
        store.read_file("demo", "../../secret.txt")
    with pytest.raises(SkillNotFound):
        store.read_file("demo", "references/none.md")
    with pytest.raises(SkillError):
        store.info("../skills")


def test_import_dir(store, tmp_path):
    source = tmp_path / "host" / "my-skill"
    (source / "scripts").mkdir(parents=True)
    (source / "SKILL.md").write_text(skill_md("my-skill"))
    (source / "scripts" / "run.sh").write_text("echo hi")
    (source / "scripts" / "__pycache__").mkdir()
    (source / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    assert store.import_dir(source) == ("my-skill", "imported")
    assert store.info("my-skill").files == ["SKILL.md", "scripts/run.sh"]
    assert store.import_dir(source) == ("my-skill", "unchanged")
    (source / "scripts" / "run.sh").write_text("echo changed")
    assert store.import_dir(source) == ("my-skill", "exists")
    assert store.import_dir(source, overwrite=True) == ("my-skill", "updated")
    link = tmp_path / "host" / "linked"
    link.mkdir()
    (link / "SKILL.md").write_text(skill_md("linked"))
    (link / "references").mkdir()
    (link / "references" / "x").symlink_to(tmp_path / "host" / "my-skill" / "SKILL.md")
    with pytest.raises(SkillError, match="symlink"):
        store.import_dir(link)
