"""Fakes for the terok runtime: an in-memory terok behind the ``TerokCli`` seam, and a scripted
ACP agent process instead of ``podman exec ... terok-claude-acp``."""

from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import pytest

from agent_dashboard import safefs
from agent_dashboard.config import load_config
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.terok import ownfiles
from agent_dashboard.runtime.terok.cli import TerokError
from agent_dashboard.runtime.terok.runtime import TerokRuntime

FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")


class FakeTerok:
    """Stands in for ``TerokCli``: same ``call`` and ``acp_argv`` surface, no subprocess."""

    podman = "podman"

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[tuple[str, ...]] = []
        self.acp_calls: list[tuple[str, str, dict[str, str]]] = []
        self.agent_flags: list[str] = []
        # (container, operation, args, user) of every exec into a container
        self.execs: list[tuple[str, str, tuple[str, ...], str]] = []
        # member lists of the archives streamed into containers
        self.archives: list[list[tarfile.TarInfo]] = []
        self.fail: dict[str, str] = {}
        # What ``podman diff`` prints for every container, and where ``podman cp`` copies from.
        self.diff = ""
        self.container_root = root / "container"
        # terok's own services that did not come up for a container.
        self.supervision: dict[str, Any] = {"missing": [], "why": "", "log": ""}
        self.projects: dict[str, dict[str, Any]] = {}
        self.tasks: dict[tuple[str, str], dict[str, Any]] = {}
        for name in ("agent-dashboard-test", "new"):
            self.projects[name] = {
                "name": name,
                "root": str(root / "config" / name),
                "tasks_root": str(root / "tasks" / name),
                "upstream": "file:///x.git",
                "security_class": "gatekeeping",
                "podman_args": [],
                "shared_dir": None,
            }
        self._n = 0
        # Images present (project names); provisioning reuses one when it exists.
        self.images: set[str] = {"agent-dashboard-test"}
        self.builds: list[str] = []

    async def call(self, command: str, *args: str, progress=None) -> Any:
        self.calls.append((command, *args))
        if command in self.fail:
            raise TerokError(self.fail[command])
        if progress:
            progress(f"fake terok: {command}")
        if command == "projects":
            return {"projects": list(self.projects.values())}
        if command == "project":
            if args[0] not in self.projects:
                raise TerokError(f"Project {args[0]} not found")
            return self.projects[args[0]]
        if command == "provision":
            import json

            name, shared, upstream, sources = args[0], args[1], args[2], json.loads(args[3])
            assert name.startswith("agentdash-")
            Path(upstream).mkdir(parents=True, exist_ok=True)
            self.projects.setdefault(
                name,
                {
                    "name": name,
                    "root": str(self.root / "config" / name),
                    "tasks_root": str(self.root / "tasks" / name),
                    "upstream": f"file://{upstream}",
                    "security_class": "gatekeeping",
                    "podman_args": ["--volume", f"{shared}:/agentdash:ro,z"],
                    "shared_dir": None,
                },
            )
            image = "present" if name in self.images else "missing"
            source = next((s for s in sources if s in self.images), None)
            if image == "missing" and source:
                self.images.add(name)
                image = f"tagged from {source}"
            return {**self.projects[name], "image": image}
        if command == "supervision":
            return self.supervision
        if command == "build-image":
            self.builds.append(args[0])
            self.images.add(args[0])
            return {"image": "built"}
        if command == "deprovision":
            name = args[0]
            assert name.startswith("agentdash-")
            self.projects.pop(name, None)
            self.images.discard(name)
            for key in [k for k in self.tasks if k[0] == name]:
                del self.tasks[key]
            return {"deleted": [name], "skipped": []}
        if command == "set-shield-allow":
            import json

            self.projects[args[0]]["shield_allow"] = json.loads(args[1])
            return self.projects[args[0]]
        if command == "set-podman-args":
            import json

            self.projects[args[0]]["podman_args"] = json.loads(args[1])
            return self.projects[args[0]]
        project, task_id = args[0], args[1] if len(args) > 1 else ""
        if command == "new":
            self._n += 1
            task_id = f"t{self._n:04d}"
            task_dir = Path(self.projects[project]["tasks_root"]) / task_id
            (task_dir / "workspace-dangerous").mkdir(parents=True)
            self.tasks[(project, task_id)] = {"status": "created", "name": args[1], "dir": task_dir}
            return {"task_id": task_id}
        task = self.tasks.get((project, task_id))
        if command == "status":
            if task is None:
                return {"exists": False, "detail": f"Unknown task {task_id}"}
            return {
                "exists": True,
                "status": task["status"],
                "container_state": {"created": None, "stopped": "exited"}.get(
                    task["status"], "running"
                ),
                "work_status": task.get("work_status"),
                "work_message": None,
                "container": f"{project}-cli-{task_id}",
            }
        if task is None:
            raise TerokError(f"Unknown task {task_id}")
        if command in ("start", "restart", "recreate"):
            task["status"] = "running"
            task["unrestricted"] = args[2] if len(args) > 2 else None
            config = task["dir"] / "agent-config"
            config.mkdir(exist_ok=True)
            # terok rewrites instructions.md when it prepares a task
            (config / "instructions.md").write_text("terok default instructions\n")
            workspace = task["dir"] / "workspace-dangerous"
            (workspace / ".git" / "info").mkdir(parents=True, exist_ok=True)
            return {"container": f"{project}-cli-{task_id}", "status": "running"}
        if command == "stop":
            task["status"] = "stopped"
            return {"status": "stopped"}
        if command == "delete":
            del self.tasks[(project, task_id)]
            return {"deleted": task_id}
        raise TerokError(f"unknown command {command}")

    def mount_shared(self, project: str, shared: Path) -> None:
        """The project already has the shared folder mount (setup done)."""
        self.projects[project]["podman_args"] = ["--volume", f"{shared}:/agentdash:ro,z"]

    # ------------------------------------------------------------------ podman exec

    def _task_dir(self, container: str) -> Path:
        for (project, task_id), task in self.tasks.items():
            if container == f"{project}-cli-{task_id}":
                if task["status"] != "running":
                    raise AssertionError(f"exec into {container}, which is not running")
                return task["dir"]
        raise AssertionError(f"exec into unknown container {container}")

    @staticmethod
    def _host(task_dir: Path, path: str) -> tuple[Path, list[str]]:
        """Container path -> (trusted host dir, components below it). Like the container,
        a symlink the agent planted is never followed out of its directory (safefs)."""
        for prefix, sub in (
            ("/workspace", "workspace-dangerous"),
            ("/home/dev/.terok", "agent-config"),
        ):
            if path == prefix or path.startswith(prefix + "/"):
                rest = [p for p in path[len(prefix) :].split("/") if p]
                return task_dir / sub, rest
        raise AssertionError(f"fake container has no {path}")

    async def exec(self, container, argv, *, user, feed=None, timeout=120):
        try:
            return await self._exec(container, argv, user=user, feed=feed)
        except (OSError, tarfile.TarError) as exc:
            return 1, b"", str(exc).encode()

    async def _exec(self, container, argv, *, user, feed=None):
        """Emulates ``container.SCRIPT`` (the real script is tested against podman in
        test_podman.py)."""
        assert argv[:2] == ["sh", "-c"] and argv[3] == "agentdash", argv
        op, args = argv[4], argv[5:]
        self.execs.append((container, op, tuple(args), user))
        task_dir = self._task_dir(container)
        stdin = io.BytesIO()
        if feed is not None:
            feed(stdin)
        stdin.seek(0)
        if op == "read":
            trusted, parts = self._host(task_dir, args[0])
            try:
                data = safefs.read_file(trusted, parts, 1 << 30)
            except safefs.UnsafePath:
                data = b""
            return 0, (data or b"")[: int(args[1]) + 1], b""
        if op == "write":
            trusted, parts = self._host(task_dir, args[0])
            safefs.write_file(trusted, parts, stdin.read())
            return 0, b"", b""
        if op == "exclude":
            trusted, parts = self._host(task_dir, args[0])
            try:
                with safefs.dir_fd(trusted, [*parts, ".git"]):
                    pass
            except (FileNotFoundError, safefs.UnsafePath):
                return 0, b"none\n", b""
            old = safefs.read_file(trusted, [*parts, ".git", "info", "exclude"], 1 << 20) or b""
            if args[1].encode() not in old.splitlines():
                new = old + (b"" if not old or old.endswith(b"\n") else b"\n") + args[1].encode()
                safefs.write_file(trusted, [*parts, ".git", "info", "exclude"], new + b"\n")
            return 0, b"excluded\n", b""
        if op == "link-skills":
            trusted, parts = self._host(task_dir, args[0])
            try:
                with safefs.dir_fd(trusted, [*parts, ".git"]):
                    pass
            except (FileNotFoundError, safefs.UnsafePath):
                return 0, b"none\n", b""
            with safefs.dir_fd(trusted, [*parts, ".agents"], create=True) as fd:
                if safefs.exists_at(fd, "skills"):
                    return 0, b"exists\n", b""
                os.symlink(args[1], "skills", dir_fd=fd)
            return 0, b"linked\n", b""
        if op == "put":
            trusted, parts = self._host(task_dir, args[0])
            with tarfile.open(fileobj=stdin, mode="r|") as tar:
                members = []
                with tempfile.TemporaryDirectory() as tmp:
                    for member in tar:
                        members.append(member)
                        tar.extract(member, tmp, filter="data")
                    self.archives.append(members)
                    with safefs.dir_fd(trusted, parts, create=True) as fd:
                        for name in args[1:]:
                            if not safefs.exists_at(fd, name):
                                safefs.copy_tree_into(Path(tmp) / "payload", fd, name)
                                return 0, f"{args[0]}/{name}\n".encode(), b""
            return 3, b"", b"no free name"
        if op == "remove":
            trusted, parts = self._host(task_dir, args[0])
            safefs.remove(trusted, parts)
            return 0, b"", b""
        return 2, b"", f"unknown operation {op}".encode()

    def acp_argv(self, container: str, wrapper: str, env: dict[str, str]) -> list[str]:
        self.acp_calls.append((container, wrapper, env))
        store = self.root / "acp-sessions"
        return [sys.executable, str(FAKE_AGENT), str(store), *self.agent_flags]


