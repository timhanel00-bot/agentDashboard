"""SSH hosts for compute targets (PLAN.md 7.2).

Two sources, both chosen by the user:

* A name from the SSH configuration the gateway uses (normally ``~/.ssh/config``). The dashboard
  reads that file only on request (``host_names``) and takes nothing but ``Host`` names from it.
* A host typed into the dashboard. It goes into the gateway's own ``ssh_config``, next to its
  ``config.toml``; the user's file is never written.

A typed host is a fixed set of checked fields (``bridge.models.ManualHost``), never free SSH
options: an SSH configuration can run commands (``ProxyCommand``, ``Match exec``) and open ports.
Its block also switches forwarding and proxy commands off, and includes the user's configuration
for every other host only. That covers what the gateway asks ``ssh -G``. Its SSH library
(asyncssh) reads ``~/.ssh/config`` once more when it connects, so the user's own ``Host *``
defaults can still apply, as in any ``ssh`` call; see "Known limits" in docs/compute-bridge.md.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Any

from agent_dashboard.bridge.gateway import GatewayFiles, _load_merged

ALIAS_PREFIX = "agentdash-"
MAX_BYTES = 1024 * 1024
_DEFAULT = "~/.ssh/config"
_SYSTEM = "/etc/ssh/ssh_config"
_INCLUDE = re.compile(r'^    Include "(.+)"$', re.MULTILINE)


def managed_path(files: GatewayFiles) -> Path:
    return files.directory / "ssh_config"


def configured(files: GatewayFiles) -> str:
    """``[ssh] config`` of the gateway ('' when it uses the user's default file). Raises
    ``OSError`` or ``ValueError`` for a missing or broken gateway configuration."""
    ssh = _load_merged(files.config).get("ssh")
    return str((ssh if isinstance(ssh, dict) else {}).get("config") or "")


def user_path(files: GatewayFiles) -> Path:
    """The user's SSH configuration as the gateway sees it."""
    try:
        path = configured(files)
        if path == str(managed_path(files)):
            included = _INCLUDE.search(managed_path(files).read_text())
            path = included.group(1) if included else ""
    except (OSError, ValueError):
        path = ""
    return Path(path or _DEFAULT).expanduser()


def host_names(path: Path) -> list[str]:
    """``Host`` names in ``path``, without patterns. ``Include`` is not followed. Raises
    ``OSError`` or ``ValueError``."""
    with path.open("rb") as fh:
        raw = fh.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("the file is too large")
    names: list[str] = []
    for line in raw.decode(errors="replace").splitlines():
        words = line.replace("=", " ", 1).replace('"', " ").split()
        if words and words[0].lower() == "host":
            names += [w for w in words[1:] if not set(w) & set("*?!#") and w not in names]
    return names


def alias(target: str) -> str:
    return ALIAS_PREFIX + target


def typed_host(files: GatewayFiles, name: str) -> str:
    """The address behind the alias of a host the user typed in ('' for any other name)."""
    if not name.startswith(ALIAS_PREFIX):
        return ""
    try:
        text = managed_path(files).read_text()
    except OSError:
        return ""
    found = re.search(rf"^Host {re.escape(name)}\n[ \t]+HostName (\S+)$", text, re.MULTILINE)
    return found.group(1) if found else ""


def block(name: str, host: dict[str, Any]) -> str:
    """The ``Host`` block of a typed host; its values were checked by ``ManualHost``."""
    lines = [f"Host {name}", f"    HostName {host['hostname']}", f"    Port {host['port']}"]
    if host.get("user"):
        lines.append(f"    User {host['user']}")
    if host.get("identity_file"):
        lines += [f'    IdentityFile "{host["identity_file"]}"', "    IdentitiesOnly yes"]
    lines += [
        f"    ProxyJump {host.get('proxy_jump') or 'none'}",
        "    ProxyCommand none",
        "    ClearAllForwardings yes",
        "    ForwardAgent no",
        "    ForwardX11 no",
        "    PermitLocalCommand no",
    ]
    return "\n".join(lines) + "\n\n"


def create(files: GatewayFiles) -> None:
    """Write the gateway's own ``ssh_config`` without hosts, unless it exists. Every host the
    user did not type here resolves exactly as before."""
    path = managed_path(files)
    if path.exists():
        return
    base = configured(files)
    if base and not base.startswith("/"):
        raise ValueError(f"[ssh] config in {files.config} is not an absolute path: {base}")
    if set(base) & set('"\\\n%$'):
        raise ValueError(f"[ssh] config in {files.config} has characters ssh would expand: {base}")
    # ssh -F skips the system-wide file, which plain ssh reads after the user's.
    includes = [base] if base else [_DEFAULT, _SYSTEM]
    _write(
        path,
        "# SSH hosts of compute targets added in agentDashboard. Written by the dashboard.\n\n"
        + f"Host * !{ALIAS_PREFIX}*\n"
        + "".join(f'    Include "{p}"\n' for p in includes),
    )


def add_host(files: GatewayFiles, name: str, host: dict[str, Any]) -> None:
    """Add or replace the block of ``name``; hosts come before the include, so they win."""
    remove_host(files, name)
    path = managed_path(files)
    text = path.read_text()
    marker = f"Host * !{ALIAS_PREFIX}*\n"
    if marker not in text:
        raise ValueError(f"{path} was changed by hand: the line '{marker.strip()}' is missing")
    _write(path, text.replace(marker, block(name, host) + marker, 1))


def remove_host(files: GatewayFiles, name: str) -> None:
    path = managed_path(files)
    try:
        text = path.read_text()
    except FileNotFoundError:
        return
    # The block: its Host line and the indented lines below it.
    new = re.sub(rf"^Host {re.escape(name)}\n(?:[ \t]+.*\n)*\n?", "", text, flags=re.MULTILINE)
    if new != text:
        _write(path, new)


def activate(files: GatewayFiles) -> None:
    """Point the gateway's ``[ssh] config`` at its own ``ssh_config``. The gateway reads this
    setting only when it starts."""
    text = files.config.read_text()
    line = f'config = "{managed_path(files)}"'
    header = re.search(r"^\[ssh\][^\n]*(?:\n|\Z)", text, re.MULTILINE)
    if header is None:
        new = text.rstrip("\n") + f"\n\n[ssh]\n{line}\n"
    else:
        rest = text[header.end() :]
        end = re.search(r"^\s*\[", rest, re.MULTILINE)
        table = rest[: end.start()] if end else rest
        kept = re.sub(r"^[ \t]*config[ \t]*=[^\n]*(?:\n|\Z)", "", table, flags=re.MULTILINE)
        new = text[: header.start()] + f"[ssh]\n{line}\n" + kept + rest[len(table) :]
    _check_edit(text, new, managed_path(files))
    _write(files.config, new, files.config.stat().st_mode & 0o777)


def _check_edit(old: str, new: str, managed: Path) -> None:
    """The edit changed exactly ``[ssh] config``, whatever the file's formatting."""
    before, after = tomllib.loads(old), tomllib.loads(new)
    if after.get("ssh", {}).pop("config", None) != str(managed):
        raise ValueError("[ssh] config could not be set")
    before.setdefault("ssh", {}).pop("config", None)
    if before != after:
        raise ValueError("the gateway configuration could not be edited safely")


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    tmp = path.with_name(path.name + ".agentdash.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
