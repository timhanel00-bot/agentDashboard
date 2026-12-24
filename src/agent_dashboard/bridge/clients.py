"""computeMCP clients of the dashboard's agents (PLAN.md 7.2).

One client per (agent, bridge): ``agentdash-<agent id>-<bridge>``, allowed exactly that one
target. The dashboard makes its token as soon as an agent's session may need it and passes it
only to that agent's MCP server; it is kept in ``compute-clients.json`` (mode 0600). The token
alone opens nothing: the gateway refuses it until the bridge is opened.

Opening (``activate``) appends a ``[clients.<id>]`` block with the token's hash to the gateway's
``config.toml``, closing (``revoke``) removes exactly that block again (and the line older
versions had in ``tokens.toml``); the caller reloads the gateway. The token stays the same, so
an agent's running session can use a bridge from the moment it is opened. Nothing but blocks
whose id carries the dashboard's prefix is ever touched.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PREFIX = "agentdash-"
_ID_OK = re.compile(r"[^A-Za-z0-9_.-]")


@dataclass
class ClientRecord:
    client_id: str
    agent: str
    target: str
    token: str
    # The gateway may know this client (set before it is told, cleared after it forgot it).
    active: bool = True


def client_id(agent_id: str, target: str) -> str:
    """A fresh id for the agent's client on ``target`` (a gateway client id: at most 64 chars
    of ``[A-Za-z0-9_.-]``). The random tail keeps two agents' ids apart after shortening."""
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

    def ensure(self, agent_id: str, target: str) -> ClientRecord:
        """The agent's client for ``target``, made (unknown to the gateway) when missing."""
        record = self.get(agent_id, target)
        if record is None:
            token = secrets.token_urlsafe(32)
            record = ClientRecord(client_id(agent_id, target), agent_id, target, token, False)
            self.put(record)
        return record

    def set_active(self, client: str, active: bool) -> None:
        records = self._load()
        if client in records and records[client].active != active:
            records[client].active = active
            self._save(records)

    def all(self) -> list[ClientRecord]:
        return list(self._load().values())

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


def _inline(value: Any) -> str:
    if isinstance(value, dict):
        items = ", ".join(f"{json.dumps(str(k))} = {_inline(v)}" for k, v in value.items())
        return f"{{ {items} }}" if items else "{}"
    if isinstance(value, list):
        return "[" + ", ".join(_inline(v) for v in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def activate(
    config: Path, record: ClientRecord, label: str, access: dict[str, Any] | None = None
) -> bool:
    """Append ``record``'s client to ``config``; False when it is there already. ``access``:
    computeMCP's ``clients.<id>.access`` (none: all of the target the record names). Raises
    ``OSError`` or ``ValueError`` and leaves the file alone when the result would be broken.

    The access tree is one inline table: the client stays one block of lines, which ``revoke``
    and the file editor (``config_files``) take out as a whole."""
    _check_id(record.client_id)
    text = config.read_text()
    if record.client_id in (tomllib.loads(text).get("clients") or {}):
        return False
    digest = hashlib.sha256(record.token.encode()).hexdigest()
    wanted = {record.target: {}} if access is None else access
    lines = [
        f"[clients.{json.dumps(record.client_id)}]",
        f'token_hash = "sha256:{digest}"',
        f"label = {json.dumps(label.replace(chr(127), ' '), ensure_ascii=False)}",
        f"access = {_inline(wanted)}",
    ]
    new = text.rstrip("\n") + "\n\n" + "\n".join(lines) + "\n"
    added = tomllib.loads(new)["clients"][record.client_id]
    if added["access"] != wanted:
        raise ValueError(f"{config} could not be edited safely")
    _write(config, new)
    return True


def set_access(config: Path, changes: dict[str, dict[str, Any]]) -> str | None:
    """Set the access tree of the dashboard's clients in ``config``: ``{client: access}``.
    Clients the file does not have are skipped. Returns the old text when the file changed, else
    None. Raises ``ValueError`` and leaves the file alone when the result would be anything
    else."""
    text = config.read_text()
    before = tomllib.loads(text)
    expected = copy.deepcopy(before)
    lines = text.splitlines()
    for client, tree in changes.items():
        _check_id(client)
        if client not in (before.get("clients") or {}):
            continue
        headers = {f"[clients.{client}]", f'[clients."{client}"]'}
        start = next((i for i, line in enumerate(lines) if line.strip() in headers), None)
        if start is None:
            raise ValueError(f"{client} has no table of its own in {config}")
        end = next((i for i in range(start + 1, len(lines)) if _HEADER.match(lines[i])), len(lines))
        body = [line for line in lines[start + 1 : end] if _name(line) != "access"]
        tail = len(body)
        while tail and not body[tail - 1].strip():
            tail -= 1
        body[tail:tail] = [f"access = {_inline(tree)}"]
        lines[start + 1 : end] = body
        expected["clients"][client]["access"] = copy.deepcopy(tree)
    if expected == before:
        return None
    new = "\n".join(lines) + "\n"
    try:
        safe = tomllib.loads(new) == expected
    except ValueError:
        safe = False
    if not safe:
        raise ValueError(f"{config} could not be edited safely")
    _write(config, new)
    return text


def _name(line: str) -> str:
    return line.split("=", 1)[0].strip()


def restore(config: Path, text: str) -> None:
    """Put back the text ``set_access`` returned."""
    _write(config, text)


def _check_id(client: str) -> None:
    if not client.startswith(PREFIX) or _ID_OK.search(client):
        raise ValueError(f"not a dashboard client id: {client!r}")


def revoke(config: Path, tokens: Path, client: str) -> bool:
    """Remove ``client``'s block from ``config`` and its line from ``tokens``. Returns whether
    anything changed. Refuses ids without the dashboard's prefix."""
    _check_id(client)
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
