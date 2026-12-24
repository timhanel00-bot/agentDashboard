"""A machine's job kinds: computeMCP's named queues, and how they are written.

A job kind is ``[targets.<machine>.queues.<name>]`` with its ``limits``, ``node`` and
``allocation`` tables: one partition, the size a job starts with and the most it may ask for.
Which of the machine's units run it is part of the same table: every unit is an environment of
the queue (``default`` is the machine's own container), and computeMCP refuses a queue without
one, so a kind is always placed somewhere. What a task may submit is granted to its client in
``config.toml`` (``access``).

``plan`` gives the tables to set, ``slurm.write`` and ``HostSetup.set_job_kinds`` write them.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from agent_dashboard.bridge import slurm
from agent_dashboard.bridge.gateway import DEFAULT_ENVIRONMENT, _table
from agent_dashboard.bridge.models import JobKind, JobKindsUpdate

PROPORTIONAL = ("gpu-proportional", "cpu-proportional")
QUEUE_KEYS = {
    "partition",
    "account",
    "use-site-account",
    "qos",
    "use-site-qos",
    "default-time",
    "default-environment",
    "environments",
}
_UNITS = {"": 1, "M": 1, "G": 1024, "T": 1024 * 1024}
_MEMORY = re.compile(r"^(\d+)\s*([MGT]?)(?:i?B)?$", re.IGNORECASE)


class JobKindError(slurm.SlurmEditError):
    """The job kinds cannot be read or written safely; the message says what to do."""


def mib(value: Any) -> int:
    """computeMCP's whole-MiB quantity (``64000M``, ``64G`` or a number of MiB)."""
    found = _MEMORY.match(str(value).strip()) if not isinstance(value, bool) else None
    if not found:
        raise JobKindError(f"'{value}' is not a memory size the dashboard can show")
    return int(found[1]) * _UNITS[found[2].upper()]


def unit_of(machine: str, environment: str) -> str:
    return machine if environment == DEFAULT_ENVIRONMENT else f"{machine}.{environment}"


def environment_of(machine: str, unit: str) -> str:
    return DEFAULT_ENVIRONMENT if unit == machine else unit[len(machine) + 1 :]


# ---------------------------------------------------------------------- reading


def read(machine: str, raw: dict[str, Any], limits: dict[str, int]) -> list[JobKind]:
    """The job kinds of a machine's raw target table. ``limits``: kind -> private jobs per task.
    Raises ``JobKindError`` for values the dashboard cannot show (and therefore must not write
    back)."""
    out = []
    for name, queue in _table(raw, "queues").items():
        if not isinstance(queue, dict):
            raise JobKindError(f"the job kind '{name}' is not a table")
        if slurm.is_stub(queue):
            continue
        node = _table(queue, "node") or _table(raw, "node")
        most = _table(queue, "limits")
        environments = list(_table(queue, "environments"))
        default = str(queue.get("default-environment") or next(iter(environments), ""))
        try:
            out.append(
                JobKind(
                    name=name,
                    partition=queue.get("partition"),
                    account=str(queue.get("account") or ""),
                    qos=str(queue.get("qos") or ""),
                    node_cpus=node.get("cpus"),
                    node_gpus=node.get("gpus") or 0,
                    node_memory_mib=mib(node.get("memory")),
                    start_time=str(queue.get("default-time")),
                    max_cpus=most.get("cpus-per-node", node.get("cpus")),
                    max_gpus=most.get("gpus-per-node", node.get("gpus") or 0),
                    max_memory_mib=mib(most.get("mem-per-node", node.get("memory"))),
                    max_time=str(most.get("time")),
                    units=[unit_of(machine, e) for e in environments],
                    default_unit=unit_of(machine, default) if default else "",
                    job_limit=limits.get(name),
                )
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise JobKindError(
                f"the job kind '{name}' uses values the dashboard cannot show: {exc}"
            ) from exc
    return out


def max_jobs(merged: dict[str, Any], pool: str) -> int:
    value = _table(_table(merged, "resource_pools"), pool).get("max-active-jobs")
    ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
    return value if ok else slurm.MAX_JOBS


# ---------------------------------------------------------------------- writing


def plan(
    machine: str, file: dict[str, Any], merged: dict[str, Any], update: JobKindsUpdate
) -> slurm.Plan:
    """The tables to set for ``update``. ``file`` is the machine's own file, ``merged`` the whole
    configuration."""
    raw = file["targets"][machine]
    queues = _table(raw, "queues")
    names = {k.name for k in update.kinds}
    path = ("targets", machine, "queues")
    out = slurm.head(machine, raw, update.default, update.shared)
    for stage in slurm.STAGES:
        # A kind takes the machine's sbatch and srun options, and both tables must exist.
        if not _table(_table(raw, "slurm"), stage):
            default = dict(slurm.STAGE_DEFAULT)
            out.append((("targets", machine, "slurm", stage), default, set(default)))
    for kind in update.kinds:
        out += _kind(machine, _table(queues, kind.name), kind)
    for name, queue in queues.items():
        # A partition name somebody wrote by hand to look at it is not a job kind.
        if name not in names and (name == slurm.STUB or not slurm.is_stub(queue)):
            out += slurm.removal((*path, name), queue)
    if not update.kinds:
        out += slurm.stub(machine)
    sizes = [(k.node_cpus, k.node_gpus, k.node_memory_mib) for k in update.kinds] or [(1, 0, 1)]
    node = (max(s[0] for s in sizes), max(s[1] for s in sizes), max(s[2] for s in sizes))
    return out + slurm.pool(machine, raw, file, merged, update.max_jobs, node)


def _kind(machine: str, old: dict[str, Any], kind: JobKind) -> slurm.Plan:
    path = ("targets", machine, "queues", kind.name)
    known = _table(old, "environments")
    environments = [environment_of(machine, u) for u in kind.units]
    values: dict[str, Any] = {"partition": kind.partition}
    values |= {"account": kind.account} if kind.account else {"use-site-account": True}
    values |= {"qos": kind.qos} if kind.qos else {"use-site-qos": True}
    values |= {
        "default-time": kind.start_time,
        "default-environment": environment_of(machine, kind.default_unit or kind.units[0]),
        # What the file says about an environment here (a pinned key, a size) stays.
        "environments": {e: _table(known, e) for e in environments},
    }
    allocation = _table(old, "allocation")
    mode = allocation.get("single-node")
    if mode in PROPORTIONAL or mode is None:
        mode = PROPORTIONAL[0] if kind.node_gpus else PROPORTIONAL[1]
    limits = {
        "nodes": _table(old, "limits").get("nodes", 1),
        "time": kind.max_time,
        "gpus-per-node": kind.max_gpus,
        "cpus-per-node": kind.max_cpus,
        "mem-per-node": f"{kind.max_memory_mib}M",
    }
    node = {
        "cpus": kind.node_cpus,
        "gpus": kind.node_gpus,
        "memory": f"{kind.node_memory_mib}M",
    }
    split = {"single-node": mode, "max-nodes": allocation.get("max-nodes", 1)}
    return [
        (path, values, set(QUEUE_KEYS)),
        ((*path, "limits"), limits, set(limits)),
        ((*path, "node"), node, set(node)),
        ((*path, "allocation"), split, set(split)),
    ]
