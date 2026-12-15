"""Agent CLI config files edited in place from the dashboard (PLAN.md 9.9).

terok mounts one config folder per CLI into every task (``<terok data>/sandbox-live/mounts``).
The user edits such a file here, the same way as the gateway's files in the Compute view: the
text as it is on disk, saved in place, refused when the file changed meanwhile.

Only files named in ``FILES`` are served; a path in a request is never opened. Secrets do not
leave the disk: a literal value of a key that looks like one (``apiKey``, ``token`` …) is shown as
``"<hidden N>"`` and goes back as it was when the text is saved. ``{env:…}`` and ``{file:…}``
references are no secrets and stay visible; they are the way to keep keys out of these files.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_BYTES = 512 * 1024
_SECRET_KEY = re.compile(r"(api_?key|token|secret|password|auth)", re.IGNORECASE)
_HIDDEN = re.compile(r"^<hidden (\d+)>$")


@dataclass(frozen=True)
class CliFile:
    cli: str
    label: str
    # Below terok's mounts directory.
    relative: str
    # Where the CLI sees it in a task.
    container_path: str


FILES: dict[str, CliFile] = {
    "opencode": CliFile(
        "opencode",
        "OpenCode providers and settings",
        "_opencode-config/opencode.json",
        "/home/dev/.config/opencode/opencode.json",
    ),
}


class CliConfigError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def mounts_dir() -> Path:
    """terok's shared mounts; ``AGENT_DASHBOARD_TEROK_MOUNTS`` overrides the default."""
    if override := os.environ.get("AGENT_DASHBOARD_TEROK_MOUNTS"):
        return Path(override)
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "terok" / "sandbox-live" / "mounts"


def path_of(cli: str) -> Path:
    entry = FILES.get(cli)
    if entry is None:
        raise CliConfigError(f"no config file for {cli!r}", 404)
    return mounts_dir() / entry.relative


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _secret(key: str, value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(_SECRET_KEY.search(key))
        and not value.startswith(("{env:", "{file:"))
        and value != ""
    )


def mask(data: Any) -> tuple[Any, list[str]]:
    """``data`` with every literal secret replaced by ``<hidden N>``, and the secrets by N."""
    secrets: list[str] = []

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                if _secret(key, item):
                    secrets.append(item)
                    out[key] = f"<hidden {len(secrets)}>"
                else:
                    out[key] = walk(item)
            return out
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    return walk(data), secrets


def unmask(data: Any, secrets: list[str]) -> Any:
    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, str) and (m := _HIDDEN.match(value)):
            index = int(m.group(1))
            if not 1 <= index <= len(secrets):
                raise CliConfigError(f"{value}: no such hidden value (keep it as it was shown)")
            return secrets[index - 1]
        return value

    return walk(data)


def _read(path: Path) -> tuple[bytes, Any]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return b"", {}
    if len(raw) > MAX_BYTES:
        raise CliConfigError(f"{path.name} is larger than {MAX_BYTES // 1024} KiB")
    try:
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        raise CliConfigError(
            f"{path.name} is not plain JSON ({exc.msg}, line {exc.lineno}); edit it by hand",
            409,
        ) from None
    return raw, data


def read(cli: str) -> dict[str, Any]:
    entry = FILES.get(cli)
    path = path_of(cli)
    raw, data = _read(path)
    shown, _ = mask(data)
    return {
        "cli": cli,
        "label": entry.label if entry else cli,
        "path": str(path),
        "container_path": entry.container_path if entry else "",
        "exists": path.exists(),
        "text": json.dumps(shown, indent=2) + "\n",
        "sha": _sha(raw),
    }


def save(cli: str, text: str, sha: str) -> dict[str, Any]:
    """Write ``text`` (as shown by ``read``) if the file is still the one read (``sha``)."""
    path = path_of(cli)
    if len(text.encode()) > MAX_BYTES:
        raise CliConfigError("the text is too large")
    try:
        edited = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliConfigError(f"not valid JSON: {exc.msg} (line {exc.lineno})") from None
    if not isinstance(edited, dict):
        raise CliConfigError("the file must hold one JSON object")
    raw, data = _read(path)
    if _sha(raw) != sha:
        raise CliConfigError("the file changed on disk meanwhile; load it again", 409)
    _, secrets = mask(data)
    content = (json.dumps(unmask(edited, secrets), indent=2) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return read(cli)
