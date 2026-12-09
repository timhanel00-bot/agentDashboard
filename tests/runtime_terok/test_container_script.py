"""The real container script (``container.SCRIPT``) and ``TerokCli.exec``, run without a
container: a stand-in ``podman`` drops the ``exec ... <container>`` arguments and runs the rest
on the host, in temporary directories. This checks the script's own symlink behaviour (inside a
container the same rules apply to container paths) and that the archive is streamed from a
worker thread.

``AGENT_DASHBOARD_PODMAN_TEST=1`` also runs the script in a throwaway, network-less container
of the test image (``localhost/agent-dashboard-test:l2-cli``) with a planted symlink.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from agent_dashboard.runtime import RuntimeFailure
from agent_dashboard.runtime.terok.cli import TerokCli
from agent_dashboard.runtime.terok.container import ContainerFiles, candidates

FAKE_PODMAN = """#!/bin/sh
# exec -i --user USER -w / CONTAINER argv...
shift 7
exec "$@"
"""


@pytest.fixture
def files(tmp_path) -> ContainerFiles:
    podman = tmp_path / "podman"
    podman.write_text(FAKE_PODMAN)
    podman.chmod(0o755)
    cli = TerokCli(Path("python"), podman=str(podman))
    return ContainerFiles(cli.exec, "c1")


@pytest.fixture
def victim(tmp_path) -> Path:
    home = tmp_path / "victim"
    (home / "thesis").mkdir(parents=True)
    (home / "thesis" / "ch1.tex").write_text("precious")
    (home / ".bashrc").write_text("# bashrc\n")
    return home


def tree(root: Path):
    return sorted(
        (str(p.relative_to(root)), p.read_bytes() if p.is_file() and not p.is_symlink() else None)
        for p in root.rglob("*")
    )


async def test_write_replaces_a_planted_symlink(files, tmp_path, victim):
    config = tmp_path / "config"
    config.mkdir()
    before = tree(victim)
    os.symlink(victim / ".bashrc", config / "instructions.md")
    await files.write(str(config / "instructions.md"), b"managed\n")
    assert tree(victim) == before
    assert not (config / "instructions.md").is_symlink()
    assert (config / "instructions.md").read_bytes() == b"managed\n"
    assert await files.read(str(config / "instructions.md")) == b"managed\n"
    assert await files.read(str(config / "missing.md")) == b""
    (config / "big").write_bytes(b"x" * 100)
    assert await files.read(str(config / "big"), limit=10) is None


async def test_put_streams_a_clean_archive(files, tmp_path, victim):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = tmp_path / "stage" / "data"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "a.txt").write_text("a")
    (source / "tool").write_text("#!/bin/sh\n")
    (source / "tool").chmod(0o4755)
    (source / "escape").symlink_to(victim)
    os.mkfifo(source / "fifo")
    embedded = workspace / "embedded"
    embedded.mkdir()
    os.symlink(victim / "thesis", embedded / "data")  # planted where the copy would go
    before = tree(victim)
    target = await files.put(str(embedded), candidates("data"), source)
    assert target == f"{embedded}/data-2"
    assert tree(victim) == before
    placed = embedded / "data-2"
    assert (placed / "sub" / "a.txt").read_text() == "a"
    assert not (placed / "escape").exists() and not (placed / "escape").is_symlink()
    assert not (placed / "fifo").exists()
    assert not (placed / "tool").stat().st_mode & 0o7000
    assert [p.name for p in embedded.iterdir() if p.name.startswith(".agentdash")] == []


async def test_remove_and_exclude_never_follow(files, tmp_path, victim):
    workspace = tmp_path / "workspace"
    (workspace / "embedded").mkdir(parents=True)
    os.symlink(victim / "thesis", workspace / "embedded" / "thesis")
    before = tree(victim)
    await files.remove(str(workspace / "embedded" / "thesis"))
    assert tree(victim) == before and not (workspace / "embedded" / "thesis").is_symlink()
    assert await files.exclude(str(workspace), "/embedded/") is False  # not a checkout
    (workspace / ".git" / "info").mkdir(parents=True)
    assert await files.exclude(str(workspace), "/embedded/") is True
    assert await files.exclude(str(workspace), "/embedded/") is True
    assert (workspace / ".git/info/exclude").read_text() == "/embedded/\n"
    assert await files.link_skills(str(workspace), "/agentdash/agents/a/skills") == "linked"
    assert await files.link_skills(str(workspace), "/agentdash/agents/a/skills") == "exists"


async def test_failure_is_a_runtime_failure(files, tmp_path):
    with pytest.raises(RuntimeFailure, match="invalid embed name"):
        await files.put(str(tmp_path / "x"), ["../escape"], tmp_path)
    (tmp_path / "file").write_text("not a directory")
    with pytest.raises(RuntimeFailure, match="put in container c1 failed"):
        await files.put(str(tmp_path / "file"), ["data"], tmp_path / "file")


async def test_archive_is_streamed_off_the_event_loop(files, tmp_path):
    """Finding 13: the host builds the archive in a worker thread while the loop runs."""
    source = tmp_path / "big"
    source.mkdir()
    for i in range(64):
        (source / f"f{i}.bin").write_bytes(os.urandom(256 * 1024))
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.001)

    task = asyncio.create_task(ticker())
    await files.put(str(tmp_path / "workspace" / "embedded"), ["big"], source)
    task.cancel()
    assert ticks > 3
    assert len(list((tmp_path / "workspace/embedded/big").iterdir())) == 64


IMAGE = "localhost/agent-dashboard-test:l2-cli"


def podman_cli(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Blocking podman call for the opt-in container test (setup and checks only)."""
    return subprocess.run(argv, **kwargs)


