"""Updates of the agent programs (``programs.py``): lookup, the question, installing, sessions."""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import sys
import tarfile
from pathlib import Path

import httpx
import pytest

from agent_dashboard.runtime import RuntimeFailure
from agent_dashboard.runtime.terok import feature, ownfiles, programs
from agent_dashboard.runtime.terok.programs import (
    NPM,
    REGISTRY,
    Archive,
    ProgramService,
    Recipe,
    load_recipes,
    read_release,
)
from agent_dashboard.testing import add_agent, wait_until

from .test_vault import install

URL = "/api/runtimes/terok/programs"
MACHINE = {"arm64": "aarch64", "amd64": "x86_64"}.get(platform.machine(), platform.machine())


def archive(path: Path) -> bytes:
    """A release archive with the command ``opencode``."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        info = tarfile.TarInfo("opencode")
        info.size = 4
        tar.addfile(info, io.BytesIO(b"open"))
    path.write_bytes(data.getvalue())
    return data.getvalue()


class Net:
    """The registry and npm, and podman runs that only write what npm would."""

    def __init__(self) -> None:
        self.cli = {"@anthropic-ai/claude-code": "2.1.0", "@openai/codex": "0.180.0"}
        self.adapters = {
            "claude-acp": "@agentclientprotocol/claude-agent-acp@0.120.0",
            "codex-acp": "@agentclientprotocol/codex-acp@2.18.0",
        }
        self.sha = "0" * 64
        self.broken = False

    async def fetch(self, url: str):
        if url == REGISTRY:
            npx = [
                {"id": i, "version": p.rpartition("@")[2], "distribution": {"npx": {"package": p}}}
                for i, p in self.adapters.items()
            ]
            build = {"archive": "https://x/o.tar.gz", "cmd": "./opencode", "args": ["acp"]}
            binary = {f"linux-{MACHINE}": {**build, "sha256": self.sha}}
            opencode = {"id": "opencode", "version": "2.6.7", "distribution": {"binary": binary}}
            return {"agents": [*npx, opencode]}
        name = url.removeprefix(f"{NPM}/").removesuffix("/latest")
        if name not in self.cli:
            raise httpx.ConnectError("offline")
        return {"version": self.cli[name]}

    async def npm(self, image, folder, packages):
        for spec in packages:
            name, _, version = spec.rpartition("@")
            package = folder / "node_modules" / name
            package.mkdir(parents=True)
            command = {"claude-code": "claude"}.get(Path(name).name, Path(name).name)
            (package / "run.js").write_text(version)
            (package / "package.json").write_text(json.dumps({"bin": {command: "run.js"}}))

    async def trial(self, image, folder, argv, env):
        if self.broken:
            raise RuntimeFailure("boom")


@pytest.fixture
def net(monkeypatch) -> Net:
    net = Net()
    monkeypatch.setattr(ProgramService, "fetch", lambda self, url: net.fetch(url))
    monkeypatch.setattr(ProgramService, "npm", lambda self, *a: net.npm(*a))
    monkeypatch.setattr(ProgramService, "trial", lambda self, *a: net.trial(*a))
    return net


@pytest.fixture
def terok(app, fake_terok, net, monkeypatch):
    runtime = install(app, fake_terok, adopt=None)
    runtime.programs_of = app.state.services.get("terok_programs").for_session

    async def any_image() -> str:
        return "localhost/agentdash-x:l2-cli"

    monkeypatch.setattr(runtime, "any_image", any_image)
    return runtime


def shown(client) -> dict[str, dict]:
    return {p["provider"]: p for p in client.get(URL).json()}


def questions(client) -> list[str]:
    return [i["summary"] for i in client.get("/api/attention").json() if i["kind"] == "update"]


def update(client, provider: str) -> dict:
    assert client.post(f"{URL}/{provider}/update").status_code == 200
    wait_until(lambda: shown(client)[provider]["state"] != "running")
    return shown(client)[provider]


def test_a_new_release_is_asked_about_until_updated_or_discarded(app, client, terok, net):
    services = app.state.services
    add_agent(services, "worker", runtime="terok")  # Claude Code
    add_agent(services, "local", runtime="fake", agent_cli="codex")
    assert client.post(f"{URL}/check").status_code == 200
    (question,) = questions(client)  # not about programs no terok agent uses
    assert question.startswith("Claude Code 2.1.0 is available.")
    state = shown(client)["claude"]
    assert state["newer"] and state["current"] is None and state["attention"]
    client.post(f"{URL}/check")
    assert len(questions(client)) == 1

    assert not client.post(f"{URL}/claude/discard").json()[0]["attention"]
    client.post(f"{URL}/check")
    assert questions(client) == [] and shown(client)["claude"]["discarded"]

    net.cli["@anthropic-ai/claude-code"] = "2.2.0"
    client.post(f"{URL}/check")
    assert questions(client)[0].startswith("Claude Code 2.2.0")
    done = update(client, "claude")
    assert (done["current"], done["newer"], done["state"]) == ("2.2.0", False, "idle")
    assert questions(client) == []

    # The adapter alone is news too, and the release before stays to go back to.
    net.adapters["claude-acp"] = "@agentclientprotocol/claude-agent-acp@0.121.0"
    client.post(f"{URL}/check")
    assert questions(client)[0].startswith("A new adapter for Claude Code 2.2.0")
    net.cli["@anthropic-ai/claude-code"] = "2.3.0"
    client.post(f"{URL}/check")
    assert len(questions(client)) == 1
    assert update(client, "claude")["previous"] == "2.2.0"
    back = client.post(f"{URL}/claude/previous").json()[0]
    assert (back["current"], back["previous"]) == ("2.2.0", "2.3.0")
    assert questions(client) == []  # it was just turned down
    assert client.post(f"{URL}/nope/update").status_code == 409


async def test_lookup_runs_once_at_startup(app, terok, net):
    import asyncio

    services = app.state.services
    await asyncio.wait_for(feature.look_for_programs(services), timeout=1)
    assert "codex" in services.get("terok_programs").latest


def test_update_attention_follows_provider_changes_between_checks(app, client, terok, net):
    services = app.state.services
    worker = add_agent(services, "worker", runtime="terok")
    assert client.post(f"{URL}/check").status_code == 200
    assert shown(client)["claude"]["attention"]
    assert not shown(client)["codex"]["attention"]

    services.graph.update_agent(worker.id, agent_cli="codex")
    (question,) = questions(client)
    assert question.startswith("Codex 0.180.0 is available.")
    item = shown(client)["codex"]["attention"]
    assert item and not shown(client)["claude"]["attention"]

    other = add_agent(services, "other", runtime="terok", agent_cli="codex")
    services.graph.update_agent(worker.id, agent_cli="claude")
    assert shown(client)["codex"]["attention"] == item
    assert len(questions(client)) == 2
    assert client.post(f"{URL}/codex/discard").status_code == 200
    services.graph.update_agent(other.id, agent_cli="claude")
    services.graph.update_agent(other.id, agent_cli="codex")
    assert not shown(client)["codex"]["attention"]


def test_what_does_not_start_is_not_used(app, client, terok, net):
    add_agent(app.state.services, "worker", runtime="terok")
    client.post(f"{URL}/check")
    net.broken = True
    failed = update(client, "claude")
    assert (
        failed["state"] == "failed"
        and "does not work, so agents keep what they have: boom" in failed["detail"]
    )
    assert failed["current"] is None and len(questions(client)) == 1
    root = app.state.services.get("terok_programs").root
    assert not list((root / "claude").iterdir())
    net.broken = False
    assert update(client, "claude")["current"] == "2.1.0"


async def test_sessions_run_the_updated_programs(app, client, terok, net, fake_terok, monkeypatch):
    services = app.state.services
    agent = add_agent(services, "worker", runtime="terok", agent_cli="claude")

    async def podman(*args):
        return 0, "/agentdash\n/workspace\n" if args[0] == "inspect" else "", ""

    monkeypatch.setattr(ownfiles, "podman", podman)
    start = lambda: client.post(f"/api/agents/{agent.id}/start")  # noqa: E731
    assert start().status_code == 200
    assert "AGENT_DASHBOARD_PROGRAMS" not in fake_terok.acp_calls[-1][2]
    client.post(f"{URL}/check")
    update(client, "claude")
    assert client.post(f"/api/agents/{agent.id}/stop").status_code == 200
    assert start().status_code == 200
    env = fake_terok.acp_calls[-1][2]
    folder = "/agentdash/programs/claude/2.1.0_0.120.0/bin"
    assert env["AGENT_DASHBOARD_PROGRAMS"] == folder
    assert env["CLAUDE_CODE_EXECUTABLE"] == f"{folder}/claude"
    seen = terok.shared_for(agent).root / folder.removeprefix("/agentdash/")
    assert (seen / "claude").read_text() == "2.1.0"
    own = services.get("terok_programs").root / "claude/2.1.0_0.120.0"
    file = "node_modules/@anthropic-ai/claude-code/run.js"
    assert os.path.samefile(own / file, seen.parent / file)

    # A restarted dashboard keeps what is used and removes the rest.
    old = own.with_name("1.0.0")
    old.mkdir()
    again = ProgramService(services)
    assert again.status()[0].current == "2.1.0" and own.is_dir() and not old.exists()
    # Providers that OpenCode or Claude Code runs get their program.
    root = Path(services.config.state_dir)
    assert (await again.for_session("claude-api", root / "s", "/x"))[0].startswith("/x/programs/")
    assert await again.for_session("blablador", root / "s", "/x") == ("", {})


def test_a_container_without_the_shared_folder_uses_its_own(app, client, terok, net, fake_terok):
    agent = add_agent(app.state.services, "worker", runtime="terok")
    client.post(f"{URL}/check")
    update(client, "claude")
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    assert "AGENT_DASHBOARD_PROGRAMS" not in fake_terok.acp_calls[-1][2]


async def test_an_archive_must_be_the_one_the_registry_describes(tmp_path, monkeypatch):
    data = archive(tmp_path / "o.tar.gz")
    real = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=data))
    monkeypatch.setattr(programs.httpx, "AsyncClient", lambda **k: real(transport=transport, **k))
    download = ProgramService._download
    good = Archive(
        url="https://x/o.tar.gz", sha256=hashlib.sha256(data).hexdigest(), cmd="./opencode"
    )
    target = tmp_path / "new"
    target.mkdir()
    with pytest.raises(RuntimeFailure, match="not the file"):
        await download(None, good.model_copy(update={"sha256": "0" * 64}), target)
    assert not list(target.iterdir())
    await download(None, good, target)
    release = programs.Release(id="1", version="1", archive=good, args=["acp"])
    recipe = Recipe(name="OpenCode", registry="opencode", commands={"extra": "#!/bin/sh\n"})
    assert programs.link_commands(target, recipe, release) == "opencode"
    assert (target / "bin/opencode").read_bytes() == b"open"
    assert os.access(target / "bin/opencode", os.X_OK) and os.access(target / "bin/extra", os.X_OK)


@pytest.mark.parametrize(
    "package", ["../evil@1.0.0", "x@1.0.0/../..", "--global@1.0.0", "x@1.0.0 y", "file:/x@1"]
)
def test_an_odd_package_is_refused(package):
    entry = {"id": "a", "version": "1.0.0", "distribution": {"npx": {"package": package}}}
    with pytest.raises(RuntimeFailure):
        read_release(Recipe(name="A", registry="a"), {"agents": [entry]}, None)


ADAPTER = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    print("a log line", flush=True)
    if m["method"] == "initialize":
        a = {"result": {"protocolVersion": 1}}
    elif sys.argv[1] == "silent":
        continue
    else:
        a = json.loads(sys.argv[1])
    print(json.dumps({"id": m["id"], **a}), flush=True)
"""


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ('{"result": {"sessionId": "s"}}', None),
        ('{"error": {"code": -32000, "message": "Authentication required"}}', None),
        ('{"error": {"code": -32603, "message": "Internal error"}}', "Internal error"),
        ("silent", "no answer to a new conversation"),
    ],
)
async def test_a_release_has_to_start_a_conversation(answer, problem):
    """One that greets and then stays silent would block every agent."""
    talk = programs.converse([sys.executable, "-c", ADAPTER, answer], 2)
    if problem is None:
        await talk
    else:
        with pytest.raises(RuntimeFailure, match=problem):
            await talk


def test_the_users_own_list_adds_programs(tmp_path):
    file = tmp_path / "programs.yml"
    file.write_text("gemini: {name: Gemini, registry: gemini}\n")
    assert {"claude", "codex", "opencode", "gemini"} == set(load_recipes(file))
    file.write_text("gemini: [")
    assert "claude" in load_recipes(file)
