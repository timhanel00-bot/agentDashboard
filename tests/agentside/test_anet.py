"""``anet`` end to end: the real CLI in a subprocess against the router and a fake agent.

``ANET_TEST_PYTHON`` runs the CLI with another interpreter, given as a command prefix in which
``{box}`` stands for the mailbox directory, for example the Python of a terok image:

    ANET_TEST_PYTHON='podman run --rm -i --network none --user root -v {box}:{box}
    localhost/agent-dashboard-test:l2-cli python3' pytest tests/agentside
"""

import ast
import asyncio
import json
import os
import shlex
import sys

import pytest

from agent_dashboard.domain.graph import NodeEndpoint
from agent_dashboard.shared.feature import ANET_SOURCE
from agent_dashboard.testing import add_agent as _add_agent
from agent_dashboard.testing import await_until, shared_root


def add_agent(services, name="agent", parent=None, **fields):
    """Messages reach running agents only: these agents count as running."""
    fields.setdefault("state", "idle")
    return _add_agent(services, name, parent, **fields)


def test_anet_is_python38_stdlib_only():
    source = ANET_SOURCE.read_text()
    tree = ast.parse(source, feature_version=(3, 8))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}


class Host:
    def __init__(self, services):
        self.s = services
        self.router = services.get("messaging")
        self.fake = services.runtimes.get("fake")

    async def setup(self):
        self.a = add_agent(self.s, "alice", options={"coordinator": True})
        self.b = add_agent(self.s, "bob")
        self.c = add_agent(self.s, "carol")
        edge = self.s.graph.mutate(
            lambda st: st.add_edge(None, NodeEndpoint(node=self.a.id), NodeEndpoint(node=self.b.id))
        )
        self.channel = self.s.graph.load().channels[edge.channel]
        for agent in (self.a, self.b, self.c):
            await self.s.sessions.start_agent(agent.id)

    def box(self, agent):
        return self.fake.mailbox_dir(self.s.graph.get_agent(agent.id))

    async def anet(self, agent, *args, env=None, pump=True, timeout=10, cwd=None):
        """Run anet as the agent would; meanwhile act as the dashboard's poller."""
        box = self.box(agent)
        env = {"AGENT_NET_DIR": str(box), **(env or {})}
        python = [sys.executable]
        prefix = os.environ.get("ANET_TEST_PYTHON")
        if prefix:
            # A container: pass the variables through, keep what the container tool needs.
            words = shlex.split(prefix.replace("{box}", str(box)))
            passed = [w for key in env for w in ("-e", key)]
            python = words[:2] + passed + words[2:] if words[0] == "podman" else words
            env = {**os.environ, **env}
        proc = await asyncio.create_subprocess_exec(
            *python,
            "-I",
            str(shared_root(self.s) / "bin" / "anet"),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
        )
        task = asyncio.ensure_future(proc.communicate())
        while not task.done():
            if pump:
                for x in (self.a, self.b, self.c):
                    await self.router.process_outbox(x.id)
                await self.router.drain()
            await asyncio.sleep(0.05)
        out, err = await asyncio.wait_for(task, timeout)
        return proc.returncode, out.decode(), err.decode()


@pytest.fixture
async def host(services):
    h = Host(services)
    await h.setup()
    return h


async def test_help_is_short_and_lists_commands(host):
    code, out, _ = await host.anet(host.a, "--help", pump=False)
    assert code == 0
    for cmd in ("peers", "send", "inbox", "read", "wait", "open", "close", "status", "ctl"):
        assert cmd in out
    assert "exit codes" in out
    code, _, err = await host.anet(host.a, pump=False)
    assert code == 2


