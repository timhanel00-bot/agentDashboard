"""presets.list|read for everyone, presets.create|configure|delete with the user-granted
``presets.configure`` capability, bounded like ``agents.configure``."""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.capabilities.registry import USER_GRANTED
from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.testing import add_agent

EDITOR = ["presets.configure", "skills.read", "network.read"]


def _setup(services, capabilities=EDITOR, **fields):
    services.get("skills").seed_builtins()
    return add_agent(services, "Preset editor", capabilities=capabilities, **fields)


async def test_presets_are_listed_for_everyone_and_changed_only_with_the_capability(services):
    plain = _setup(services, capabilities=[])
    control = services.get("control")
    listed = await control.handle(plain.id, "presets.list", {})
    assert {"worker", "orchestrator"} <= {p["id"] for p in listed["presets"]}
    worker = await control.handle(plain.id, "presets.read", {"preset": "Worker"})
    assert worker["id"] == "worker" and worker["instructions"]
    for op, args in [
        ("presets.create", {"name": "Writer"}),
        ("presets.configure", {"preset": "worker", "add_skills": ["repo-workflow"]}),
        ("presets.delete", {"preset": "worker"}),
    ]:
        with pytest.raises(ControlDenied):
            await control.handle(plain.id, op, args)
    # Only the user grants it: no agent hands it out or puts it into a preset.
    assert "presets.configure" in USER_GRANTED


async def test_a_built_in_preset_gets_skills_as_the_users_version_and_agents_keep_theirs(
    services,
):
    caller = _setup(services)
    control = services.get("control")
    presets = services.get("presets")
    before = presets.get("worker")
    made = presets.build_agent(before, services.graph.load(), name="Old worker")
    result = await control.handle(
        caller.id,
        "presets.configure",
        {"preset": "worker", "add_skills": ["skill-authoring"], "description": "Writes code."},
    )
    assert "own version of the built-in preset" in result["note"]
    after = presets.get("worker")
    assert after.source == "user" and after.overrides_builtin
    assert after.skills == [*before.skills, "skill-authoring"]
    assert after.description == "Writes code."
    # Everything else is kept, including what it inherits (CLI, model, thinking) and the logo.
    assert (after.instructions, after.capabilities, after.icon) == (
        before.instructions, before.capabilities, before.icon,
    )  # fmt: skip
    assert (after.default_cli, after.default_thinking) == (
        before.default_cli,
        before.default_thinking,
    )
    assert made.skills == starting(before)
    # Deleting the user's version brings the built-in one back.
    gone = await control.handle(caller.id, "presets.delete", {"preset": "worker"})
    assert gone == {"deleted": "worker", "builtin_back": True}
    assert presets.get("worker").source == "builtin"
    with pytest.raises(ControlError, match="built-in"):
        await control.handle(caller.id, "presets.delete", {"preset": "worker"})


def starting(preset):
    from agent_dashboard.presets.service import starting_skills  # noqa: PLC0415

    return starting_skills(preset)


async def test_create_from_nothing_or_a_copy_without_what_only_the_user_sets(services):
    caller = _setup(services)
    control = services.get("control")
    presets = services.get("presets")
    made = await control.handle(
        caller.id,
        "presets.create",
        {
            "name": "Technical writer",
            "description": "Writes and edits documentation.",
            "instructions": "Write clear docs.",
            "skills": ["repo-workflow"],
            "capabilities": ["skills.read"],
            "options": {"wake_interval_s": 600, "wake_prompt": "check docs"},
        },
    )
    writer = presets.get(made["id"])
    assert (writer.source, writer.skills, writer.capabilities) == (
        "user", ["repo-workflow"], ["skills.read"],
    )  # fmt: skip
    assert writer.instructions.strip() == "Write clear docs." and writer.wake_interval_s == 600
    copy = await control.handle(
        caller.id, "presets.create", {"name": "Doc reviewer", "copy_of": "Technical writer"}
    )
    copied = presets.get(copy["id"])
    assert copied.skills == ["repo-workflow"] and copied.instructions == writer.instructions
    assert copied.default_cli and not copied.files and copied.runtime is None


async def test_no_preset_carries_more_than_the_caller_could_hand_out(services):
    caller = _setup(services, rank=None)
    control = services.get("control")
    refused = [
        # A capability it lacks, a user-granted one, a manager, a rank above its own.
        ({"name": "A", "capabilities": ["transcripts.read"]}, "do not hold"),
        ({"name": "B", "capabilities": ["presets.configure"]}, "only the user"),
        ({"name": "C", "options": {"manager": True}}, "only the user makes manager presets"),
        ({"name": "D", "options": {"coordinator": True}}, "coordinator"),
        ({"name": "E", "options": {"rank": "top"}}, "above yourself"),
        ({"name": "F", "skills": ["no-such-skill"]}, "unknown skills"),
    ]
    for args, match in refused:
        with pytest.raises((ControlDenied, ControlError), match=match):
            await control.handle(caller.id, "presets.create", args)
    assert {p.name for p in services.get("presets").all()}.isdisjoint("ABCDEF")
    # Presets that already carry more stay the user's: the orchestrator (a manager), the
    # plumber (agents.configure), a coordinator preset for a plain caller.
    for preset, match in [
        ("orchestrator", "makes managers"),
        ("plumber", "could not hand out"),
        ("coordinator", "makes coordinators"),
    ]:
        with pytest.raises(ControlDenied, match=match):
            await control.handle(
                caller.id, "presets.configure", {"preset": preset, "description": "x"}
            )
        with pytest.raises(ControlDenied, match=match):
            await control.handle(caller.id, "presets.delete", {"preset": preset})


async def test_a_coordinator_may_keep_coordinator_presets_and_spawns_stay_within_its_own(
    services,
):
    caller = _setup(services, options=AgentOptions(coordinator=True, rank="mid", spawns=["worker"]))
    control = services.get("control")
    await control.handle(
        caller.id, "presets.configure", {"preset": "coordinator", "add_skills": ["repo-workflow"]}
    )
    assert "repo-workflow" in services.get("presets").get("coordinator").skills
    with pytest.raises(ControlDenied, match="you may create only worker"):
        await control.handle(
            caller.id,
            "presets.create",
            {"name": "Lead", "options": {"spawns": ["worker", "reviewer"]}},
        )
    made = await control.handle(
        caller.id, "presets.create", {"name": "Lead", "options": {"spawns": ["worker"]}}
    )
    assert made["spawns"] == ["worker"]
