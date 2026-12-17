"""The one way the host runs git (PLAN.md 11.10, "How the host runs git").

Fixed argument lists, never a shell. No terminal prompts and SSH in batch mode, so a missing
credential fails with a message instead of hanging. Hooks off, the ``ext`` and ``fd``
transports refused, objects checked on every transfer, no automatic gc (objects a pending
request names must stay), and a timeout on every call. The caller's ``GIT_*`` environment is
dropped so nothing from the dashboard's own environment redirects a command.

Also the input checks: repo URLs, repo names and branch names.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

FIXED_CONFIG = (
    "core.hooksPath=/dev/null",
    "protocol.ext.allow=never",
    "protocol.fd.allow=never",
    "transfer.fsckObjects=true",
    "fetch.fsckObjects=true",
    "receive.fsckObjects=true",
    "gc.auto=0",
    "push.followTags=false",
    "core.askPass=",
    "credential.interactive=false",
)
# Answers git's credential question with the token of the command's environment.
TOKEN_HELPER = (
    '!f() { test "$1" = get || exit 0; echo "username=$AGENTDASH_GIT_USER"; '
    'echo "password=$AGENTDASH_GIT_TOKEN"; }; f'
)
LOCAL_TIMEOUT_S = 60.0
NETWORK_TIMEOUT_S = 600.0
MAX_OUTPUT = 4 * 1024 * 1024


@dataclass(frozen=True)
class HttpsToken:
    """A token for git over https: GitHub takes it as the password of ``x-access-token``,
    GitLab of ``oauth2``."""

    user: str
    token: str

    def __repr__(self) -> str:  # never in a log
        return f"HttpsToken(user={self.user!r}, token=<hidden>)"


@dataclass(frozen=True)
class SshKey:
    """The one SSH key git offers (``ssh -o IdentitiesOnly=yes -i``): the file of its public
    half; the private half is in the user's SSH agent."""

    public_file: Path


class GitError(Exception):
    """A git command failed; the message is meant for the user or the agent."""


@dataclass
class GitResult:
    code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.code == 0


def git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes",
        SSH_ASKPASS_REQUIRE="never",
        LC_ALL="C",
    )
    env.pop("SSH_ASKPASS", None)
    return env


async def run(
    args: list[str],
    git_dir: Path | None = None,
    timeout: float = LOCAL_TIMEOUT_S,
    stdin: bytes | None = None,
    check: bool = True,
    stdout_file: Path | None = None,
    auth: HttpsToken | SshKey | None = None,
) -> GitResult:
    """Run ``git <fixed config> [--git-dir D] <args>``. Raises ``GitError`` when ``check``.

    ``auth``: a dashboard token for https remotes. Git asks a credential helper that reads it
    from this command's environment (never from the command line); the user's own helpers are
    left out for that command. Or the SSH key an ssh remote logs in with."""
    cmd = ["git"]
    for item in FIXED_CONFIG:
        cmd += ["-c", item]
    env = git_env()
    if isinstance(auth, SshKey):
        from agent_dashboard.repos.sshkeys import ssh_command  # noqa: PLC0415

        env["GIT_SSH_COMMAND"] = ssh_command(auth.public_file)
    elif auth is not None:
        cmd += ["-c", "credential.helper=", "-c", f"credential.helper={TOKEN_HELPER}"]
        env |= {"AGENTDASH_GIT_USER": auth.user, "AGENTDASH_GIT_TOKEN": auth.token}
    if git_dir is not None:
        cmd.append(f"--git-dir={git_dir}")
    cmd += args
    sink = open(stdout_file, "xb") if stdout_file is not None else None  # noqa: SIM115, ASYNC230
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=sink if sink is not None else asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(git_dir) if git_dir is not None and git_dir.is_dir() else "/",
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise GitError(f"git {args[0]} timed out after {timeout:g} s") from None
        except asyncio.CancelledError:
            proc.kill()
            raise
    finally:
        if sink is not None:
            sink.close()
    out = out or b""
    result = GitResult(
        proc.returncode or 0,
        out[:MAX_OUTPUT].decode("utf-8", "replace"),
        err[:MAX_OUTPUT].decode("utf-8", "replace"),
    )
    if check and not result.ok:
        raise GitError(explain(result.stderr) or f"git {args[0]} failed ({result.code})")
    return result


