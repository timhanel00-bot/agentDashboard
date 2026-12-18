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


class GatewayError(Exception):
    """A failed gateway call; ``status`` is the HTTP status (0: not reachable)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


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
    """What the dashboard needs to know about one configured target: a machine (a target of its
    own) or one of its environments (``<machine>.<env>``, a target of the gateway as well)."""

    name: str
    interactive_auth: bool = False  # needs a second factor at every login
    multijob: bool = False  # 0.2.0 multi-job Slurm target (shared/private jobs)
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
    """Every target of the configuration, and every environment of a target as a target of its
    own named ``<target>.<env>``, as computeMCP loads them."""
    found: dict[str, TargetConfig] = {}
    for name, raw in (config.get("targets") or {}).items():
        if not isinstance(raw, dict):
            continue
        container = raw.get("container")
        container = container if isinstance(container, dict) else {}
        bundle = raw.get("bundle")
        machine = TargetConfig(
            name=name,
            interactive_auth=bool(raw.get("interactive_auth")),
            multijob=bool(raw.get("slurm")) and bool(raw.get("bundle")),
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
        machine = replace(machine, home=_home(name, container.get("host-home"), machine.storage))
        found[name] = machine
        environments = raw.get("environments")
        for env, table in (environments if isinstance(environments, dict) else {}).items():
            if not isinstance(table, dict):
                continue
            found[f"{name}.{env}"] = replace(
                machine,
                name=f"{name}.{env}",
                home=_home(f"{name}.{env}", table.get("host-home"), machine.storage),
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
    """Operator calls on the gateway's HTTP API."""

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

    # ------------------------------------------------------------------ status

    async def health(self) -> dict[str, Any]:
        return await self.call("GET", "/v1/health", auth=False, timeout=3)

    async def targets(self) -> dict[str, dict[str, Any]]:
        result = await self.call("GET", "/v1/targets")
        return {t["name"]: t for t in result.get("targets", []) if isinstance(t, dict)}

    async def clients(self) -> dict[str, dict[str, Any]]:
        result = await self.call("GET", "/v1/clients")
        items = result.get("clients", result if isinstance(result, list) else [])
        return {c["name"]: c for c in items if isinstance(c, dict) and "name" in c}

    async def jobs(self, target: str) -> list[dict[str, Any]]:
        try:
            result = await self.call("GET", f"/v1/jobs?target={_q(target)}")
        except GatewayError as exc:
            if exc.status in (400, 404):  # not a multi-job target, or an older gateway
                return []
            raise
        return [j for j in result.get("jobs", []) if isinstance(j, dict)]

    # ------------------------------------------------------------------ routes

    async def connect(self, target: str, factor: str | None = None) -> dict[str, Any]:
        """Open the target's route (and, on a multi-job target, its shared job)."""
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

    async def open(self, target: str, factor: str | None = None) -> dict[str, Any]:
        """Open a multi-job target's login only: no job, no container."""
        body = {"factor": factor} if factor else {}
        return await self.call(
            "POST", f"/v1/targets/{_q(target)}/open", body, timeout=CONNECT_TIMEOUT_S
        )

    async def preview(
        self, target: str, overrides: dict[str, Any], queue: str | None = None
    ) -> dict[str, Any]:
        """What sbatch and srun would receive; computed by the gateway without a login.
        ``queue``: the job kind to render (none: the target's default)."""
        body: dict[str, Any] = {"set": overrides} if overrides else {}
        if queue:
            body["queue"] = queue
        return await self.call("POST", f"/v1/targets/{_q(target)}/preview", body)

    async def partitions(self, target: str) -> dict[str, Any]:
        """The cluster's partitions as its scheduler reports them over the open login."""
        rows: list[Any] = []
        body: dict[str, Any] = {"operation": "discover_partitions"}
        page: dict[str, Any] = {}
        for _ in range(20):
            page = await self.call(
                "POST", f"/v1/targets/{_q(target)}/slurm", body, timeout=CONNECT_TIMEOUT_S
            )
            rows += page.get("rows") or []
            if not page.get("next_cursor"):
                break
            body = {"operation": "discover_partitions", "cursor": page["next_cursor"]}
        return {**page, "rows": rows}

    async def shared(
        self, target: str, overrides: dict[str, Any], factor: str | None = None
    ) -> dict[str, Any]:
        """Open the login and start (or reuse) the target's shared job."""
        body: dict[str, Any] = {"set": overrides} if overrides else {}
        if factor:
            body["factor"] = factor
        return await self.call(
            "POST", f"/v1/targets/{_q(target)}/shared", body, timeout=CONNECT_TIMEOUT_S
        )

    async def reload(self) -> None:
        await self.call("POST", "/v1/reload", {})

    async def stop(self, target: str) -> dict[str, Any]:
        """Stop the target's container (an environment's: that one only). Files are kept; the
        login closes with the last container of a machine."""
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
        text = exc.read().decode(errors="replace").strip()
        try:
            parsed = json.loads(text)
            text = str(parsed.get("error") or parsed.get("message") or text)
        except (ValueError, AttributeError):
            pass
        raise GatewayError(exc.code, text[:500] or exc.reason) from None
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
