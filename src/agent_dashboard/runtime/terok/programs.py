"""Current agent programs (Claude Code, Codex, ...) without a new container image.

At dashboard startup or on request, the newest releases are looked up. A new one raises
an attention item; the user updates or discards it. An update goes to
``<state>/programs/<provider>/<release>`` and is tried in a container before it counts. An agent
gets it at its next start: it appears in the shared folder its container has mounted anyway, and
its commands come first on the session's ``PATH``. The release before it is kept, to go back to.

Events: ``terok.programs`` (a list of ``ProgramStatus``) whenever something changes.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import platform
import re
import shutil
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import Field, TypeAdapter

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.events import Event
from agent_dashboard.runtime.base import RuntimeFailure

log = logging.getLogger(__name__)

EVENT = "terok.programs"
KIND = "update"  # the attention kind
BUILTIN_FILE = Path(__file__).with_name("programs.yml")
REGISTRY = "https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json"
NPM = "https://registry.npmjs.org"
INSTALL_S = 900
TRY_S = 60
AUTH_REQUIRED = -32000  # ACP: sign in first
FOLDER = "programs"  # below the state folder and in every shared folder
_RELEASE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,120}")
_PACKAGE = re.compile(r"(@[a-z0-9~][a-z0-9._~-]*/)?[a-z0-9~][a-z0-9._~-]*")


class Recipe(DomainModel):
    name: str
    registry: str
    cli: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    commands: dict[str, str] = Field(default_factory=dict)
    # Other providers of the dashboard whose agents run this program.
    providers: list[str] = Field(default_factory=list)


class Archive(DomainModel):
    url: str
    sha256: str
    cmd: str


class Release(DomainModel):
    # Folder name: the versions of everything in it.
    id: str
    # What the user knows it by: the version of the provider's own program.
    version: str
    # npm packages with their version; the last one is the adapter.
    packages: list[str] = Field(default_factory=list)
    archive: Archive | None = None
    # Arguments that make the adapter's command speak ACP.
    args: list[str] = Field(default_factory=list)


class Installed(DomainModel):
    current: Release | None = None
    previous: Release | None = None
    # Id of the release the user does not want to be asked about.
    discarded: str | None = None


class ProgramStatus(DomainModel):
    provider: str
    name: str
    # Newest version, unknown before the first lookup.
    latest: str | None = None
    # Version agents get at their next start; null: the one built into their container.
    current: str | None = None
    previous: str | None = None
    newer: bool = False
    discarded: bool = False
    state: Literal["idle", "running", "failed"] = "idle"
    # What the update does now, or why it failed.
    detail: str = ""
    # The open attention item about it.
    attention: str | None = None


_recipes = TypeAdapter(dict[str, Recipe])
_state = TypeAdapter(dict[str, Installed])


def load_recipes(user_file: Path) -> dict[str, Recipe]:
    recipes = _recipes.validate_python(yaml.safe_load(BUILTIN_FILE.read_text("utf-8")))
    try:
        own = yaml.safe_load(user_file.read_text("utf-8")) or {}
        recipes.update(_recipes.validate_python(own))
    except FileNotFoundError:
        pass
    except (OSError, yaml.YAMLError, ValueError) as exc:
        log.warning("%s skipped: %s", user_file, exc)
    return recipes


def _npm_name(spec: str) -> str:
    """``@scope/name`` of ``@scope/name@1.2.3``."""
    return spec[: spec.index("@", 1)]


def _checked(package: str, version: str) -> str:
    if not _PACKAGE.fullmatch(package) or not _RELEASE.fullmatch(version):
        raise RuntimeFailure(f"unexpected release {package}@{version}")
    return f"{package}@{version}"


def read_release(recipe: Recipe, registry: dict, cli_version: str | None) -> Release:
    """The newest release of a program from the registry's list and npm's answer."""
    entry = next((a for a in registry.get("agents", []) if a.get("id") == recipe.registry), None)
    if entry is None:
        raise RuntimeFailure(f"the registry has no {recipe.registry!r}")
    adapter = str(entry["version"])
    packages = [_checked(recipe.cli, cli_version)] if recipe.cli and cli_version else []
    archive, args = None, []
    distribution = entry.get("distribution") or {}
    if npx := distribution.get("npx"):
        name, _, version = str(npx["package"]).rpartition("@")
        packages.append(_checked(name, version))
        args = [str(a) for a in npx.get("args") or []]
    else:
        machine = {"arm64": "aarch64", "amd64": "x86_64"}.get(
            platform.machine().lower(), platform.machine().lower()
        )
        build = (distribution.get("binary") or {}).get(f"linux-{machine}")
        if not build or not build.get("sha256"):
            raise RuntimeFailure(f"the registry has no {recipe.registry} for linux-{machine}")
        archive = Archive(url=build["archive"], sha256=build["sha256"], cmd=build["cmd"])
        args = [str(a) for a in build.get("args") or []]
    release = "_".join(v for v in (cli_version, adapter) if v)
    if not _RELEASE.fullmatch(release):
        raise RuntimeFailure(f"unexpected version {release!r} of {recipe.name}")
    version = cli_version or adapter
    return Release(id=release, version=version, packages=packages, archive=archive, args=args)


def unpack(file: Path, name: str, target: Path) -> None:
    if name.endswith(".zip"):
        with zipfile.ZipFile(file) as z:
            z.extractall(target)
    else:
        with tarfile.open(file) as tar:
            tar.extractall(target, filter="data")


def link_commands(root: Path, recipe: Recipe, release: Release) -> str:
    """Fill ``bin/``; the name of the adapter's command."""
    folder = root / "bin"
    folder.mkdir()
    adapter = ""
    for spec in release.packages:
        package = root / "node_modules" / _npm_name(spec)
        found = json.loads((package / "package.json").read_text("utf-8")).get("bin") or {}
        if isinstance(found, str):
            found = {_npm_name(spec).rpartition("/")[2]: found}
        for command, path in found.items():
            target = (package / path).resolve()
            if "/" in command or not target.is_relative_to(root.resolve()):
                raise RuntimeFailure(f"{spec} has an unusable command {command!r}")
            (folder / command).unlink(missing_ok=True)
            (folder / command).symlink_to(os.path.relpath(target, folder.resolve()))
            adapter = command
    if release.archive:
        target = (root / release.archive.cmd).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file():
            raise RuntimeFailure(f"{release.archive.url} has no {release.archive.cmd}")
        target.chmod(0o755)
        adapter = target.name
        (folder / adapter).symlink_to(os.path.relpath(target, folder.resolve()))
    for command, text in recipe.commands.items():
        (folder / command).write_text(text)
        (folder / command).chmod(0o755)
    return adapter


