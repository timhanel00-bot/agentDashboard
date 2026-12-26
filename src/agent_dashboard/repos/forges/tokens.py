"""Forge tokens the user entered in the dashboard.

A token has an id, a label and the host it is for. Any number per host: one may be the host's
default, and a repo may be given one of its own (``Repo.forge_token``), so one token can serve
many repos and a repo another token than its neighbours. What a repo uses: its own token, else
its host's default, else the forge's own places (environment, GitHub CLI). A token remembers the
login it belongs to, so a repo or a request can name an account instead (``Forge.account_token``).
A host's default may also be an account this machine is logged in to (``default_account``)
instead of a token; it has at most one of the two.

They live in the dashboard's own state (``forge-tokens.json``, permissions 600), never in the
database, a backup or an agent's folder, and the API never sends one back. A file of the
older form (``{host: token}``) is read as one default token per host.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from agent_dashboard import safefs

FILE = "forge-tokens.json"
MAX_BYTES = 256 * 1024
LABEL = r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?"
HOST_RE = re.compile(rf"{LABEL}(\.{LABEL})*")
TOKEN_RE = re.compile(r"[\x21-\x7e]{8,400}")


def check_host(host: str) -> str:
    host = host.strip().lower()
    if not HOST_RE.fullmatch(host) or len(host) > 253:
        raise ValueError(f"invalid host {host!r}")
    return host


def check_token(token: str) -> str:
    token = token.strip()
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("a token is 8 to 400 printable characters without spaces")
    return token


def check_label(label: str) -> str:
    label = " ".join(label.split())
    if not label or len(label) > 80:
        raise ValueError("give the token a name of 1 to 80 characters")
    return label


@dataclass
class StoredToken:
    id: str
    label: str
    host: str
    token: str
    default: bool = False
    # The account it belongs to, as the forge told; "": not asked yet, or the token may not say.
    login: str = ""


_FIELDS = {f.name for f in fields(StoredToken)}


def _legacy_id(host: str) -> str:
    """A stable id for a token read from the older file form."""
    return hashlib.sha256(host.encode()).hexdigest()[:10]


class TokenStore:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ file

    def _read(self) -> list[StoredToken]:
        data = safefs.read_file(self.state_dir, [FILE], MAX_BYTES)
        if not data:
            return []
        try:
            found = json.loads(data)
        except ValueError:
            return []
        if isinstance(found, dict) and isinstance(found.get("tokens"), list):
            out = []
            for item in found["tokens"]:
                if not isinstance(item, dict):
                    continue
                try:
                    out.append(StoredToken(**{k: v for k, v in item.items() if k in _FIELDS}))
                except TypeError:
                    continue
            return out
        if isinstance(found, dict):  # the older form: one token per host
            return [
                StoredToken(id=_legacy_id(host), label=host, host=host, token=value, default=True)
                for host, value in sorted(found.items())
                if isinstance(host, str) and isinstance(value, str)
            ]
        return []

    def _read_accounts(self) -> dict[str, str]:
        """Host -> login of the hosts whose default is an account of this machine."""
        data = safefs.read_file(self.state_dir, [FILE], MAX_BYTES)
        try:
            found = json.loads(data) if data else {}
        except ValueError:
            return {}
        # The older file form has a host per key and no "tokens" list.
        if not isinstance(found, dict) or not isinstance(found.get("tokens"), list):
            return {}
        accounts = found.get("default_accounts")
        if not isinstance(accounts, dict):
            return {}
        return {h: a for h, a in accounts.items() if isinstance(a, str) and a}

    def _write(self, tokens: list[StoredToken], accounts: dict[str, str] | None = None) -> None:
        """``accounts``: the default accounts; None keeps them, except where a token is now the
        host's default."""
        if accounts is None:
            taken = {t.host for t in tokens if t.default}
            accounts = {h: a for h, a in self._read_accounts().items() if h not in taken}
        body: dict[str, object] = {"tokens": [asdict(t) for t in tokens]}
        if accounts:
            body["default_accounts"] = accounts
        data = (json.dumps(body, indent=1, sort_keys=True) + "\n").encode()
        safefs.write_file(self.state_dir, [FILE], data, mode=0o600)

    # ------------------------------------------------------------------ reading

    def all(self) -> list[StoredToken]:
        with self._lock:
            return self._read()

    def by_id(self, token_id: str) -> StoredToken | None:
        return next((t for t in self.all() if t.id == token_id), None)

    def default(self, host: str) -> StoredToken | None:
        host = host.lower()
        return next((t for t in self.all() if t.host == host and t.default), None)

    def get(self, host: str) -> str | None:
        """The host's default token."""
        found = self.default(host)
        return found.token if found else None

    def default_account(self, host: str) -> str | None:
        """The login of this machine that is the host's default, instead of a token."""
        with self._lock:
            return self._read_accounts().get(host.lower())

    def hosts(self) -> set[str]:
        with self._lock:
            return {t.host for t in self._read()} | set(self._read_accounts())

    # ------------------------------------------------------------------ writing

    def add(self, host: str, label: str, token: str, default: bool | None = None) -> StoredToken:
        """A new token; the first one of a host without a default account becomes its default
        unless ``default`` is false."""
        entry = StoredToken(
            id=secrets.token_hex(5),
            label=check_label(label),
            host=check_host(host),
            token=check_token(token),
        )
        with self._lock:
            tokens = self._read()
            first = not any(t.host == entry.host for t in tokens)
            first = first and entry.host not in self._read_accounts()
            entry.default = first if default is None else default
            if entry.default:
                for t in tokens:
                    if t.host == entry.host:
                        t.default = False
            tokens.append(entry)
            self._write(tokens)
        return entry

    def update(
        self,
        token_id: str,
        *,
        label: str | None = None,
        token: str | None = None,
        default: bool | None = None,
    ) -> StoredToken:
        with self._lock:
            tokens = self._read()
            entry = next((t for t in tokens if t.id == token_id), None)
            if entry is None:
                raise KeyError(token_id)
            if label is not None:
                entry.label = check_label(label)
            if token is not None:
                entry.token, entry.login = check_token(token), ""
            if default is not None:
                if default:
                    for t in tokens:
                        if t.host == entry.host:
                            t.default = False
                entry.default = default
            self._write(tokens)
        return entry

    def set_default(
        self, host: str, *, token_id: str | None = None, account: str | None = None
    ) -> None:
        """Make a stored token or an account of this machine the host's default; with neither,
        the host has none and takes what the machine has."""
        host = check_host(host)
        with self._lock:
            tokens = self._read()
            if token_id and not any(t.id == token_id and t.host == host for t in tokens):
                raise KeyError(token_id)
            for t in tokens:
                if t.host == host:
                    t.default = t.id == token_id
            accounts = {h: a for h, a in self._read_accounts().items() if h != host}
            if account and not token_id:
                accounts[host] = account
            self._write(tokens, accounts)

    def remember_login(self, asked: StoredToken, login: str) -> None:
        """Keep the account the forge named for ``asked``, unless the token changed meanwhile."""
        with self._lock:
            tokens = self._read()
            entry = next((t for t in tokens if t.id == asked.id), None)
            if entry is not None and entry.token == asked.token and entry.login != login:
                entry.login = login
                self._write(tokens)

    def remove(self, token_id: str) -> StoredToken | None:
        with self._lock:
            tokens = self._read()
            entry = next((t for t in tokens if t.id == token_id), None)
            if entry is not None:
                self._write([t for t in tokens if t.id != token_id])
        return entry

    def set(self, host: str, token: str | None) -> None:
        """The older API (one token per host): set or remove the host's default token."""
        host = check_host(host)
        current = self.default(host)
        if not (token or "").strip():
            if current is not None:
                self.remove(current.id)
            return
        if current is not None:
            self.update(current.id, token=token)
        else:
            self.add(host, host, token or "", default=True)


_store: TokenStore | None = None


def use(store: TokenStore | None) -> None:
    """The store the forges read (set when the dashboard starts; None: none)."""
    global _store
    _store = store


def store() -> TokenStore | None:
    return _store


def stored(host: str, token_id: str | None = None) -> str | None:
    """The token for ``host``: the one with ``token_id`` (none when it is for another host or
    gone), else the host's default."""
    if _store is None:
        return None
    if token_id:
        found = _store.by_id(token_id)
        if found is None or found.host != host.lower():
            return None
        return found.token
    return _store.get(host)
