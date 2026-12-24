"""Bring a gateway configuration of the time before ``config-version = 2`` into that format.

computeMCP refuses the old format and has no converter. The dashboard converts what it and
computeMCP's own setup write, once, as part of updating the gateway (``HostSetup.update``):

- the entry file gets ``config-version = 2``;
- a client's ``targets`` become its ``access``; the operator's client becomes ``admin``;
- a machine that ran its containers in Slurm jobs keeps doing only that, but without a job kind:
  the new format wants the partition and the size of its nodes, which nobody wrote down. Until
  the user picks one, the machine can be logged in to and runs nothing;
- keys the new computeMCP does not know any more go.

``convert`` only returns the new texts. ``save`` keeps every old file next to the new one.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from agent_dashboard.bridge import slurm, ssh_config
from agent_dashboard.bridge.gateway import GatewayFiles, _load_merged, _table

BACKUP = ".before-v2"
# Client keys of the old format; ``access`` replaces them.
OLD_CLIENT_KEYS = (
    "targets",
    "job_limits",
    "allowed_queues",
    "queue_limits",
    "shared_create",
    "slurm_discovery",
)
# computeMCP's own default, which a configured first wait must not exceed.
BACKOFF_MAX = 60.0


def needed(files: GatewayFiles) -> bool:
    return tomllib.loads(files.config.read_text()).get("config-version") != 2


def without_path(files: GatewayFiles) -> list[str]:
    """The machines with Slurm jobs whose storage folder is not a full path yet."""
    if not needed(files):
        return []
    return [
        name
        for name, raw in _table(_load_merged(files.config), "targets").items()
        if _ran_jobs(raw) and not _storage(raw).startswith("/")
    ]


def _ran_jobs(raw: Any) -> bool:
    """A machine whose containers ran in Slurm jobs in the old format."""
    return (
        isinstance(raw, dict)
        and bool(raw.get("slurm"))
        and "queues" not in raw
        and isinstance(raw.get("bundle"), dict)
        and isinstance(raw.get("container"), dict)
    )


def _storage(raw: dict[str, Any]) -> str:
    return str(_table(raw, "container").get("storage-root") or "")


def convert(files: GatewayFiles, homes: dict[str, str]) -> dict[Path, str]:
    """``{file: new text}`` for every file that changes; empty when the configuration has the
    new format. ``homes``: the home directory on the machines of ``without_path``. Raises
    ``ValueError`` for what cannot be converted safely."""
    if not needed(files):
        return {}
    merged, operator = _load_merged(files.config), files.operator_client()
    units = set(files.targets())
    for name, table in _table(merged, "targets").items():
        units |= {f"{name}.{env}" for env in _table(table, "environments")}
    out: dict[Path, str] = {}
    for path in _files(files.config):
        text = path.read_text()
        before = tomllib.loads(text)
        new = "\n".join(_clients(text.splitlines(), before, units, operator))
        for name, raw in _table(before, "targets").items():
            new = _target(new, name, merged, homes.get(name, ""))
            if tomllib.loads(new)["targets"][name].get("ssh_targets") != raw.get("ssh_targets"):
                raise ValueError(f"{path}: [targets.{name}] cannot be edited safely")
        if path == files.config.resolve():
            new = "config-version = 2\n" + new
        new = new.rstrip("\n") + "\n"
        tomllib.loads(new)
        if new != text:
            out[path] = new
    return out


def save(files: GatewayFiles, changed: dict[Path, str]) -> None:
    """Write the texts of ``convert``; the old files stay as ``<name>.before-v2``."""
    for path in changed:
        backup = path.with_name(path.name + BACKUP)
        if not backup.exists():
            ssh_config._write(backup, path.read_text(), path.stat().st_mode & 0o777)
    for path, text in changed.items():
        ssh_config._write(path, text, path.stat().st_mode & 0o777)


def _files(path: Path, seen: list[Path] | None = None) -> list[Path]:
    """The entry file and everything it includes."""
    seen = [] if seen is None else seen
    path = path.expanduser().resolve()
    if path in seen:
        return seen
    seen.append(path)
    for entry in tomllib.loads(path.read_text()).get("include") or []:
        child = Path(str(entry)).expanduser()
        child = child if child.is_absolute() else path.parent / child
        for c in sorted(child.parent.glob(child.name)) if "*" in child.name else [child]:
            _files(c, seen)
    return seen


def _clients(lines: list[str], before: dict[str, Any], units: set[str], operator: str) -> list[str]:
    lines = list(lines)
    for client, table in _table(before, "clients").items():
        if not isinstance(table, dict) or "access" in table:
            continue
        targets = [str(t) for t in table.get("targets") or []]
        values: dict[str, Any] = {}
        if client == operator or (client == "admin" and "*" in targets):
            values = {"admin": True, "access": {}}
        else:
            names = sorted(units) if "*" in targets else targets
            limits = _table(table, "job_limits")
            values = {"access": {t: _limit(limits.get(t)) for t in names if t in units}}
        path = ("clients", client)
        for key in OLD_CLIENT_KEYS:
            slurm._drop_tables(lines, (*path, key))
        heads = {f"[clients.{client}]", f'[clients."{client}"]'}
        at = next((i for i, line in enumerate(lines) if line.strip() in heads), None)
        if at is None:
            raise ValueError(f"the client {client} has no table of its own")
        slurm._put(lines, lines[at].strip(), values, {*OLD_CLIENT_KEYS, *values})
    return lines


def _limit(value: Any) -> dict[str, int]:
    return {"max-jobs": value} if isinstance(value, int) and not isinstance(value, bool) else {}


def _target(text: str, name: str, merged: dict[str, Any], home: str) -> str:
    """One target's tables in the new format."""
    before = tomllib.loads(text)
    raw = before["targets"][name]
    path = ("targets", name)
    steps: slurm.Plan = []
    first = raw.get("connect_backoff_initial")
    if isinstance(first, int | float) and first > raw.get("connect_backoff_max", BACKOFF_MAX):
        steps.append((path, {"connect_backoff_max": first}, {"connect_backoff_max"}))
    # A flag list one fork of computeMCP had for a while.
    steps.append(((*path, "container"), {}, {"docker-args"}))
    for env, table in _table(raw, "environments").items():
        left = {} if set(table) != {"docker-args"} else {"gpus": []}
        steps.append(((*path, "environments", env), left, {"docker-args"}))
    old = [k for k in ("node", "allocation", "slurm") if isinstance(raw.get(k), dict)]
    if _ran_jobs(raw):
        for key in old:
            steps += slurm.removal((*path, key), raw[key])
        lines = slurm.write(text.splitlines(), name, steps)
        file = tomllib.loads("\n".join(lines))
        settings = slurm.read(file["targets"][name], 1).model_copy(update={"jobs": True})
        settings.storage = _full(name, settings.storage, home)
        steps = slurm.plan(name, file, merged, settings)
        return "\n".join(slurm.write(lines, name, steps))
    if "queues" not in raw:
        for key in old:
            steps += slurm.removal((*path, key), raw[key])
    return "\n".join(slurm.write(text.splitlines(), name, steps))


def _full(machine: str, storage: str, home: str) -> str:
    if storage.startswith("/") or not storage:
        return storage
    if not home:
        raise ValueError(
            f"{machine} runs Slurm jobs and needs the full path of its storage folder instead of "
            f"'{storage}'; the machine could not be asked for it, so change storage-root in its "
            "file first"
        )
    return home + storage.removeprefix("$HOME").removeprefix("~")