@pytest.fixture
def fake_terok(tmp_path, monkeypatch) -> FakeTerok:
    fake = FakeTerok(tmp_path / "terok")

    async def podman(*args: str) -> tuple[int, str, str]:
        if args[0] == "diff":
            return 0, fake.diff, ""
        if args[0] == "inspect":
            return 0, "/workspace\n/opt/agentdash-compute\n", ""
        assert args[0] == "cp"
        source = fake.container_root / args[1].partition(":")[2].lstrip("/")
        if not source.exists():
            return 125, "", "no such file"
        shutil.copytree(source, args[2])
        return 0, "", ""

    monkeypatch.setattr(ownfiles, "podman", podman)
    return fake


@pytest.fixture
def runtime(fake_terok, dashboard_home) -> TerokRuntime:
    progress: list[tuple[str, str]] = []
    config = load_config()
    fake_terok.mount_shared("agent-dashboard-test", config.shared_dir)
    rt = TerokRuntime(
        config,
        fake_terok,  # type: ignore[arg-type]
        on_progress=lambda agent, line: progress.append((agent, line)),
    )
    rt.progress_log = progress  # type: ignore[attr-defined]
    return rt


def _make_agent(**fields: Any) -> AgentNode:
    fields.setdefault("id", "a1b2c3")
    fields.setdefault("name", "Worker One")
    fields.setdefault("runtime", "terok")
    fields.setdefault("runtime_options", {"project": "agent-dashboard-test"})
    return AgentNode(**fields)


@pytest.fixture
def make_agent():
    return _make_agent
