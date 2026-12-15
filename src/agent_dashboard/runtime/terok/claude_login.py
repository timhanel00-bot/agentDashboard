"""Claude Code's own folder for each dashboard agent (PLAN.md 9.8).

terok mounts one ``~/.claude`` into every task container: the login, but also the user's
``CLAUDE.md``, user-scope MCP servers, history and the auto memory, which Claude keys by the
working directory. Every agent works in ``/workspace``, so agents of all projects would read
and write one memory and follow instructions written for other work. A dashboard agent therefore
runs Claude with ``CLAUDE_CONFIG_DIR`` in its own task's terok folder (``CONFIG_DIR``, kept
across restarts): it starts with an empty memory, no CLAUDE.md and no MCP servers but the
dashboard's. Instructions reach it the vendor-neutral way, ``instructions.md`` (global and
project guidance included).

A fresh folder has no login. Claude Code's documented way to share one is a long-lived token
(``claude setup-token``) in ``CLAUDE_CODE_OAUTH_TOKEN``: the user enters it once in the
dashboard, it is stored in ``state_dir`` (mode 600) and passed to ``podman exec`` by name only,
never on a command line. Without a token, ``claude`` agents keep terok's shared folder as before;
the headless ``claude-api`` agents (API key through terok's vault) always get their own.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

CONFIG_DIR = "/home/dev/.terok/claude"
TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
FILE = "claude-oauth-token"
_TOKEN = re.compile(r"sk-ant-[A-Za-z0-9_-]{20,400}")


class ClaudeLogin:
    def __init__(self, state_dir: Path) -> None:
        self.path = Path(state_dir) / FILE

    def token(self) -> str | None:
        try:
            value = self.path.read_text().strip()
        except OSError:
            return None
        return value or None

    def set(self, token: str) -> None:
        token = token.strip()
        if not _TOKEN.fullmatch(token):
            raise ValueError("not a Claude token: `claude setup-token` prints one (sk-ant-…)")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(token + "\n")
        temporary.replace(self.path)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