def explain(stderr: str) -> str:
    """The useful lines of git's error output, with a hint for missing credentials."""
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip()]
    text = "\n".join(lines[-8:])
    low = stderr.lower()
    if (
        "terminal prompts disabled" in low
        or "permission denied (publickey" in low
        or "could not read username" in low
        or "authentication failed" in low
        or "host key verification failed" in low
    ):
        text += (
            "\n(git on this machine has no working credential for this URL; set up an SSH key "
            "or a credential helper for your user, the dashboard stores none)"
        )
    return text


# ---------------------------------------------------------------------- input checks

_SCP = re.compile(r"^[A-Za-z0-9._-]+@([A-Za-z0-9.-]+):(.+)$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")


def check_url(url: str) -> str:
    """A repo URL: ``https://``, ``ssh://``, ``user@host:path``, ``file://`` or an absolute
    path. Never starts with ``-``, no whitespace or control characters, no remote helper
    (``x::y``), no password in the URL."""
    if not isinstance(url, str) or not url or len(url) > 2000:
        raise ValueError("give the repository URL")
    if url.startswith("-"):
        raise ValueError("a repository URL never starts with '-'")
    if any(ord(c) < 33 or c == "\x7f" for c in url):
        raise ValueError("a repository URL has no spaces or control characters")
    if "::" in url:
        raise ValueError("remote helper URLs (x::y) are not allowed")
    if url.startswith(("https://", "ssh://")):
        parts = urlsplit(url)
        host = parts.hostname or ""
        if not host or host.startswith("-"):
            raise ValueError(f"{url!r} names no valid host")
        if parts.password:
            raise ValueError(
                "do not put a password or token in the URL; git on this machine uses its own "
                "credential helper or SSH key"
            )
        if parts.username and parts.username.startswith("-"):
            raise ValueError(f"{url!r} has an invalid user name")
        if not parts.path.strip("/"):
            raise ValueError(f"{url!r} names no repository path")
        return url
    if url.startswith("file://"):
        if not urlsplit(url).path.startswith("/"):
            raise ValueError("a file:// URL needs an absolute path")
        return url
    if url.startswith("/"):
        return url
    match = _SCP.match(url)
    if match and "/" not in url.split(":", 1)[0] and not match.group(1).startswith("-"):
        if match.group(2).startswith("-"):
            raise ValueError(f"{url!r} has an invalid path")
        return url
    raise ValueError("the URL must be https://, ssh://, git@host:path, file:// or an absolute path")


def name_from_url(url: str) -> str:
    tail = re.split(r"[/:]", url.rstrip("/"))[-1]
    if tail.endswith(".git"):
        tail = tail[:-4]
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", tail).strip("-._")[:64]
    return slug or "repo"


def check_name(name: str) -> str:
    if not NAME_RE.match(name or "") or ".." in name or name.endswith((".git", ".lock")):
        raise ValueError(
            f"invalid repo name {name!r}: letters, digits, '.', '_' and '-', at most 64, not "
            "ending in .git"
        )
    return name


async def check_branch(name: str, what: str = "branch") -> str:
    """A branch name that passes ``git check-ref-format`` (as ``refs/heads/<name>``)."""
    if (
        not isinstance(name, str)
        or not name
        or len(name) > 200
        or name.startswith(("-", "refs/"))
        or name == "HEAD"
    ):
        raise ValueError(f"invalid {what} name {name!r}")
    result = await run(["check-ref-format", f"refs/heads/{name}"], check=False)
    if not result.ok:
        raise ValueError(f"invalid {what} name {name!r} (git check-ref-format refuses it)")
    return name