def copy_links(source: Path, target: Path) -> None:
    """A copy that shares the files' space on the disk (hard links)."""
    if target.is_dir():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".new-", dir=target.parent))
    try:
        shutil.copytree(source, staging, symlinks=True, copy_function=os.link, dirs_exist_ok=True)
        staging.chmod(0o755)
        os.rename(staging, target)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True)
        if not target.is_dir():  # another agent's start was faster
            raise


async def _end(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 10)
        except TimeoutError:
            proc.kill()


async def run(argv: list[str], timeout: float) -> None:
    """Run a command to its end."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        raise RuntimeFailure(f"not finished after {timeout:.0f} s") from None
    finally:
        await _end(proc)
    if proc.returncode:
        raise RuntimeFailure(_tail(out) or f"exit code {proc.returncode}")


async def converse(argv: list[str], timeout: float) -> None:
    """Greet an adapter and start a conversation. A demand for a sign-in is an answer too: the
    program works then. One that greets and then stays silent would block every agent."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        limit=16 * 2**20,
    )
    seen = b""

    async def ask(number: int, method: str, params: dict) -> dict:
        nonlocal seen
        message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        await proc.stdin.drain()
        while line := await proc.stdout.readline():
            seen = (seen + line)[-10_000:]
            try:
                answer = json.loads(line)
            except ValueError:
                continue
            if isinstance(answer, dict) and answer.get("id") == number and "method" not in answer:
                return answer
        raise RuntimeFailure(_tail(seen) or "it ended without an answer")

    step = "the greeting"
    try:
        async with asyncio.timeout(timeout):
            hello = await ask(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            if "result" not in hello:
                raise RuntimeFailure(str(hello.get("error"))[:600])
            step = "a new conversation"
            started = await ask(2, "session/new", {"cwd": "/tmp", "mcpServers": []})
    except TimeoutError:
        raise RuntimeFailure(f"no answer to {step} after {timeout:.0f} s") from None
    except OSError as exc:
        raise RuntimeFailure(f"{_tail(seen) or exc}") from exc
    finally:
        await _end(proc)
    error = started.get("error")
    if error and not (error.get("code") == AUTH_REQUIRED or "auth" in str(error).lower()):
        raise RuntimeFailure(str(error)[:600])


def _tail(out: bytes) -> str:
    return out.decode(errors="replace").strip()[-600:]


class ProgramService:
    def __init__(self, services: Any) -> None:
        self.services = services
        self.root = services.config.state_dir / FOLDER
        self.file = self.root / "programs.json"
        self.recipes = load_recipes(services.config.config_dir / "programs.yml")
        self.latest: dict[str, Release] = {}
        self._agent_programs: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        self._running: dict[str, str] = {}
        self._tasks: set[asyncio.Task] = set()
        self.installed = self._load()
        self._prune()

    # ------------------------------------------------------------------ state

    def _load(self) -> dict[str, Installed]:
        try:
            return _state.validate_json(self.file.read_bytes())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log.warning("%s skipped: %s", self.file, exc)
            return {}

    def _save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_bytes(_state.dump_json(self.installed, indent=1))
        tmp.replace(self.file)

    def _of(self, provider: str) -> Installed:
        return self.installed.setdefault(provider, Installed())

    def _prune(self) -> None:
        """Remove releases nothing starts any more. Only at the dashboard's start: until then
        a session may still run one of them."""
        roots = [self.root, *(f.root / FOLDER for f in self._folders())]
        for root in roots:
            for path in root.glob("*/*"):
                have = self.installed.get(path.parent.name, Installed())
                keep = {r.id for r in (have.current, have.previous) if r}
                if path.is_dir() and not path.is_symlink() and path.name not in keep:
                    shutil.rmtree(path, ignore_errors=True)

    def _folders(self) -> list:
        from agent_dashboard.shared.folder import SharedFolders  # noqa: PLC0415

        return SharedFolders(self.services.config).all()

    def status(self) -> list[ProgramStatus]:
        items = {i.agent: i.id for i in self._items()}
        found = []
        for provider, recipe in self.recipes.items():
            have, latest = self.installed.get(provider, Installed()), self.latest.get(provider)
            running = self._running.get(provider)
            found.append(
                ProgramStatus(
                    provider=provider,
                    name=recipe.name,
                    latest=latest.version if latest else None,
                    current=have.current.version if have.current else None,
                    previous=have.previous.version if have.previous else None,
                    newer=self._newer(provider),
                    discarded=bool(latest and latest.id == have.discarded),
                    state="running" if running else "failed" if provider in self.errors else "idle",
                    detail=running or self.errors.get(provider, ""),
                    attention=items.get(_owner(provider)),
                )
            )
        return found

    def _newer(self, provider: str) -> bool:
        latest, have = self.latest.get(provider), self.installed.get(provider, Installed())
        return latest is not None and (have.current is None or have.current.id != latest.id)

    def _publish(self) -> None:
        self.services.bus.publish(EVENT, self.status())

    # ------------------------------------------------------------------ looking for releases

    def program_of(self, provider: str) -> str:
        """The program that runs the agents of a provider."""
        serves = (name for name, recipe in self.recipes.items() if provider in recipe.providers)
        return provider if provider in self.recipes else next(serves, provider)

    def on_node(self, event: Event) -> None:
        """Reuse the startup lookup when a Terok agent changes programs."""
        if not self.latest:
            return
        data = event.data
        program = None
        if data.get("kind") == "agent" and data.get("runtime") == "terok":
            program = self.program_of(data["agent_cli"])
        if self._agent_programs.get(data["id"]) != program:
            self._ask()
            self._publish()

    async def fetch(self, url: str) -> Any:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.json()

    async def check(self) -> list[ProgramStatus]:
        """Look up the newest releases and ask the user about new ones."""
        try:
            registry = await self.fetch(REGISTRY)
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeFailure(f"looking for new releases failed: {exc}") from exc

        async def one(provider: str, recipe: Recipe) -> None:
            try:
                cli = None
                if recipe.cli:
                    cli = str((await self.fetch(f"{NPM}/{recipe.cli}/latest"))["version"])
                self.latest[provider] = read_release(recipe, registry, cli)
            except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeFailure) as exc:
                log.warning("no release of %s found: %s", recipe.name, exc)

        await asyncio.gather(*(one(p, r) for p, r in self.recipes.items()))
        self._ask()
        self._publish()
        return self.status()

    def _items(self) -> list:
        try:
            items = self.services.get("attention").list()
        except LookupError:
            return []
        return [i for i in items if i.kind == KIND]

    def _close(self, provider: str, except_summary: str = "") -> None:
        for item in self._items():
            if item.agent == _owner(provider) and item.summary != except_summary:
                self.services.get("attention").resolve(item.id)

    def _ask(self) -> None:
        self._agent_programs = {
            agent.id: self.program_of(agent.agent_cli)
            for agent in self.services.graph.agents()
            if agent.runtime == "terok"
        }
        used = set(self._agent_programs.values())
        for provider, recipe in self.recipes.items():
            latest, have = self.latest.get(provider), self.installed.get(provider, Installed())
            if latest is None:
                continue
            if provider not in used or not self._newer(provider) or latest.id == have.discarded:
                self._close(provider)
                continue
            now = have.current.version if have.current else "the version built into its container"
            what = f"{recipe.name} {latest.version}"
            if have.current and have.current.version == latest.version:
                what = f"A new adapter for {what}"
            summary = (
                f"{what} is available. Agents use {now} until you update, and the new one from "
                "their next start on. No rebuild is needed."
            )
            self._close(provider, except_summary=summary)
            try:
                self.services.get("attention").raise_item(_owner(provider), KIND, summary)
            except LookupError:
                return

    # ------------------------------------------------------------------ the user's answers

    def _known(self, provider: str) -> Recipe:
        if provider not in self.recipes:
            raise RuntimeFailure(f"the dashboard does not update {provider!r}")
        if provider in self._running:
            raise RuntimeFailure(f"{self.recipes[provider].name} is being updated")
        return self.recipes[provider]

    def discard(self, provider: str) -> list[ProgramStatus]:
        """Do not ask about the newest release again; the next one is a new question."""
        self._known(provider)
        if latest := self.latest.get(provider):
            self._of(provider).discarded = latest.id
            self._save()
        self._close(provider)
        self._publish()
        return self.status()

    def go_back(self, provider: str) -> list[ProgramStatus]:
        """Use the release before the current one (from an agent's next start on)."""
        recipe, have = self._known(provider), self._of(provider)
        if have.previous is None or not self._dir(provider, have.previous).is_dir():
            raise RuntimeFailure(f"there is no earlier {recipe.name} to go back to")
        if have.current:
            have.discarded = have.current.id
        have.current, have.previous = have.previous, have.current
        self._save()
        self._ask()
        self._publish()
        return self.status()

    def update(self, provider: str, image: str) -> list[ProgramStatus]:
        """Fetch the newest release in the background, with the npm of the agents' ``image``."""
        recipe, release = self._known(provider), self.latest.get(provider)
        if release is None:
            raise RuntimeFailure(f"no release of {recipe.name} is known yet; check for updates")
        self._running[provider] = "starting"
        self.errors.pop(provider, None)
        task = asyncio.get_running_loop().create_task(
            self._update(provider, recipe, release, image)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        self._publish()
        return self.status()

    def _step(self, provider: str, text: str) -> None:
        self._running[provider] = text
        self._publish()

    async def _update(self, provider: str, recipe: Recipe, release: Release, image: str) -> None:
        try:
            if not self._dir(provider, release).is_dir():
                await self._install(provider, recipe, release, image)
            have = self._of(provider)
            if have.current is None or have.current.id != release.id:
                have.previous, have.current = have.current, release
            have.discarded = None
            self._save()
            self._close(provider)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            log.warning("updating %s failed: %s", recipe.name, exc)
            self.errors[provider] = str(exc)[:2000] or type(exc).__name__
        finally:
            self._running.pop(provider, None)
            self._publish()

    # ------------------------------------------------------------------ installing

    def _dir(self, provider: str, release: Release) -> Path:
        return self.root / provider / release.id

    async def _install(self, provider: str, recipe: Recipe, release: Release, image: str) -> None:
        target = self._dir(provider, release)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".new-", dir=target.parent))
        try:
            staging.chmod(0o755)
            if release.archive:
                self._step(provider, f"downloading {recipe.name} {release.version}")
                await self._download(release.archive, staging)
            if release.packages:
                self._step(provider, f"installing {recipe.name} {release.version}")
                await self.npm(image, staging, release.packages)
            adapter = await asyncio.to_thread(link_commands, staging, recipe, release)
            self._step(provider, f"trying {recipe.name} {release.version}")
            env = {k: v.replace("{bin}", "/out/bin") for k, v in recipe.env.items()}
            try:
                await self.trial(image, staging, [f"/out/bin/{adapter}", *release.args], env)
            except RuntimeFailure as exc:
                raise RuntimeFailure(
                    f"{recipe.name} {release.version} does not work, so agents keep what they "
                    f"have: {exc}"
                ) from exc
            os.rename(staging, target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    async def _download(self, archive: Archive, target: Path) -> None:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".download-") as file:
            digest = hashlib.sha256()
            try:
                async with (
                    httpx.AsyncClient(timeout=60, follow_redirects=True) as client,
                    client.stream("GET", archive.url) as response,
                ):
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        digest.update(chunk)
                        file.write(chunk)
            except httpx.HTTPError as exc:
                raise RuntimeFailure(f"downloading {archive.url} failed: {exc}") from exc
            if digest.hexdigest() != archive.sha256.lower():
                raise RuntimeFailure(f"{archive.url} is not the file the registry describes")
            file.flush()
            await asyncio.to_thread(unpack, Path(file.name), archive.url, target)

    @staticmethod
    def container(image: str, volume: str, argv: list[str], *options: str) -> list[str]:
        """argv for a throwaway container of the agents' image, as the agents' user."""
        return [
            "podman", "run", "--rm", "-i", "--init", "--userns=keep-id:uid=1000,gid=1000",
            "--volume", volume, "-e", "HOME=/tmp", *options, "--entrypoint", argv[0], image,
            *argv[1:],
        ]  # fmt: skip

    async def npm(self, image: str, folder: Path, packages: list[str]) -> None:
        argv = ["npm", "install", "--prefix", "/out", "--no-fund", "--no-audit"]
        argv += ["--loglevel=error", *packages]
        await run(self.container(image, f"{folder}:/out:z", argv), INSTALL_S)

    async def trial(self, image: str, folder: Path, argv: list[str], env: dict[str, str]) -> None:
        options = [a for k, v in env.items() for a in ("-e", f"{k}={v}")]
        await converse(self.container(image, f"{folder}:/out:ro,z", argv, *options), TRY_S)

    # ------------------------------------------------------------------ for a session

    async def for_session(self, provider: str, shared: Path, target: str) -> tuple[str, dict]:
        """The folder with the commands (``""``: use the container's own) and the environment
        for a new session; ``shared`` is the agent's shared folder, ``target`` where it is
        mounted."""
        provider = self.program_of(provider)
        have, recipe = self.installed.get(provider), self.recipes.get(provider)
        if have is None or have.current is None or recipe is None:
            return "", {}
        part = Path(FOLDER) / provider / have.current.id
        try:
            await asyncio.to_thread(copy_links, self._dir(provider, have.current), shared / part)
        except OSError as exc:
            log.warning("agents use the %s of their container: %s", recipe.name, exc)
            return "", {}
        folder = f"{target}/{part}/bin"
        return folder, {k: v.replace("{bin}", folder) for k, v in recipe.env.items()}

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()


def _owner(provider: str) -> str:
    """Stands in for the agent of an attention item that belongs to no agent."""
    return f"program:{provider}"
