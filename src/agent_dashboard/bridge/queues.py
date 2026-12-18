"""A machine's job kinds: computeMCP's named queue profiles, and how they are written.

A job kind is ``[targets.<machine>.slurm.queues.<name>]`` with its ``node`` and ``allocation``
tables: one partition, the size a job starts with and the most it may ask for. Kinds need three
things next to them, which ``plan`` writes as well: the cluster's own name (``cluster-id``), a
budget every job of the machine counts against (``[resource_pools.<name>]``), and the policy
that lets the gateway list the cluster's partitions. The machine's base ``[node]`` becomes the
largest node of its kinds, because no kind may exceed it.

Which environment runs which kind is not written here: computeMCP grants kinds to clients per
unit (``clients.set_grants``), and the dashboard's own client carries the placement.

Everything stands in the machine's own ``systems/<id>.toml``. ``write`` changes the tables in
the file's lines the way ``slurm.write`` does; ``HostSetup.set_job_kinds`` writes the result
only when it parses to the old content with exactly this change.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from pydantic import ValidationError

from agent_dashboard.bridge import slurm
from agent_dashboard.bridge.models import JobKind, JobKindsUpdate

Plan = list[tuple[tuple[str, ...], dict[str, Any], set[str]]]

PROPORTIONAL = ("gpu-proportional", "cpu-proportional")
INSPECT = ["partitions", "jobs", "accounting", "diagnose"]
DISCOVERY = {
    "partitions": ["@all-visible"],
    "fields": ["partition-limits", "node-shapes", "gpu-types"],
}
# The pool's rates per minute, which the dashboard does not show.
RATES = {
    "max-submissions-per-minute": 10,
    "max-inspections-per-minute": 30,
    "max-tests-per-minute": 4,
}
QUEUE_KEYS = {
    "partition",
    "account",
    "use-site-account",
    "qos",
    "use-site-qos",
    "max-nodes",
    "max-gpus-per-node",
    "max-cpus-per-node",
    "max-mem-per-node",
    "max-time",
    "default-time",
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


def _table(parent: Any, name: str) -> dict[str, Any]:
    value = parent.get(name) if isinstance(parent, dict) else None
    return value if isinstance(value, dict) else {}


def pool_name(raw: dict[str, Any], machine: str) -> str:
    return str(_table(raw, "slurm").get("resource-pool") or machine)


def cluster(raw: dict[str, Any]) -> str:
    slurm_table = _table(raw, "slurm")
    for value in (
        raw.get("cluster_id"),
        slurm_table.get("cluster-id"),
        slurm_table.get("cluster_id"),
    ):
        if value:
            return str(value)
    return ""


# ---------------------------------------------------------------------- reading


def read(
    raw: dict[str, Any], placed: dict[str, list[str]], limits: dict[str, int]
) -> list[JobKind]:
    """The job kinds of a machine's raw target table. ``placed``: unit -> the kinds its jobs
    may be of; ``limits``: kind -> private jobs per task. Raises ``JobKindError`` for values the
    dashboard cannot show (and therefore must not write back)."""
    queues = _table(_table(raw, "slurm"), "queues")
    out = []
    for name, queue in queues.items():
        if not isinstance(queue, dict):
            raise JobKindError(f"the job kind '{name}' is not a table")
        node = _table(queue, "node") or _table(raw, "node")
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
                    max_cpus=queue.get("max-cpus-per-node"),
                    max_gpus=queue.get("max-gpus-per-node"),
                    max_memory_mib=mib(queue.get("max-mem-per-node")),
                    max_time=str(queue.get("max-time")),
                    units=[unit for unit, kinds in placed.items() if name in kinds],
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
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 8


def ready(raw: dict[str, Any], merged: dict[str, Any], machine: str) -> bool:
    """The machine has what a first job kind needs: the cluster's name, and the gateway may
    read its partitions. The budget comes with the first kind: without kinds it would make the
    gateway refuse the jobs of a machine whose node size is not written down."""
    return bool(cluster(raw) and _table(_table(raw, "slurm"), "discovery"))


# ---------------------------------------------------------------------- writing


def plan(
    machine: str, file: dict[str, Any], merged: dict[str, Any], update: JobKindsUpdate
) -> Plan:
    """Every table to set, as (path from the file's root, keys to set, keys it manages). A
    managed key that is not set is removed; a table that ends up empty goes. ``file`` is the
    machine's own file, ``merged`` the whole configuration."""
    raw = file["targets"][machine]
    target = ("targets", machine)
    old_slurm = _table(raw, "slurm")
    old_queues = _table(old_slurm, "queues")
    kinds = update.kinds
    out: Plan = []

    if raw.get("cluster_id") and raw["cluster_id"] != update.cluster:
        raise JobKindError(
            f'the cluster\'s name is set as cluster_id = "{raw["cluster_id"]}" at the top of '
            f"{machine}'s table; change it there"
        )
    head: dict[str, Any] = {} if raw.get("cluster_id") else {"cluster-id": update.cluster}
    pool = pool_name(raw, machine)
    if kinds:
        head["resource-pool"] = pool
        head["default-queue"] = update.default
        if update.shared:
            head["shared-queue"] = update.shared
    out.append(
        (
            (*target, "slurm"),
            head,
            {
                "cluster-id",
                "cluster_id",
                "resource-pool",
                "default-queue",
                "shared-queue",
                "shared-create",
            },
        )
    )
    if not _table(old_slurm, "inspect"):
        out.append(((*target, "slurm", "inspect"), {"operations": INSPECT}, {"operations"}))
    if not _table(old_slurm, "discovery"):
        out.append(((*target, "slurm", "discovery"), dict(DISCOVERY), set(DISCOVERY)))

    if kinds:
        gpus = max(k.node_gpus for k in kinds)
        node = {
            "cpus": max(k.node_cpus for k in kinds),
            "memory": f"{max(k.node_memory_mib for k in kinds)}M",
        }
        if gpus:
            node["gpus"] = gpus
        out.append(((*target, "node"), node, {"cpus", "gpus", "memory"}))

    for stage in slurm.STAGES if kinds else ():
        # A kind takes the machine's sbatch and srun options, and both tables must exist.
        if not _table(old_slurm, stage):
            out.append(((*target, "slurm", stage), {"ntasks-per-node": 1}, {"ntasks-per-node"}))

    for kind in kinds:
        old = _table(old_queues, kind.name)
        path = (*target, "slurm", "queues", kind.name)
        values: dict[str, Any] = {"partition": kind.partition}
        values |= {"account": kind.account} if kind.account else {"use-site-account": True}
        values |= {"qos": kind.qos} if kind.qos else {"use-site-qos": True}
        values |= {
            "max-nodes": old.get("max-nodes", 1),
            "max-gpus-per-node": kind.max_gpus,
            "max-cpus-per-node": kind.max_cpus,
            "max-mem-per-node": f"{kind.max_memory_mib}M",
            "max-time": kind.max_time,
            "default-time": kind.start_time,
        }
        out.append((path, values, set(QUEUE_KEYS)))
        out.append(
            (
                (*path, "node"),
                {
                    "cpus": kind.node_cpus,
                    "gpus": kind.node_gpus,
                    "memory": f"{kind.node_memory_mib}M",
                },
                {"cpus", "gpus", "memory"},
            )
        )
        old_alloc = _table(old, "allocation")
        mode = old_alloc.get("single-node")
        if mode in PROPORTIONAL or mode is None:
            mode = PROPORTIONAL[0] if kind.node_gpus else PROPORTIONAL[1]
        out.append(
            (
                (*path, "allocation"),
                {"single-node": mode, "max-nodes": old_alloc.get("max-nodes", 1)},
                {"single-node", "max-nodes"},
            )
        )
    for name in old_queues:
        if name not in {k.name for k in kinds}:
            out.extend(_removal((*target, "slurm", "queues", name), old_queues[name]))

    if not kinds:
        # Without kinds the machine's jobs are what they were before: no budget either.
        if pool in _table(file, "resource_pools"):
            out.extend(_removal(("resource_pools", pool), file["resource_pools"][pool]))
    elif pool in _table(file, "resource_pools") or pool not in _table(merged, "resource_pools"):
        old_pool = _table(_table(file, "resource_pools"), pool)
        cpus = max(k.node_cpus for k in kinds)
        gpus = max(k.node_gpus for k in kinds)
        memory = max(k.node_memory_mib for k in kinds)
        jobs = update.max_jobs
        totals = {
            "max-active-jobs": jobs,
            "max-total-nodes": jobs,
            "max-total-gpus": jobs * gpus,
            "max-total-cpus": jobs * cpus,
            "max-total-memory": f"{jobs * memory}M",
        }
        rates = {k: old_pool.get(k, v) for k, v in RATES.items()}
        out.append((("resource_pools", pool), totals | rates, {*totals, *rates}))
    return out


def _removal(path: tuple[str, ...], table: Any) -> Plan:
    """Take a table away with everything below it."""
    if not isinstance(table, dict):
        return []
    out: Plan = [(path, {}, {k for k, v in table.items() if not isinstance(v, dict)})]
    for name, value in table.items():
        out.extend(_removal((*path, name), value))
    return out


def expected(before: dict[str, Any], steps: Plan) -> dict[str, Any]:
    """What the file must parse to after ``steps``."""
    result = copy.deepcopy(before)
    for path, values, managed in steps:
        parent = result
        for part in path[:-1]:
            parent = parent.setdefault(part, {})
        old = parent.get(path[-1]) if isinstance(parent.get(path[-1]), dict) else {}
        new = {k: v for k, v in old.items() if k not in managed} | values
        if new:
            parent[path[-1]] = new
        else:
            parent.pop(path[-1], None)
    for path, _, _ in sorted(steps, key=lambda step: -len(step[0])):
        _prune(result, path)
    return result


def _prune(root: dict[str, Any], path: tuple[str, ...]) -> None:
    """Drop the tables of ``path`` that are empty now, innermost first (never a target)."""
    for depth in range(len(path), 2 if path[0] == "targets" else 0, -1):
        parent: Any = root
        for part in path[: depth - 1]:
            parent = parent.get(part) if isinstance(parent, dict) else None
        if isinstance(parent, dict) and parent.get(path[depth - 1]) == {}:
            del parent[path[depth - 1]]


def header(path: tuple[str, ...]) -> str:
    return "[" + ".".join(slurm.key(part) for part in path) + "]"


def write(lines: list[str], machine: str, steps: Plan) -> list[str]:
    """The file's lines with every table of ``steps`` set. New tables of the machine go before
    its environments, a new pool to the end."""
    lines = list(lines)
    mine: list[list[str]] = []
    pools: list[list[str]] = []
    for path, values, managed in steps:
        block = slurm._put(lines, header(path), values, managed)
        if block:
            (mine if path[0] == "targets" else pools).append(block)
    if mine:
        envs = header(("targets", machine, "environments"))[:-1] + "."
        at = next((i for i, line in enumerate(lines) if line.strip().startswith(envs)), len(lines))
        while at and not lines[at - 1].strip():
            at -= 1
        new = [line for block in mine for line in ["", *block]]
        tail = lines[at:]
        while tail and not tail[0].strip():
            tail = tail[1:]
        lines = [*lines[:at], *new, *([""] if tail else []), *tail]
    while lines and not lines[-1].strip():
        lines.pop()
    for block in pools:
        lines += ["", *block]
    return lines
