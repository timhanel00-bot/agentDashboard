"""Files on messages end to end with the real ``anet`` on the fake runtime (PLAN.md 11.9), and
the host's pickup against hostile mailboxes."""

import json
import os
import stat

import pytest
from tests.agentside.test_anet import Host

from agent_dashboard.graph.core import apply_channel_options
from agent_dashboard.messaging.attachments import OutboxFiles
from agent_dashboard.messaging.mailbox import Mailbox
from agent_dashboard.messaging.models import Refused


@pytest.fixture
async def host(services):
    h = Host(services)
    await h.setup()
    return h


def workspace(host, agent):
    return host.fake.workspace_dir(host.s.graph.get_agent(agent.id))


def set_options(host, **options):
    host.s.graph.mutate(lambda s: apply_channel_options(s, s.channels[host.channel.id], options))
    host.router.refresh_states()  # the dashboard's poller does this every second


async def test_send_files_and_read_where_they_are(host):
    ws = workspace(host, host.a)
    (ws / "report.txt").write_text("all green")
    (ws / "sub").mkdir()
    (ws / "sub" / "data.bin").write_bytes(b"\x00\x01" * 1000)
    code, out, err = await host.anet(
        host.a,
        "send",
        "bob",
        "results",
        "--file",
        str(ws / "report.txt"),
        "--file",
        "sub/data.bin",
        cwd=ws,
    )
    assert code == 0, err
    assert "with 2 files" in out
    message = host.router.messages()[-1]
    assert [a.name for a in message.attachments] == ["report.txt", "data.bin"]
    assert message.attachments[1].size == 2000
    # The staged copy left the sender's outbox.
    assert not any((host.box(host.a) / "outbox" / "files").iterdir())
    code, out, _ = await host.anet(host.b, "read")
    assert code == 0 and "report.txt (9 bytes):" in out and "copy what you need" in out
    path = next(line.split(": ", 1)[1] for line in out.splitlines() if "report.txt (" in line)
    with open(path) as handle:  # noqa: ASYNC230 - a test reading a small file
        assert handle.read() == "all green"
    files_dir = os.path.dirname(os.path.dirname(path))
    assert stat.S_IMODE(os.stat(files_dir).st_mode) == 0o711  # others cannot list it
    assert f"/agents/{host.b.id}/files/{message.id}-" in path
    # The inbox file says the same for the agent's own tools.
    inbox = [json.loads(p.read_text()) for p in (host.box(host.b) / "inbox").glob("*.json")]
    assert inbox[-1]["files"][0]["path"] == path


async def test_hostile_attachments_from_anet(host):
    ws = workspace(host, host.a)
    secret = host.box(host.a).parent / "secret.txt"
    secret.write_text("host secret")
    (ws / "link.txt").symlink_to(secret)
    code, _, err = await host.anet(host.a, "send", "bob", "x", "--file", str(ws / "link.txt"))
    assert code == 1 and "symlink" in err, err
    code, _, err = await host.anet(host.a, "send", "bob", "x", "--file", str(secret))
    assert code == 1 and "outside your workspace" in err, err
    set_options(host, max_file_mb=1)
    (ws / "big.bin").write_bytes(b"x" * 1_500_000)
    code, _, err = await host.anet(host.a, "send", "bob", "x", "--file", str(ws / "big.bin"))
    assert code == 1 and "larger than this channel allows (1 MB" in err, err
    set_options(host, files=False)
    (ws / "ok.txt").write_text("fine")
    code, _, err = await host.anet(host.a, "send", "bob", "x", "--file", str(ws / "ok.txt"))
    assert code == 1 and "does not allow files" in err, err
    assert host.router.messages() == []
    # Every refused send cleaned up its staged copy.
    assert not any((host.box(host.a) / "outbox" / "files").iterdir())


async def test_one_way_and_paused_from_anet(host):
    set_options(host, direction="one_way")  # alice -> bob
    code, out, err = await host.anet(host.b, "peers")
    assert code == 0 and "one-way" in out
    line = next(line for line in out.splitlines() if line.strip().startswith("alice"))
    assert " - " in line and "receive" in line and "no files" in line, line
    code, _, err = await host.anet(host.b, "send", "alice", "back")
    assert code == 1 and "one-way" in err and "anet send user" in err, err
    set_options(host, paused=True)
    code, _, err = await host.anet(host.a, "send", "bob", "hi")
    assert code == 1 and "paused by the user" in err, err


