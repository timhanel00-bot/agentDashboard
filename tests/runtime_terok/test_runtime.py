"""TerokRuntime against an in-memory terok (no terok, no podman)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_dashboard.config import load_config
from agent_dashboard.runtime import RuntimeFailure
from agent_dashboard.runtime.terok.runtime import (
    MARK_BEGIN,
    MARK_END,
    TerokRuntime,
    replace_marked_block,
    task_slug,
)


async def created(runtime, make_agent, **fields):
    agent = make_agent(**fields)
    await runtime.refresh_projects(force=True)
    agent.runtime_ref = await runtime.create(agent)
    return agent


async def test_describe_has_no_per_agent_project(runtime):
    """PLAN.md 11.3: the terok project is the dashboard project's binding, never an agent
    option; the existing projects are offered for adoption instead."""
    await runtime.refresh_projects(force=True)
    info = runtime.describe()
    assert info.available and info.isolated
    assert info.options_schema["properties"] == {}
    assert "required" not in info.options_schema
    assert runtime.binding_targets() == [
        {"name": "agent-dashboard-test", "owned": True},
        {"name": "new", "owned": False},
    ]


def test_unavailable_runtime_explains_why(dashboard_home):
    runtime = TerokRuntime(load_config(), None, unavailable="terok is not installed")
    info = runtime.describe()
    assert not info.available
    assert "not installed" in info.detail


async def test_create_start_stop_delete(runtime, make_agent, fake_terok):
    agent = await created(runtime, make_agent)
    project, task_id = agent.runtime_ref.split("/")
    assert project == "agent-dashboard-test"
    assert fake_terok.tasks[(project, task_id)]["name"] == task_slug(agent)
    assert (await runtime.status(agent)).state == "stopped"  # created, never started
    # agent-config/ appears at the first start (PLAN.md 9.6); the mailbox is made then.
    assert not runtime.mailbox_dir(agent).exists()

    await runtime.start(agent)
    assert runtime.mailbox_dir(agent).joinpath("outbox").is_dir()
    assert fake_terok.tasks[(project, task_id)]["unrestricted"] == "0"
    status = await runtime.status(agent)
    assert status.state == "running"
    assert any("start" in line for _, line in runtime.progress_log)

    await runtime.stop(agent)
    assert (await runtime.status(agent)).state == "stopped"
    await runtime.delete(agent)
    assert (await runtime.status(agent)).state == "missing"
    assert runtime.task_info(agent) is None
    assert not fake_terok.tasks


async def test_unrestricted_flag_is_passed(runtime, make_agent, fake_terok):
    agent = await created(runtime, make_agent, unrestricted=True)
    await runtime.start(agent)
    assert next(iter(fake_terok.tasks.values()))["unrestricted"] == "1"


async def test_create_requires_project(runtime, make_agent):
    with pytest.raises(RuntimeFailure, match="not ready yet"):
        await runtime.create(make_agent(runtime_options={}))
    with pytest.raises(RuntimeFailure, match="unknown terok project"):
        await runtime.create(make_agent(runtime_options={"project": "nope"}))


async def test_terok_errors_become_runtime_failures(runtime, make_agent, fake_terok):
    agent = await created(runtime, make_agent)
    fake_terok.fail["start"] = "Vault DB unavailable. Check logs for details."
    with pytest.raises(RuntimeFailure, match="Vault DB unavailable"):
        await runtime.start(agent)
    assert agent.id not in runtime.busy


async def test_status_while_busy_reports_starting(runtime, make_agent):
    agent = await created(runtime, make_agent)
    runtime.busy[agent.id] = "starting"
    runtime.progress[agent.id] = "Building image"
    status = await runtime.status(agent)
    assert status.state == "starting" and status.detail == "Building image"


async def test_task_info_and_paths(runtime, make_agent, fake_terok):
    agent = await created(runtime, make_agent)
    info = runtime.task_info(agent)
    project, task_id = agent.runtime_ref.split("/")
    tasks_root = Path(fake_terok.projects[project]["tasks_root"])
    assert info == {
        "project": project,
        "task_id": task_id,
        "container": f"{project}-cli-{task_id}",
        "task_dir": str(tasks_root / task_id),
        "workspace_dir": str(tasks_root / task_id / "workspace-dangerous"),
    }
    assert runtime.workspace_dir(agent) == tasks_root / task_id / "workspace-dangerous"
    assert runtime.mailbox_dir(agent) == tasks_root / task_id / "agent-config" / "network"
    paths = runtime.agent_paths(agent)
    assert paths.mailbox == "/home/dev/.terok/network" and paths.workspace == "/workspace"
    assert paths.shared == "/agentdash"
    assert runtime.task_info(make_agent(id="other")) is None


async def test_state_survives_new_runtime_instance(runtime, make_agent, fake_terok):
    agent = await created(runtime, make_agent)
    again = TerokRuntime(load_config(), fake_terok)  # type: ignore[arg-type]
    assert again.task_info(agent) == runtime.task_info(agent)


def test_marked_block_is_idempotent():
    once = replace_marked_block("terok text\n", "hello")
    twice = replace_marked_block(once, "hello")
    assert once == twice
    assert once.count(MARK_BEGIN) == 1 and once.startswith("terok text")
    changed = replace_marked_block(twice, "bye")
    assert "hello" not in changed and changed.count(MARK_END) == 1


async def test_instructions_reapplied_after_start(runtime, make_agent):
    agent = await created(runtime, make_agent)
    await runtime.start(agent)
    await runtime.install_instructions(agent, "Role: worker")
    path = runtime.mailbox_dir(agent).parent / "instructions.md"
    text = path.read_text()
    assert text.startswith("terok default instructions")
    assert "Role: worker" in text and "/agentdash/bin/anet" in text
    await runtime.install_instructions(agent, "Role: worker")
    assert path.read_text().count(MARK_BEGIN) == 1
    # terok rewrites the file on restart; start re-applies the stored block
    await runtime.stop(agent)
    await runtime.start(agent)
    assert "Role: worker" in path.read_text()
    assert path.read_text().count(MARK_BEGIN) == 1


async def test_skills_linked_for_claude(runtime, make_agent):
    agent = await created(runtime, make_agent)
    await runtime.start(agent)
    await runtime.install_instructions(agent, "x")
    workspace = runtime.workspace_dir(agent)
    link = workspace / ".agents" / "skills"
    assert link.is_symlink() and str(link.readlink()) == f"/agentdash/agents/{agent.id}/skills"
    assert "/.agents/skills" in (workspace / ".git" / "info" / "exclude").read_text()


async def test_embed_copy_and_remove(runtime, make_agent, tmp_path, fake_terok):
    agent = await created(runtime, make_agent)
    await runtime.start(agent)
    source = tmp_path / "data"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "a.txt").write_text("hi")
    (source / "run.sh").write_text("#!/bin/sh\n")
    (source / "run.sh").chmod(0o4755)
    (source / "link").symlink_to("/etc/passwd")
    result = await runtime.embed(agent, source, "copy")
    assert result.target_path == "/workspace/embedded/data"
    workspace = runtime.workspace_dir(agent)
    target = workspace / "embedded" / "data"
    assert (target / "sub" / "a.txt").read_text() == "hi"
    assert not (target / "link").exists() and not (target / "link").is_symlink()
    assert "/workspace/embedded/data" in result.detail
    assert "/embedded/" in (workspace / ".git" / "info" / "exclude").read_text()
    # The archive holds only plain directories and files, relative, without owners or set-id.
    members = fake_terok.archives[-1]
    assert {m.name for m in members} == {
        "payload",
        "payload/sub",
        "payload/sub/a.txt",
        "payload/run.sh",
    }
    assert all(m.isdir() or m.isfile() for m in members)
    assert all(m.uid == 0 and m.uname == "" and not m.mode & 0o7000 for m in members)
    # Everything went through the container as the agent's user.
    assert {e[3] for e in fake_terok.execs} == {"dev"}
    second = await runtime.embed(agent, source, "copy")
    assert second.target_path == "/workspace/embedded/data-2"
    await runtime.remove_embed(agent, result.target_path)
    assert not target.exists()
    with pytest.raises(RuntimeFailure):
        await runtime.remove_embed(agent, str(workspace / "README.md"))
    with pytest.raises(RuntimeFailure):
        await runtime.remove_embed(agent, "/workspace/embedded/../../etc")


async def test_embed_link_changes_project_and_recreates(runtime, make_agent, fake_terok, tmp_path):
    agent = await created(runtime, make_agent)
    await runtime.start(agent)
    source = tmp_path / "ref data"
    source.mkdir()
    preview = runtime.link_preview(agent, source)
    assert preview["owned"] and not preview["needs_second_confirmation"]
    target = preview["agent_path"]
    assert target.startswith("/agentdash/links/ref-data-")

    shared_args = list(fake_terok.projects["agent-dashboard-test"]["podman_args"])
    result = await runtime.embed(agent, source, "link")
    assert result.target_path == target
    args = fake_terok.projects["agent-dashboard-test"]["podman_args"]
    assert args == [*shared_args, "--volume", f"{source.resolve()}:{target}:ro,z"]
    # The mount point exists in the (read-only mounted) shared folder.
    assert (runtime.shared_folders.all()[0].links / target.rsplit("/", 1)[1]).is_dir()
    # Linking the same source again reuses the mount.
    assert (await runtime.embed(agent, source, "link")).target_path == target
    assert fake_terok.projects["agent-dashboard-test"]["podman_args"] == args

    fake_terok.calls.clear()
    await runtime.start(agent)  # container exists: recreated so the mount applies
    assert ("recreate", *agent.runtime_ref.split("/")) in fake_terok.calls
    fake_terok.calls.clear()
    await runtime.start(agent)
    assert not any(c[0] == "recreate" for c in fake_terok.calls)

    await runtime.remove_embed(agent, result.target_path)
    assert fake_terok.projects["agent-dashboard-test"]["podman_args"] == shared_args
    assert not (runtime.shared_folders.all()[0].links / target.rsplit("/", 1)[1]).exists()


async def test_link_into_foreign_project_needs_confirmation(
    runtime, make_agent, fake_terok, tmp_path
):
    agent = await created(runtime, make_agent, runtime_options={"project": "new"})
    preview = runtime.link_preview(agent, tmp_path)
    assert preview["needs_second_confirmation"]
    with pytest.raises(RuntimeFailure, match="confirm_project='new'"):
        await runtime.embed(agent, tmp_path, "link")
    assert fake_terok.projects["new"]["podman_args"] == []
    await runtime.embed(agent, tmp_path, "link", confirm_project="new")
    assert fake_terok.projects["new"]["podman_args"][1].endswith(":ro,z")


OLD_IMAGE = (
    "InputProtocolMismatch: Image 'agentdash-abcd:l2-cli' lacks the read-only task-input "
    "protocol. Rebuild the agent and project images, then recreate the task."
)


async def test_image_of_an_older_terok_is_rebuilt_then_recreated(runtime, make_agent, fake_terok):
    project = "agentdash-abcd"
    fake_terok.projects[project] = {**fake_terok.projects["agent-dashboard-test"], "name": project}
    fake_terok.mount_shared(project, load_config().shared_dir)
    agent = await created(runtime, make_agent, runtime_options={"project": project})
    fake_terok.fail["start"] = OLD_IMAGE
    plain_call = fake_terok.call

    async def call(command, *args, progress=None):
        if command == "build-image":
            fake_terok.fail.pop("start")  # the new image has the protocol
        return await plain_call(command, *args, progress=progress)

    fake_terok.call = call
    await runtime.start(agent)
    assert fake_terok.builds == [project]
    assert (await runtime.status(agent)).state == "running"
    assert any("older terok" in line for _, line in runtime.progress_log)


async def test_older_image_of_an_adopted_project_names_the_build_command(
    runtime, make_agent, fake_terok
):
    agent = await created(runtime, make_agent)
    fake_terok.fail["start"] = OLD_IMAGE
    with pytest.raises(RuntimeFailure, match="terok project build agent-dashboard-test"):
        await runtime.start(agent)
    assert fake_terok.builds == []


async def test_a_fresh_container_keeps_the_agents_own_files(runtime, make_agent, fake_terok):
    agent = await created(runtime, make_agent)
    await runtime.start(agent)
    work = fake_terok.container_root / "home/dev/work"
    work.mkdir(parents=True)
    (work / "notes.md").write_text("only here")
    fake_terok.diff = (
        "C /home/dev\nA /home/dev/work\nA /home/dev/work/notes.md\nA /home/dev/.cache\n"
        "A /tmp/.terok\nA /tmp/terok-vault.sock\nA /opt/agentdash-compute\nD /tmp/old\n"
    )
    recreated = lambda: any(c[0] == "recreate" for c in fake_terok.calls)  # noqa: E731
    runtime.mark_recreate(agent)
    await runtime.start(agent)
    assert recreated()
    (saved,) = runtime.workspace_dir(agent).glob("from-old-container-*")
    assert (saved / "home/dev/work/notes.md").read_text() == "only here"
    assert sorted(p.name for p in saved.iterdir()) == [".gitignore", "home"]
    assert any(saved.name in line for _, line in runtime.progress_log)

    # What cannot be copied is not thrown away: the old container stays, and the mark too.
    fake_terok.calls.clear()
    fake_terok.diff += "A /tmp/gone\n"
    runtime.mark_recreate(agent)
    with pytest.raises(RuntimeFailure, match="/tmp/gone"):
        await runtime.start(agent)
    assert not recreated() and runtime._load_state(agent)["recreate"]
    assert len(list(runtime.workspace_dir(agent).glob("from-old-container-*"))) == 1
    assert not list(Path(runtime._load_state(agent)["task_dir"]).glob("saving-*"))