async def test_peers_send_inbox_read(host):
    code, out, _ = await host.anet(host.a, "peers")
    assert code == 0 and "alice" in out and "bob" in out and host.channel.name in out
    code, out, err = await host.anet(host.a, "send", "--all", host.channel.name, "hello", "bob")
    assert code == 0, err
    assert out.strip().startswith("sent ") and "to bob" in out
    code, out, _ = await host.anet(host.b, "inbox", "--unread")
    assert "hello bob" in out and "alice" in out and "*" in out
    msg_id = host.router.messages()[0].id
    code, out, _ = await host.anet(host.b, "read")
    assert code == 0 and "hello bob" in out and msg_id in out
    await host.router.process_outbox(host.b.id)
    assert host.router.get(msg_id).delivery[host.b.id] == "read"
    code, out, _ = await host.anet(host.b, "inbox", "--unread")
    assert "no unread messages" in out
    # Reply with --reply-to and --file from stdin-like file.
    reply_file = host.box(host.b) / "reply.txt"
    reply_file.write_text("thanks, done")
    code, out, err = await host.anet(
        host.b, "send", "alice", "--text-file", str(reply_file), "--reply-to", msg_id
    )
    assert code == 0, err
    assert host.router.messages()[-1].reply_to == msg_id


async def test_refusals_are_readable(host):
    code, _, err = await host.anet(host.b, "send", "carol", "hi")
    assert code == 1 and "no channel connects you to carol" in err and "Your channels" in err
    code, _, err = await host.anet(host.b, "open", "carol")
    assert code == 1 and "coordinators and managers" in err
    code, _, err = await host.anet(host.b, "send", "alice")
    assert code == 2 and "nothing to send" in err
    code, _, err = await host.anet(host.b, "ctl", "network.read", "[1]")
    assert code == 2 and "JSON object" in err
    code, _, err = await host.anet(host.b, "send", "alice", "x", "--timeout", "0.3", pump=False)
    assert code == 3 and "no answer" in err
    code, _, err = await host.anet(
        host.b, "peers", env={"AGENT_NET_DIR": "/nonexistent"}, pump=False
    )
    # anet lives in the shared folder, not in a mailbox: a wrong AGENT_NET_DIR is reported.
    assert code == 4 and "mailbox not found" in err


async def test_open_close_status_blocker_ctl(host):
    code, out, err = await host.anet(host.a, "open", "carol")
    assert code == 0, err
    assert "open to carol" in out
    name = out.split()[1]
    code, out, err = await host.anet(host.a, "send", "--all", name, "task for carol")
    assert code == 0 and "to carol" in out
    code, out, err = await host.anet(host.a, "close", name)
    assert code == 0 and f"closed channel {name}" in out
    code, out, _ = await host.anet(host.a, "status", "working", "on it")
    assert code == 0 and host.s.graph.get_agent(host.a.id).state == "working"
    code, out, _ = await host.anet(host.a, "blocker", "need", "credentials")
    assert code == 0 and host.s.get("attention").list()[0].summary == "need credentials"
    code, out, err = await host.anet(host.a, "ctl", "network.read", "--timeout", "3")
    if "control" not in host.s.extras:
        assert code == 1 and "unavailable" in err


async def test_wait_blocks_until_message_and_suppresses_nudge(host):
    # bob is inside a turn (sleep) and runs `anet wait`, as an agent waiting for an answer would.
    host.s.sessions.enqueue(host.b.id, "sleep 1.5", "user")
    await await_until(lambda: host.fake.sessions[host.b.id].prompts)
    waiter = asyncio.ensure_future(host.anet(host.b, "wait", "--timeout", "5"))
    await asyncio.sleep(0.5)
    assert not waiter.done()
    message = host.router.send(host.a.id, host.channel.name, "the answer is 42", to_all=True)
    code, out, _ = await asyncio.wait_for(waiter, 5)
    assert code == 0 and "the answer is 42" in out
    await await_until(lambda: host.s.sessions.is_idle(host.b.id), timeout=5)
    await asyncio.sleep(0.1)
    prompts = host.fake.sessions[host.b.id].prompts
    assert not any(p.startswith("[network]") for p in prompts), prompts
    assert host.router.get(message.id).delivery[host.b.id] == "read"
    code, out, _ = await host.anet(host.b, "wait", "--timeout", "0.3", pump=False)
    assert code == 3 and "no new message" in out


async def test_inbox_ignores_garbage_files(host):
    inbox = host.box(host.b) / "inbox"
    (inbox / "junk.json").write_text("not json")
    (inbox / "list.json").write_text(json.dumps([1, 2]))
    code, out, _ = await host.anet(host.b, "inbox", pump=False)
    assert code == 0 and "no messages" in out
