"""Forge tokens the user entered in the dashboard, one per host.

They live in the dashboard's own state (``forge-tokens.json``, permissions 600), never in the
database, a backup or an agent's folder, and the API never sends one back: it only says whether
one is set. A token entered here comes before the environment and before the GitHub CLI.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from agent_dashboard import safefs

FILE = "forge-tokens.json"
MAX_BYTES = 64 * 1024
LABEL = r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?"
HOST_RE = re.compile(rf"{LABEL}(\.{LABEL})*")
TOKEN_RE = re.compile(r"[\x21-\x7e]{8,400}")


def check_host(host: str) -> str:
    host = host.strip().lower()
    if not HOST_RE.fullmatch(host) or len(host) > 253:
        raise ValueError(f"invalid host {host!r}")
    return host


class TokenStore:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self._lock = threading.Lock()

    def _read(self) -> dict[str, str]:
        data = safefs.read_file(self.state_dir, [FILE], MAX_BYTES)
        if not data:
            return {}
        try:
            found = json.loads(data)
        except ValueError:
            return {}
        if not isinstance(found, dict):
            return {}
        return {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, str)}

    def get(self, host: str) -> str | None:
        with self._lock:
            return self._read().get(host.lower())

    def hosts(self) -> set[str]:
        with self._lock:
            return set(self._read())

    def set(self, host: str, token: str | None) -> None:
        """Keep ``token`` for ``host``; empty or None removes it."""
        host = check_host(host)
        token = (token or "").strip()
        if token and not TOKEN_RE.fullmatch(token):
            raise ValueError("a token is 8 to 400 printable characters without spaces")
        with self._lock:
            tokens = self._read()
            if token:
                tokens[host] = token
            else:
                tokens.pop(host, None)
            data = (json.dumps(tokens, indent=1, sort_keys=True) + "\n").encode()
            safefs.write_file(self.state_dir, [FILE], data, mode=0o600)


_store: TokenStore | None = None


def use(store: TokenStore | None) -> None:
    """The store the forges read (set when the dashboard starts; None: none)."""
    global _store
    _store = store


def stored(host: str) -> str | None:
    return _store.get(host) if _store is not None else None
