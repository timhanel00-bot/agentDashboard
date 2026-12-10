"""computeMCP clients the dashboard enrolled for its agents (PLAN.md 7.2).

One client per (agent, target): ``agentdash-<agent id>-<target>``, allowed exactly that one
target. Ticking a target enrolls it, unticking revokes it, so the gateway's ACL is always what
the checkboxes show. The gateway hands a token out once; the dashboard keeps it in
``compute-clients.json`` (mode 0600) and passes it only to that agent's MCP server.

The gateway has no API to delete a client. ``revoke`` removes exactly the ``[clients.<id>]``
block that the gateway's own enrollment appended to ``config.toml`` and the matching line in
``tokens.toml``, then the caller reloads the gateway. It touches nothing but blocks whose id
carries the dashboard's prefix.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path

PREFIX = "agentdash-"
_ID_OK = re.compile(r"[^A-Za-z0-9_.-]")


@dataclass
class ClientRecord:
    client_id: str
    agent: str
    target: str
    token: str


def client_id(agent_id: str, target: str) -> str:
    """A fresh id for the agent's client on ``target`` (a gateway client id: at most 64 chars
    of ``[A-Za-z0-9_.-]``). The random tail keeps a revoked id from ever being reused."""
    base = _ID_OK.sub("-", f"{PREFIX}{agent_id}-{target}")[:54]
    return f"{base}-{secrets.token_hex(4)}"


class ClientStore:
    """``{client_id: record}`` persisted as JSON with mode 0600."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _load(self) -> dict[str, ClientRecord]:
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        out: dict[str, ClientRecord] = {}
        for item in raw.values() if isinstance(raw, dict) else []:
            try:
                rec = ClientRecord(**item)
            except TypeError:
                continue
            out[rec.client_id] = rec
        return out

    def _save(self, records: dict[str, ClientRecord]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({k: asdict(v) for k, v in records.items()}, fh, indent=1)
        os.replace(tmp, self.path)

    def get(self, agent_id: str, target: str) -> ClientRecord | None:
        for rec in self._load().values():
            if rec.agent == agent_id and rec.target == target:
                return rec
        return None

    def of_agent(self, agent_id: str) -> list[ClientRecord]:
        return sorted(
            (r for r in self._load().values() if r.agent == agent_id), key=lambda r: r.target
        )

    def of_target(self, target: str) -> list[ClientRecord]:
        return [r for r in self._load().values() if r.target == target]

    def put(self, record: ClientRecord) -> None:
        records = self._load()
        records[record.client_id] = record
        self._save(records)

    def drop(self, client: str) -> None:
        records = self._load()
        if records.pop(client, None) is not None:
            self._save(records)


def revoke(config: Path, tokens: Path, client: str) -> bool:
    """Remove ``client``'s block from ``config`` and its line from ``tokens``. Returns whether
    anything changed. Refuses ids without the dashboard's prefix."""
    if not client.startswith(PREFIX) or _ID_OK.search(client):
        raise ValueError(f"not a dashboard client id: {client!r}")
    changed = _drop_block(config, client)
    changed |= _drop_token(tokens, client)
    return changed


_HEADER = re.compile(r"^\s*\[")


def _drop_block(path: Path, client: str) -> bool:
    try:
        lines = path.read_text().splitlines(keepends=True)
    except OSError:
        return False
    headers = {f"[clients.{client}]", f'[clients."{client}"]'}
    out: list[str] = []
    skipping = False
    changed = False
    for line in lines:
        stripped = line.strip()
        if stripped in headers:
            skipping, changed = True, True
            # Drop the blank line the gateway put before the block.
            if out and not out[-1].strip():
                out.pop()
            continue
        if skipping and _HEADER.match(line):
            skipping = False
        if not skipping:
            out.append(line)
    if changed:
        _write(path, "".join(out))
    return changed


def _drop_token(path: Path, client: str) -> bool:
    try:
        lines = path.read_text().splitlines(keepends=True)
    except OSError:
        return False
    keys = (f"{client} =", f'"{client}" =')
    out = [line for line in lines if not line.strip().startswith(keys)]
    if len(out) == len(lines):
        return False
    _write(path, "".join(out), mode=0o600)
    return True


def _write(path: Path, text: str, mode: int | None = None) -> None:
    tmp = path.with_name(path.name + ".agentdash.tmp")
    tmp.write_text(text)
    os.chmod(tmp, mode if mode is not None else path.stat().st_mode & 0o777)
    os.replace(tmp, path)
