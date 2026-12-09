"""Seam to the computeMCP gateway (PLAN.md 7.2): its HTTP API and its operator files.

The gateway (``computeMCP-gateway``, https://github.com/psychocoderHPC-bot/computeMCP) runs on
this host and owns every SSH route to the compute targets. The dashboard talks to it as the
operator: with the admin token in ``operator.token`` next to the gateway's ``config.toml``.

Everything here is plain HTTP over loopback (``urllib`` in a worker thread, so no extra
dependency). ``GatewayClient`` is the seam the bridge service uses and tests replace.
"""

from __future__ import annotations

import asyncio
import json
import os
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_PORT = 2222
# Gateway calls that may log into a target (2FA, slow Slurm allocations) get this long.
CONNECT_TIMEOUT_S = 600.0
STATUS_TIMEOUT_S = 10.0
ENROLL_POLL_S = 0.2
ENROLL_WAIT_S = 30.0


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


def container_url() -> str:
    """The gateway as seen from inside a terok task (Shield's reserved host grant)."""
    return os.environ.get(
        "AGENT_DASHBOARD_COMPUTEMCP_CONTAINER_URL",
        f"http://host.containers.internal:{gateway_port()}",
    )


@dataclass(frozen=True)
class TargetConfig:
    """What the dashboard needs to know about one configured target."""

    name: str
    interactive_auth: bool = False  # needs a second factor at every login
    multijob: bool = False  # 0.2.0 multi-job Slurm target (shared/private jobs)
    label: str = ""


@dataclass
class GatewayFiles:
    """The operator's view of the gateway configuration (read only, except revocation)."""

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

    def targets(self) -> dict[str, TargetConfig]:
        """Targets from ``config.toml`` and its ``include`` chain. Raises ``OSError`` or
        ``ValueError`` for a missing or broken file."""
        merged = _load_merged(self.config)
        found: dict[str, TargetConfig] = {}
        for name, raw in (merged.get("targets") or {}).items():
            if not isinstance(raw, dict):
                continue
            found[name] = TargetConfig(
                name=name,
                interactive_auth=bool(raw.get("interactive_auth")),
                multijob=bool(raw.get("slurm")) and bool(raw.get("bundle")),
                label=str(raw.get("label") or ""),
            )
        return found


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
        headers: dict[str, str] | None = None,
        timeout: float = STATUS_TIMEOUT_S,
    ) -> dict[str, Any]:
        hdrs = {"Accept": "application/json", **(headers or {})}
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

    async def reload(self) -> None:
        await self.call("POST", "/v1/reload", {})

    # ------------------------------------------------------------------ enrollment

    async def enroll(
        self,
        client_id: str,
        targets: list[str],
        label: str,
        job_limits: dict[str, int] | None = None,
    ) -> str:
        """The computeMCP handshake, both halves: request access for ``client_id``, approve
        exactly that request as the operator (the user's click is the approval) and collect
        the token, which the gateway hands out once. Never approves any other request."""
        created = await self.call(
            "POST",
            "/v1/enroll",
            {"client_id": client_id, "targets": targets, "label": label},
            auth=False,
        )
        request_id = str(created.get("request_id") or "")
        secret = str(created.get("poll_secret") or "")
        if not request_id or not secret:
            raise GatewayError(502, "the gateway's enrollment reply has no request id")
        body: dict[str, Any] = {}
        if job_limits:
            body["job_limits"] = job_limits
        await self.call("POST", f"/v1/enroll-requests/{_q(request_id)}/approve", body)
        deadline = asyncio.get_running_loop().time() + ENROLL_WAIT_S
        while True:
            polled = await self.call(
                "GET",
                f"/v1/enroll/{_q(request_id)}",
                auth=False,
                headers={"X-Enroll-Secret": secret},
            )
            status = polled.get("status")
            if status == "approved" and polled.get("token"):
                return str(polled["token"])
            if status not in (None, "pending", "approved"):
                raise GatewayError(409, f"enrollment of {client_id} ended as {status}")
            if asyncio.get_running_loop().time() > deadline:
                raise GatewayError(504, f"enrollment of {client_id} timed out")
            await asyncio.sleep(ENROLL_POLL_S)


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
