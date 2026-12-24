"""Seam to the computeMCP gateway (PLAN.md 7.2): its HTTP API and its operator files.

The gateway (``computeMCP-gateway``, https://github.com/psychocoderHPC-bot/computeMCP) runs on
this host and owns every SSH route to the compute targets. The dashboard talks to it as the
operator: with the admin token in ``operator.token`` next to the gateway's ``config.toml``.

Everything here is plain HTTP over loopback (``urllib`` in a worker thread, so no extra
dependency). ``GatewayClient`` is the seam the bridge service uses and tests replace.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

DEFAULT_PORT = 2222
# Gateway calls that may log into a target (2FA, slow Slurm allocations) get this long.
CONNECT_TIMEOUT_S = 600.0
STATUS_TIMEOUT_S = 10.0
# Looking at a folder on the cluster, on storage that may be slow.
FOLDER_TIMEOUT_S = 90.0


class GatewayError(Exception):
    """A failed gateway call; ``status`` is the HTTP status (0: not reachable), ``code`` the
    gateway's own name for the problem when it gives one."""

    def __init__(self, status: int, message: str, code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def config_dir() -> Path:
    """The gateway's configuration directory (as computeMCP resolves it)."""
    explicit = os.environ.get("AGENT_DASHBOARD_COMPUTEMCP_CONFIG")
    if explicit:
        return Path(explicit).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "computeMCP-gateway"


def gateway_url() -> str:
    """The gateway as seen from this host."""
    return os.environ.get("AGENT_DASHBOARD_COMPUTEMCP_URL", f"http://127.0.0.1:{DEFAULT_PORT}")


def gateway_port() -> int:
    try:
        return int(gateway_url().rsplit(":", 1)[1].split("/", 1)[0])
    except (IndexError, ValueError):
        return DEFAULT_PORT


def container_url() -> str | None:
    """Another way for terok tasks to the gateway than the socket in their client kit."""
    return os.environ.get("AGENT_DASHBOARD_COMPUTEMCP_CONTAINER_URL")


@dataclass(frozen=True)
class TargetConfig:
    """What the dashboard needs to know about one unit: a machine or one of its environments
    (``<machine>.<env>``).

    On a machine without Slurm both are targets of the gateway. A Slurm machine is one target,
    and its units are environments of its queues: ``target`` and ``environment`` say which."""

    name: str
    interactive_auth: bool = False  # needs a second factor at every login
    multijob: bool = False  # a Slurm machine or one of its environments: containers run in jobs
    # The gateway's target, '' for ``name`` itself, and the environment of its queues ('' for a
    # unit that is a target of its own).
    target: str = ""
    environment: str = ""
    host: str = ""  # the first SSH route
    runtime: str = ""
    image: str = ""
    gpus: tuple[str, ...] = ()
    # How the gateway logs in to the container at the end of the route.
    client_key: str = ""
    container_user: str = "ubuntu"
    # The machine whose login this environment shares; None for a machine.
    environment_of: str | None = None
    # Seconds without use after which the gateway stops an environment's container (0: never).
    idle_stop: int = 0
    # Limits of its container, as configured (None: not set; 0: no limit).
    cpus: int | None = None
    memory: str | None = None
    # The keys its own table sets: an environment's (everything else comes from its machine), or
    # a machine's ``[container]`` and ``auto_connect``.
    own: dict[str, Any] = field(default_factory=dict, hash=False, compare=False)
    # A machine with ``[container]`` and ``[bundle]``: the gateway accepts environments for it.
    can_have_environments: bool = False
    # ``[bundle] provision-env``: shell lines the gateway runs on the host before the runtime.
    setup_lines: tuple[str, ...] = ()
    # The confirmed key of the SSH host (``route_host_key_sha256``), '' when none is set.
    host_pin: str = ""
    # The container's ``storage-root`` on the host (environments inherit it).
    storage: str = ""
    # The container's home directory on the host: ``host-home`` (never inherited by an
    # environment), else ``<storage>/<name>/home``, else "".
    home: str = ""

    @property
    def gateway_target(self) -> str:
        return self.target or self.name


# The environment of a Slurm machine's queues that is the machine's own unit: the container as
# ``[container]`` has it, without a recipe.
DEFAULT_ENVIRONMENT = "default"


@dataclass
class GatewayFiles:
    """The operator's view of the gateway configuration."""

    directory: Path = field(default_factory=config_dir)

    @property
    def config(self) -> Path:
        return self.directory / "config.toml"

    @property
    def tokens(self) -> Path:
        return self.directory / "tokens.toml"

    @property
    def operator_token(self) -> Path:
        return self.directory / "operator.token"

    def admin_token(self) -> str | None:
        env = os.environ.get("AGENT_DASHBOARD_COMPUTEMCP_TOKEN")
        if env:
            return env.strip()
        try:
            return self.operator_token.read_text().strip() or None
        except OSError:
            return None

    def operator_client(self) -> str:
        """The id of the client the dashboard's token belongs to ('' when it cannot be told)."""
        token = self.admin_token()
        if not token:
            return ""
        digest = "sha256:" + hashlib.sha256(token.encode()).hexdigest()
        try:
            listed = tomllib.loads(self.tokens.read_text()).get("tokens") or {}
        except (OSError, ValueError):
            listed = {}
        for name, value in listed.items():
            if value in (token, digest):
                return str(name)
        try:
            known = tomllib.loads(self.config.read_text()).get("clients") or {}
        except (OSError, ValueError):
            known = {}
        for name, table in known.items():
            if isinstance(table, dict) and (
                table.get("token") == token or table.get("token_hash") == digest
            ):
                return str(name)
        return ""

    def targets(self) -> dict[str, TargetConfig]:
        """Targets from ``config.toml`` and its ``include`` chain. Raises ``OSError`` or
        ``ValueError`` for a missing or broken file."""
        return parse_targets(_load_merged(self.config))


def parse_targets(config: dict[str, Any]) -> dict[str, TargetConfig]:
    """Every unit of the configuration: each target, and each environment of a target as
    ``<target>.<env>``. A target with ``queues`` is a Slurm machine: its own unit is the
    environment ``default`` of its queues, the others are its recipes and whatever else its
    queues name."""
    found: dict[str, TargetConfig] = {}
    for name, raw in (config.get("targets") or {}).items():
        if not isinstance(raw, dict):
            continue
        container = _table(raw, "container")
        bundle = raw.get("bundle")
        jobs = isinstance(raw.get("queues"), dict)
        machine = TargetConfig(
            name=name,
            interactive_auth=bool(raw.get("interactive_auth")),
            multijob=jobs,
            target=name if jobs else "",
            environment=DEFAULT_ENVIRONMENT if jobs else "",
            host=str(next(iter(raw.get("ssh_targets") or []), "")),
            runtime=str(container.get("runtime") or ""),
            image=_image(container.get("image")),
            gpus=tuple(str(g) for g in container.get("gpus") or []),
            client_key=str(raw.get("client_key") or ""),
            container_user=str(raw.get("container_user") or "ubuntu"),
            can_have_environments=bool(container) and isinstance(bundle, dict),
            setup_lines=_lines(bundle.get("provision-env") if isinstance(bundle, dict) else None),
            host_pin=str(raw.get("route_host_key_sha256") or ""),
            storage=str(container.get("storage-root") or ""),
            cpus=_cpus(container.get("cpus")),
            memory=_memory(container.get("memory")),
            own={**container, **{k: raw[k] for k in ("auto_connect",) if k in raw}},
        )
        # The jobs of a Slurm machine have a home per kind and environment below this folder.
        homes = str(raw.get("home_base") or "") or (
            f"{machine.storage.rstrip('/')}-homes" if machine.storage else ""
        )
        home = (
            (f"{homes.rstrip('/')}/{name}" if homes else "")
            if jobs
            else _home(name, container.get("host-home"), machine.storage)
        )
        machine = replace(machine, home=home)
        found[name] = machine
        environments = dict(_table(raw, "environments"))
        if jobs:
            for queue in raw["queues"].values():
                for env, local in _table(queue, "environments").items():
                    if env != DEFAULT_ENVIRONMENT and isinstance(local, dict):
                        environments.setdefault(env, local)
        for env, table in environments.items():
            if not isinstance(table, dict):
                continue
            unit = f"{name}.{env}"
            found[unit] = replace(
                machine,
                name=unit,
                environment=env if jobs else "",
                home=home if jobs else _home(unit, table.get("host-home"), machine.storage),
                image=_image(table["image"]) if "image" in table else machine.image,
                gpus=tuple(str(g) for g in table["gpus"]) if "gpus" in table else machine.gpus,
                environment_of=name,
                idle_stop=_seconds(table.get("idle_stop")),
                cpus=_cpus(table["cpus"]) if "cpus" in table else machine.cpus,
                memory=_memory(table["memory"]) if "memory" in table else machine.memory,
                own=dict(table),
                can_have_environments=False,
            )
    return found


def _table(parent: Any, name: str) -> dict[str, Any]:
    value = parent.get(name) if isinstance(parent, dict) else None
    return value if isinstance(value, dict) else {}


def _lines(value: Any) -> tuple[str, ...]:
    return tuple(str(v) for v in value) if isinstance(value, list) else ()


def _home(name: str, host_home: Any, storage: str) -> str:
    if host_home:
        return str(host_home)
    return f"{storage.rstrip('/')}/{name}/home" if storage else ""


def _image(value: Any) -> str:
    return str(value or "").removeprefix("docker://")


def _seconds(value: Any) -> int:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0


def _cpus(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _memory(value: Any) -> str | None:
    return str(value) if isinstance(value, int | str) and not isinstance(value, bool) else None


def _load_merged(path: Path, seen: set[Path] | None = None) -> dict[str, Any]:
    """``tomllib`` plus computeMCP's ``include = [...]`` (relative to the including file);
    tables of later files are merged key by key."""
    seen = seen if seen is not None else set()
    path = path.expanduser().resolve()
    if path in seen:
        return {}
    seen.add(path)
    data = tomllib.loads(path.read_text())
    merged: dict[str, Any] = {}
    for entry in data.get("include") or []:
        child = Path(str(entry)).expanduser()
        if not child.is_absolute():
            child = path.parent / child
        for c in sorted(child.parent.glob(child.name)) if "*" in child.name else [child]:
            _merge(merged, _load_merged(c, seen))
    _merge(merged, {k: v for k, v in data.items() if k != "include"})
    return merged


def _merge(into: dict[str, Any], other: dict[str, Any]) -> None:
    for key, value in other.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = value


class GatewayClient:
    """Operator calls on the gateway's HTTP API. The dashboard names units everywhere; which
    target and environment of the gateway a unit is, is told apart here and nowhere else."""

    def __init__(self, files: GatewayFiles | None = None, url: str | None = None) -> None:
        self.files = files or GatewayFiles()
        self.url = (url or gateway_url()).rstrip("/")

    # ------------------------------------------------------------------ transport

    async def call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        auth: bool = True,
        timeout: float = STATUS_TIMEOUT_S,
    ) -> dict[str, Any]:
        hdrs = {"Accept": "application/json"}
        if auth:
            token = self.files.admin_token()
            if not token:
                raise GatewayError(
                    0, f"No operator token: {self.files.operator_token} does not exist."
                )
            hdrs["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url + path, data=data, method=method, headers=hdrs)
        return await asyncio.to_thread(_send, request, timeout)

    def _place(self, unit: str) -> tuple[str, str]:
        """The gateway's target for ``unit`` and the environment of its queues ('' without)."""
        try:
            cfg = self.files.targets().get(unit)
        except (OSError, ValueError):
            cfg = None
        return (cfg.gateway_target, cfg.environment) if cfg else (unit, "")

    # ------------------------------------------------------------------ status

    async def health(self) -> dict[str, Any]:
        return await self.call("GET", "/v1/health", auth=False, timeout=3)

    async def targets(self) -> dict[str, dict[str, Any]]:
        """The gateway's status of every unit. The units of a Slurm machine share its one
        login, so they have the same."""
        result = await self.call("GET", "/v1/targets")
        found = {t["name"]: t for t in result.get("targets", []) if isinstance(t, dict)}
        try:
            units = self.files.targets()
        except (OSError, ValueError):
            units = {}
        for unit, cfg in units.items():
            if cfg.multijob and cfg.gateway_target in found:
                row = found[cfg.gateway_target]
                found[unit] = {**row, "name": unit, "environment_of": cfg.environment_of}
        return found

    async def clients(self) -> dict[str, dict[str, Any]]:
        result = await self.call("GET", "/v1/clients")
        items = result.get("clients", result if isinstance(result, list) else [])
        return {c["name"]: c for c in items if isinstance(c, dict) and "name" in c}

    async def jobs(self, unit: str) -> list[dict[str, Any]]:
        """The Slurm jobs of ``unit``; none for a unit without Slurm."""
        target, environment = self._place(unit)
        if not environment:
            return []
        result = await self.call("GET", f"/v1/jobs?target={_q(target)}")
        found = [j for j in result.get("jobs", []) if isinstance(j, dict)]
        return [j for j in found if (j.get("environment") or DEFAULT_ENVIRONMENT) == environment]

    async def jobs_of(self, client_id: str) -> list[dict[str, Any]]:
        """The Slurm jobs a client owns, on whatever unit: also on one that is gone from the
        configuration already."""
        result = await self.call("GET", "/v1/jobs")
        found = [j for j in result.get("jobs", []) if isinstance(j, dict)]
        return [j for j in found if j.get("owner") == client_id]

    # ------------------------------------------------------------------ routes

    async def connect(self, target: str, factor: str | None = None) -> dict[str, Any]:
        """Open the unit's route; on a Slurm machine that is the login and starts no job."""
        target, _ = self._place(target)
        body: dict[str, Any] = {}
        if factor:
            body["factor"] = factor
        return await self.call(
            "POST", f"/v1/targets/{_q(target)}/connect", body, timeout=CONNECT_TIMEOUT_S
        )

    async def close_sessions(self, client_id: str) -> None:
        try:
            await self.call("DELETE", f"/v1/clients/{_q(client_id)}/sessions")
        except GatewayError as exc:
            if exc.status != 404:
                raise

    async def cancel_job(self, job_id: str) -> None:
        await self.call("POST", f"/v1/jobs/{_q(job_id)}/cancel", {})

    async def job(self, job_id: str) -> dict[str, Any] | None:
        result = await self.call("GET", "/v1/jobs")
        found = [j for j in result.get("jobs", []) if isinstance(j, dict)]
        return next((j for j in found if j.get("job_id") == job_id), None)

    async def diagnose(self, job_id: str) -> dict[str, Any]:
        """Slurm's reason why a job waits, asked over the open login."""
        return await self.call(
            "POST", f"/v1/jobs/{_q(job_id)}/diagnose", {}, timeout=CONNECT_TIMEOUT_S
        )

    async def preview(
        self, unit: str, overrides: dict[str, Any], queue: str | None = None
    ) -> dict[str, Any]:
        """What sbatch and srun would receive for a job of ``unit``; computed by the gateway
        without a login. ``queue``: the job kind to render (none: the machine's default)."""
        target, environment = self._place(unit)
        body: dict[str, Any] = {"environment": environment}
        if overrides:
            body["set"] = overrides
        if queue:
            body["queue"] = queue
        return await self.call("POST", f"/v1/targets/{_q(target)}/preview", body)

    async def shared(self, unit: str) -> dict[str, Any]:
        """Start (or reuse) the shared job of ``unit``'s machine over its open login: the
        machine's shared kind with that kind's default environment."""
        target, _ = self._place(unit)
        return await self.call(
            "POST", f"/v1/targets/{_q(target)}/shared", {}, timeout=CONNECT_TIMEOUT_S
        )

    # ------------------------------------------------------------------ folders of a cluster

    async def _pages(self, path: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        cursor = ""
        while True:
            more = f"&cursor={_q(cursor)}" if cursor else ""
            page = await self.call("GET", f"{path}&limit=200{more}")
            found += [i for i in page.get("items") or [] if isinstance(i, dict)]
            cursor = str(page.get("next_cursor") or "")
            if not cursor:
                return found

    async def folder_requests(self) -> list[dict[str, Any]]:
        """The requests of every client that wait for a decision."""
        return await self._pages("/v1/data/requests?status=pending")

    async def folder_request(self, request_id: str) -> dict[str, Any]:
        return await self.call("GET", f"/v1/data/requests/{_q(request_id)}")

    async def approve_folder(self, request_id: str, access: str, reason: str) -> dict[str, Any]:
        """The gateway looks at the folder over the machine's open login first."""
        return await self.call(
            "POST",
            f"/v1/data/requests/{_q(request_id)}/approve",
            {"access": access, "reason": reason},
            timeout=FOLDER_TIMEOUT_S,
        )

    async def deny_folder(self, request_id: str, reason: str) -> None:
        await self.call("POST", f"/v1/data/requests/{_q(request_id)}/deny", {"reason": reason})

    async def cancel_folder(self, request_id: str, reason: str) -> None:
        await self.call("POST", f"/v1/data/requests/{_q(request_id)}/cancel", {"reason": reason})

    async def folder_grants(self) -> list[dict[str, Any]]:
        """The folders clients have now."""
        return await self._pages("/v1/data/grants?status=active")

    async def share_folder(
        self, unit: str, client_id: str, path: str, access: str, reason: str
    ) -> dict[str, Any]:
        """Give a client a folder it did not ask for."""
        target, _ = self._place(unit)
        body = {
            "target": target,
            "for_client": client_id,
            "path": path,
            "access": access,
            "reason": reason,
        }
        return await self.call("POST", "/v1/data/grants", body, timeout=FOLDER_TIMEOUT_S)

    async def revoke_folder(self, grant_id: str, reason: str) -> dict[str, Any]:
        """Take a folder back; the answer names the jobs that still have it (``affected``)."""
        return await self.call("POST", f"/v1/data/grants/{_q(grant_id)}/revoke", {"reason": reason})

    async def reload(self) -> None:
        await self.call("POST", "/v1/reload", {})

    async def stop(self, target: str) -> dict[str, Any]:
        """Stop the unit's container (an environment's: that one only). Files are kept; the
        login closes with the last container of a machine. On a Slurm machine this closes the
        login of all its units, and its jobs go on."""
        target, _ = self._place(target)
        return await self.call(
            "POST", f"/v1/targets/{_q(target)}/stop", {}, timeout=CONNECT_TIMEOUT_S
        )


def _q(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")


def _send(request: urllib.request.Request, timeout: float) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        text, code = exc.read().decode(errors="replace").strip(), ""
        try:
            parsed = json.loads(text)
            text = str(parsed.get("error") or parsed.get("message") or text)
            code = str(parsed.get("code") or "")
        except (ValueError, AttributeError):
            pass
        raise GatewayError(exc.code, text[:500] or exc.reason, code) from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        raise GatewayError(0, f"the computeMCP gateway is not reachable: {reason}") from None
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise GatewayError(502, "the gateway sent no JSON") from None
    return parsed if isinstance(parsed, dict) else {"items": parsed}