DEV_UID = 1000  # dev in the image


@pytest.mark.skipif(
    os.environ.get("AGENT_DASHBOARD_PODMAN_TEST") != "1" or not shutil.which("podman"),
    reason="AGENT_DASHBOARD_PODMAN_TEST=1 runs this against a throwaway container",
)
async def test_script_in_a_real_container(tmp_path):
    workspace = tmp_path / "workspace"
    config = tmp_path / "config"
    workspace.mkdir()
    config.mkdir()
    (workspace / ".git" / "info").mkdir(parents=True)
    name = f"agentdash-test-{uuid.uuid4().hex[:8]}"
    podman_cli(
        [
            "podman", "run", "-d", "--rm", "--network", "none", "--name", name,
            "--userns", f"keep-id:uid={DEV_UID},gid={DEV_UID}", "--user", "dev",
            "-v", f"{workspace}:/workspace:z", "-v", f"{config}:/home/dev/.terok:z",
            "--entrypoint", "sleep", IMAGE, "300",
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    try:
        files = ContainerFiles(TerokCli(Path("python")).exec, name)
        # The agent plants links to a container file it cannot otherwise change on the host.
        podman_cli(
            ["podman", "exec", name, "ln", "-s", "/home/dev/.bashrc",
             "/home/dev/.terok/instructions.md"],
            check=True,
        )  # fmt: skip
        podman_cli(["podman", "exec", name, "ln", "-s", "/etc", "/workspace/embedded"], check=True)
        bashrc = podman_cli(
            ["podman", "exec", name, "cat", "/home/dev/.bashrc"], capture_output=True, check=True
        ).stdout
        await files.write("/home/dev/.terok/instructions.md", b"managed\n")
        assert (config / "instructions.md").read_bytes() == b"managed\n"
        assert not (config / "instructions.md").is_symlink()
        after = podman_cli(
            ["podman", "exec", name, "cat", "/home/dev/.bashrc"], capture_output=True, check=True
        ).stdout
        assert after == bashrc
        source = tmp_path / "stage" / "data"
        (source / "sub").mkdir(parents=True)
        (source / "sub" / "a.txt").write_text("a")
        # /workspace/embedded -> /etc: unpacking as dev into /etc fails inside the container.
        with pytest.raises(RuntimeFailure):
            await files.put("/workspace/embedded", ["data"], source)
        podman_cli(["podman", "exec", name, "rm", "/workspace/embedded"], check=True)
        target = await files.put("/workspace/embedded", ["data"], source)
        assert target == "/workspace/embedded/data"
        assert (workspace / "embedded" / "data" / "sub" / "a.txt").read_text() == "a"
        assert await files.exclude("/workspace", "/embedded/") is True
        assert "/embedded/" in (workspace / ".git/info/exclude").read_text()
        await files.remove("/workspace/embedded/data")
        assert not (workspace / "embedded" / "data").exists()
    finally:
        podman_cli(["podman", "rm", "-f", "-t", "0", name], capture_output=True)
