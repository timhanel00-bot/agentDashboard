"""SSH keys a repo can log in with (PLAN.md 11.10).

Over SSH a forge takes no token: ``ssh`` offers the keys of this machine (those of the SSH
agent in its order, then ``~/.ssh/config`` and the default files) and the forge logs the
connection in as the account of the first key it knows, even when that account cannot see the
repo. A repo may name one key, by its public half: git then runs ``ssh -o IdentitiesOnly=yes
-i <that public key>``, and ssh offers only the agent's key that matches it.

Only public keys pass through here. They are kept in the dashboard's own state
(``ssh-keys/``) for ``ssh -i``; the private half stays in the user's SSH agent.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from agent_dashboard import safefs

FOLDER = "ssh-keys"
PROBE_TIMEOUT_S = 15.0
KEY_TYPES = (
    "ssh-ed25519",
    "ssh-rsa",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
)
_KEY_RE = re.compile(r"(\S+) ([A-Za-z0-9+/]+={0,3})(?: ([\x20-\x7e]{0,200}))?")
# What forges answer ``ssh -T``: GitHub "Hi <login>! ...", GitLab "Welcome to GitLab, @<login>!".
_LOGIN_RES = (
    re.compile(r"Hi ([A-Za-z0-9][A-Za-z0-9._-]*)!"),
    re.compile(r"Welcome to GitLab, @([A-Za-z0-9][A-Za-z0-9._-]*)!"),
)


def check_key(line: str) -> str:
    """A public key line ``<type> <base64> [comment]``, normalized; ValueError otherwise."""
    match = _KEY_RE.fullmatch(" ".join((line or "").split()))
    if not match or match.group(1) not in KEY_TYPES:
        raise ValueError("give the public half of an SSH key: '<type> <base64> [comment]'")
    kind, blob, comment = match.groups()
    try:
        base64.b64decode(blob, validate=True)
    except ValueError:
        raise ValueError("the SSH key's base64 part is damaged") from None
    return f"{kind} {blob} {comment}" if comment else f"{kind} {blob}"


def fingerprint(line: str) -> str:
    """``SHA256:...`` as ``ssh-add -l`` prints it."""
    blob = base64.b64decode(line.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def comment(line: str) -> str:
    parts = line.split(" ", 2)
    return parts[2] if len(parts) > 2 else ""


def ssh_target(url: str) -> tuple[str | None, str, int | None] | None:
    """``(user, host, port)`` of an ``ssh://`` or ``user@host:path`` URL; None: not SSH."""
    scp = re.fullmatch(r"(?:([\w.-]+)@)?([\w.-]+):(?!//)(.+)", url)
    if scp and not url.startswith(("/", "file:")):
        return scp.group(1), scp.group(2), None
    parts = urlsplit(url)
    if parts.scheme == "ssh" and parts.hostname:
        return parts.username, parts.hostname, parts.port
    return None


def key_file(state_dir: Path, line: str) -> Path:
    """The public key as a file for ``ssh -i`` (written once, 0600)."""
    line = check_key(line)
    name = hashlib.sha256(line.split()[1].encode()).hexdigest()[:24] + ".pub"
    path = state_dir / FOLDER / name
    if not path.is_file():
        safefs.write_file(state_dir, [FOLDER, name], (line + "\n").encode(), mode=0o600)
    return path


def ssh_command(key: Path | None) -> str:
    """``GIT_SSH_COMMAND``: batch mode, and with ``key`` that key alone."""
    if key is None:
        return "ssh -o BatchMode=yes"
    # git runs it through the shell: the path is the dashboard's own, quote it anyway.
    quoted = "'" + str(key).replace("'", "'\\''") + "'"
    return f"ssh -o BatchMode=yes -o IdentitiesOnly=yes -i {quoted}"


async def _run(args: list[str], timeout: float) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("SSH_ASKPASS", None)
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
    except OSError as exc:
        return 127, str(exc)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, f"no answer within {timeout:g} s"
    return proc.returncode or 0, (out or b"").decode(errors="replace")


async def agent_keys() -> tuple[list[str], str | None]:
    """The public keys of the user's SSH agent, in the order ssh offers them, and a problem."""
    if not os.environ.get("SSH_AUTH_SOCK"):
        return [], "the dashboard sees no SSH agent (SSH_AUTH_SOCK is not set where it runs)"
    code, out = await _run(["ssh-add", "-L"], 10.0)
    if code == 1:
        return [], "the SSH agent holds no key"
    if code != 0:
        return [], f"cannot ask the SSH agent: {out.strip()[:300]}"
    keys = []
    for line in out.splitlines():
        try:
            keys.append(check_key(line))
        except ValueError:
            continue
    return keys, None


async def login(url: str, key: Path | None) -> tuple[str | None, str | None]:
    """``(login, problem)``: the account the forge of ``url`` logs ``key`` in as (None: what
    plain ssh offers, the agent's keys in order)."""
    target = ssh_target(url)
    if target is None:
        return None, "not an SSH URL"
    user, host, port = target
    args = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
    if key is not None:
        args += ["-o", "IdentitiesOnly=yes", "-i", str(key)]
    if port:
        args += ["-p", str(port)]
    args += ["--", f"{user}@{host}" if user else host]
    _, out = await _run(args, PROBE_TIMEOUT_S)
    for pattern in _LOGIN_RES:
        found = pattern.search(out)
        if found:
            return found.group(1), None
    if "Permission denied" in out:
        return None, f"{host} knows no account with this key"
    last = next((s for s in reversed(out.strip().splitlines()) if s.strip()), "no answer")
    return None, last[:300]