async def test_options_in_any_position(host):
    first = host.router.send(host.b.id, "alice", "question")
    for argv in (
        ["send", "--reply-to", first.id, "bob", "answer one"],
        ["send", "bob", "answer", "two", "--reply-to", first.id],
        ["send", "bob", "--reply-to", first.id, "answer three"],
    ):
        code, _, err = await host.anet(host.a, *argv)
        assert code == 0, (argv, err)
        last = host.router.messages()[-1]
        assert last.reply_to == first.id and last.body.startswith("answer"), argv


# ---------------------------------------------------------------------- host side, no anet


def stage(host, agent, entry_id, files):
    folder = host.box(agent) / "outbox" / "files" / entry_id
    folder.mkdir(parents=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return folder


def outbox_files(host, agent, entry_id, names):
    return OutboxFiles(box=Mailbox(host.box(agent)), entry_id=entry_id, names=names)


async def test_host_never_follows_a_staged_symlink(host):
    secret = host.box(host.a).parent / "secret.txt"
    secret.write_text("host secret")
    folder = stage(host, host.a, "e1", {})
    (folder / "s.txt").symlink_to(secret)
    with pytest.raises(Refused, match="symlink"):
        host.router.send(host.a.id, "bob", "x", files=outbox_files(host, host.a, "e1", ["s.txt"]))
    # A symlinked attachment folder is refused too.
    target = host.box(host.a).parent / "elsewhere"
    target.mkdir()
    (target / "s.txt").write_text("outside")
    (host.box(host.a) / "outbox" / "files" / "e2").symlink_to(target)
    with pytest.raises(Refused, match="symlink"):
        host.router.send(host.a.id, "bob", "x", files=outbox_files(host, host.a, "e2", ["s.txt"]))
    assert secret.read_text() == "host secret" and (target / "s.txt").exists()
    for bad in (["../secret.txt"], [".hidden"], ["a/b"], ["x", "x"]):
        stage(host, host.a, "e3", {"x": b"1"})
        with pytest.raises(Refused):
            host.router.send(host.a.id, "bob", "x", files=outbox_files(host, host.a, "e3", bad))
    fifo = stage(host, host.a, "e4", {}) / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(Refused, match="not a regular file"):
        host.router.send(host.a.id, "bob", "x", files=outbox_files(host, host.a, "e4", ["pipe"]))
    assert host.router.messages() == []


async def test_file_grown_after_the_size_check_is_caught(host, monkeypatch):
    set_options(host, max_file_mb=1)
    stage(host, host.a, "e5", {"grow.bin": b"x" * 1_200_000})
    import agent_dashboard.messaging.mailbox as mailbox

    real_fstat = os.fstat

    def lying_fstat(fd):
        # The file looked small when checked and was swapped for a bigger one afterwards.
        info = real_fstat(fd)
        return os.stat_result((info.st_mode, *info[1:6], 10, *info[7:]))

    monkeypatch.setattr(mailbox.os, "fstat", lying_fstat)
    with pytest.raises(Refused, match="larger than this channel allows"):
        host.router.send(
            host.a.id, "bob", "x", files=outbox_files(host, host.a, "e5", ["grow.bin"])
        )
    monkeypatch.undo()
    attachments = host.router.attachments
    assert not any((attachments.root / ".incoming").iterdir())


async def test_cleanup_and_total_cap(host):
    attachments = host.router.attachments
    attachments.total_cap = 2500
    sent = []
    for n in range(3):
        stage(host, host.a, f"c{n}", {f"f{n}.txt": b"y" * 1000})
        sent.append(
            host.router.send(
                host.a.id, "bob", f"m{n}", files=outbox_files(host, host.a, f"c{n}", [f"f{n}.txt"])
            )
        )
    # The third message pushed the first one's files out: names kept, marked expired.
    first = host.router.get(sent[0].id)
    assert first.attachments[0].expired and not host.router.get(sent[2].id).attachments[0].expired
    assert attachments.host_file(first, 0) is None
    assert attachments.used() == 2000
    stage(host, host.a, "c9", {"huge.txt": b"z" * 3000})
    with pytest.raises(Refused, match="larger than"):
        host.router.send(
            host.a.id, "bob", "m", files=outbox_files(host, host.a, "c9", ["huge.txt"])
        )
    # Deleting the recipient removes its links; deleting messages removes the host copies.
    bob = host.s.graph.get_agent(host.b.id)
    files_dir = host.fake.shared_for(bob).agents / bob.id / "files"
    assert any(files_dir.iterdir())
    await host.s.sessions.dispose_agent(bob.id)
    host.s.graph.mutate(lambda s: s.remove_node(bob.id))
    assert not files_dir.exists()
    host.s.store.execute("DELETE FROM messages WHERE id=?", [sent[2].id])
    attachments.sweep()
    assert not (attachments.root / sent[2].id).exists()
    assert (attachments.root / sent[1].id).exists()
