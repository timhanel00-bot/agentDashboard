"""Findings 2, 3 and 13: the agent controls everything in its task's ``agent-config/`` and
``workspace-dangerous/`` and plants symlinks there. The host must neither write through them,
nor read through them, nor delete through them. Every write happens in the container (here the
fake podman seam, which, like the container, never resolves to the host's files)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def tree(root: Path) -> list[tuple[str, bytes | None]]:
    return sorted(
        (str(p.relative_to(root)), p.read_bytes() if p.is_file() and not p.is_symlink() else None)
        for p in root.rglob("*")
    )


@pytest.fixture
def victim(tmp_path) -> Path:
    home = tmp_path / "victim"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("-----BEGIN PRIVATE KEY----- SECRET\n")
    (home / ".bashrc").write_text("# user's bashrc\n")
    (home / "thesis").mkdir()
    (home / "thesis" / "ch1.tex").write_text("precious")
    return home


async def started(runtime, make_agent):
    agent = make_agent()
    await runtime.refresh_projects(force=True)
    agent.runtime_ref = await runtime.create(agent)
    await runtime.start(agent)
    return agent


async def test_planted_instructions_symlinks(runtime, make_agent, victim):
    """Reviewer's t_instr/t_read: instructions.md and instructions.md.tmp as symlinks."""
    agent = await started(runtime, make_agent)
    config = runtime.mailbox_dir(agent).parent
    before = tree(victim)
    (config / "instructions.md").unlink()
    os.symlink(victim / ".ssh" / "id_rsa", config / "instructions.md")
    os.symlink(victim / ".bashrc", config / "instructions.md.tmp")
    await runtime.install_instructions(agent, "role text")
    assert tree(victim) == before
    written = (config / "instructions.md").read_text()
    assert "role text" in written and "SECRET" not in written
    assert not (config / "instructions.md").is_symlink()
    # A restart re-applies the block the same way.
    await runtime.restart(agent)
    assert tree(victim) == before


async def test_planted_git_and_skills_links(runtime, make_agent, victim, fake_terok):
    agent = await started(runtime, make_agent)
    workspace = runtime.workspace_dir(agent)
    before = tree(victim)
    exclude = workspace / ".git" / "info" / "exclude"
    exclude.unlink(missing_ok=True)
    os.symlink(victim / ".bashrc", exclude)
    os.symlink(victim, workspace / ".claude")
    await runtime.install_instructions(agent, "x")
    assert tree(victim) == before


async def test_planted_embedded_symlink(runtime, make_agent, victim, tmp_path):
    agent = await started(runtime, make_agent)
    workspace = runtime.workspace_dir(agent)
    os.symlink(victim, workspace / "embedded")
    before = tree(victim)
    source = tmp_path / "stage" / "data"
    source.mkdir(parents=True)
    (source / "a.txt").write_text("a")
    with pytest.raises(Exception):  # noqa: B017 - refused in the container, never followed
        await runtime.embed(agent, source, "copy")
    assert tree(victim) == before
    # Removal of a "copy" named like a victim folder deletes nothing outside.
    with pytest.raises(Exception):  # noqa: B017
        await runtime.remove_embed(agent, "/workspace/embedded/thesis")
    assert tree(victim) == before


async def test_planted_mailbox_symlink(runtime, make_agent, victim):
    """``agent-config/network`` replaced by a symlink: the mailbox is recreated beside it."""
    agent = await started(runtime, make_agent)
    mailbox = runtime.mailbox_dir(agent)
    import shutil

    shutil.rmtree(mailbox)
    os.symlink(victim, mailbox)
    before = tree(victim)
    await runtime.start(agent)
    assert tree(victim) == before
    assert mailbox.is_dir() and not mailbox.is_symlink()
