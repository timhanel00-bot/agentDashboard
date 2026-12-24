"""A machine's Slurm settings and how its tables are written (computeMCP configuration v2).

A Slurm machine is a target with ``queues``: its containers run in Slurm jobs only. What the
settings page sets are the options every job gets (``[slurm.sbatch]``, ``[slurm.srun]`` with
their mappings), where the gateway keeps its files and the setup lines; the jobs' sizes are the
job kinds (``queues``). Turning Slurm on without a job kind writes a placeholder queue
(``STUB``): the machine can be logged in to, and nothing can run on it by accident.

Everything stands in the machine's own ``systems/<id>.toml``. ``write`` changes exactly the
tables of a ``Plan`` in the file's lines: a key that is set again keeps its line, comments and
keys the dashboard does not manage stay, a table that becomes empty goes, a new one is placed
before the machine's environments. ``HostSetup`` writes the result only when it parses to the
old content with exactly this change.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from pydantic import ValidationError

from agent_dashboard.bridge.gateway import DEFAULT_ENVIRONMENT, _table
from agent_dashboard.bridge.models import SlurmBundle, SlurmOption, SlurmSettings, SlurmStage

# (path from the file's root, keys to set, keys it manages). A managed key that is not set is
# removed; a table that ends up empty goes.
Plan = list[tuple[tuple[str, ...], dict[str, Any], set[str]]]

STAGES = ("sbatch", "srun")
# computeMCP needs both stage tables, and one task per node is what its helper expects.
STAGE_DEFAULT = {"ntasks-per-node": 1}
# Keys of [bundle] the dashboard sets; the others stay as written.
BUNDLE_KEYS = ("deploy-dir", "provision-env")
# The queue of a Slurm machine without job kinds: computeMCP submits nothing to a queue that is
# only a partition name, and a Slurm target must have one.
STUB = "no-kind-yet"
# What an environment of a Slurm machine may set; the rest belongs to containers that stay up.
RECIPE_KEYS = {
    "image",
    "gpus",
    "sandbox",
    "build-location",
    "architecture",
    "container_user",
    "root_mode",
    "clean-image",
    "image-digest",
    "build-revision",
}
# The budget all jobs of a machine count against. The rates per minute are not shown.
RATES = {
    "max-submissions-per-minute": 10,
    "max-inspections-per-minute": 30,
    "max-tests-per-minute": 4,
}
MAX_JOBS = 8
INSPECT = ["partitions", "jobs", "accounting", "diagnose"]

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


class SlurmEditError(ValueError):
    """The settings cannot be read or written safely; the message says what to do."""


def key(name: str) -> str:
    return name if _BARE.match(name) else json.dumps(name)


def value_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(value_text(v) for v in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(f"{key(str(k))} = {value_text(v)}" for k, v in value.items())
        return f"{{ {items} }}" if items else "{}"
    return json.dumps(str(value), ensure_ascii=False)


# ---------------------------------------------------------------------- reading


def is_stub(queue: Any) -> bool:
    """A queue that is only a partition name: nothing can run in it."""
    return isinstance(queue, dict) and set(queue) <= {"partition", "test"}


def read(raw: dict[str, Any], job_limit: int) -> SlurmSettings:
    """The settings of a machine's raw target table. Raises ``SlurmEditError`` for values the
    dashboard cannot show (and therefore must not write back)."""
    bundle = _table(raw, "bundle")
    try:
        return SlurmSettings(
            jobs=isinstance(raw.get("queues"), dict),
            sbatch=_read_stage(raw, "sbatch"),
            srun=_read_stage(raw, "srun"),
            bundle=SlurmBundle(
                deploy_dir=str(bundle.get("deploy-dir") or ""),
                provision_env=list(bundle.get("provision-env") or []),
            ),
            storage=str(_table(raw, "container").get("storage-root") or ""),
            job_limit=job_limit,
        )
    except (ValidationError, TypeError, AttributeError) as exc:
        raise SlurmEditError(
            f"the Slurm settings use values the dashboard cannot show: {exc}"
        ) from exc


def _read_stage(raw: dict[str, Any], stage: str) -> SlurmStage:
    table = _table(_table(raw, "slurm"), stage)
    options = [SlurmOption(key=k, value=v) for k, v in table.items() if k != "mapping"]
    return SlurmStage(options=options, mapping=table.get("mapping") or {})


# ---------------------------------------------------------------------- planning


def plan(
    machine: str, file: dict[str, Any], merged: dict[str, Any], settings: SlurmSettings
) -> Plan:
    """The tables to set for ``settings``. ``file`` is the machine's own file, ``merged`` the
    whole configuration. Raises ``SlurmEditError`` for a machine that cannot run Slurm jobs."""
    raw = file["targets"][machine]
    target = ("targets", machine)
    bundle = settings.bundle
    out: Plan = [
        (
            (*target, "bundle"),
            _present({"deploy-dir": bundle.deploy_dir, "provision-env": bundle.provision_env}),
            set(BUNDLE_KEYS),
        )
    ]
    if settings.storage:
        out.append(((*target, "container"), {"storage-root": settings.storage}, {"storage-root"}))
    if not settings.jobs:
        for name in ("queues", "slurm", "node", "allocation"):
            out.extend(removal((*target, name), raw.get(name)))
        return out + _without_pool(raw, file, machine)
    slurm = _table(raw, "slurm")
    for stage in STAGES:
        old = _table(slurm, stage)
        conf: SlurmStage = getattr(settings, stage)
        options = {o.key: o.value for o in conf.options} or dict(STAGE_DEFAULT)
        out.append(((*target, "slurm", stage), options, {*old} - {"mapping"} | {*options}))
        mapping = dict(conf.mapping)
        out.append(
            (
                (*target, "slurm", stage, "mapping"),
                mapping,
                {*_table(old, "mapping"), *mapping},
            )
        )
    if not isinstance(raw.get("queues"), dict):
        out += _turn_on(machine, raw, file, merged)
    return out


def _turn_on(
    machine: str, raw: dict[str, Any], file: dict[str, Any], merged: dict[str, Any]
) -> Plan:
    """What a machine needs to be a Slurm machine before it has a job kind."""
    target = ("targets", machine)
    environments = _table(raw, "environments")
    if DEFAULT_ENVIRONMENT in environments:
        raise SlurmEditError(
            f"the environment '{DEFAULT_ENVIRONMENT}' has the name jobs use for the machine's own "
            "container; remove it or give it another name first"
        )
    out: Plan = [
        # What was written for the old configuration format does not hold for the new queues.
        *removal((*target, "node"), raw.get("node")),
        *removal((*target, "allocation"), raw.get("allocation")),
        ((*target, "container"), {}, {"cpus", "memory"}),
    ]
    for slug, table in environments.items():
        gone = set(table) - RECIPE_KEYS
        if gone:
            left = {k: v for k, v in table.items() if k not in gone}
            image = _table(raw, "container").get("image")
            out.append(
                (
                    (*target, "environments", slug),
                    {} if left or not image else {"image": image},
                    gone,
                )
            )
    return [*out, *head(machine, raw), *pool(machine, raw, file, merged, MAX_JOBS), *stub(machine)]


def head(machine: str, raw: dict[str, Any], default: str = "", shared: str = "") -> Plan:
    """``[slurm]``: the budget, the queue of a job that names none and the shared job's."""
    path = ("targets", machine, "slurm")
    values = {"resource-pool": pool_name(raw, machine)}
    if default:
        values["default-queue"] = default
    if shared:
        values["shared-queue"] = shared
    out: Plan = [(path, values, {"resource-pool", "default-queue", "shared-queue"})]
    if not _table(_table(raw, "slurm"), "inspect"):
        out.append(((*path, "inspect"), {"operations": INSPECT}, {"operations"}))
    return out


def stub(machine: str) -> Plan:
    return [(("targets", machine, "queues", STUB), {"partition": "none"}, {"partition"})]


def pool_name(raw: dict[str, Any], machine: str) -> str:
    return str(_table(raw, "slurm").get("resource-pool") or machine)


def pool(
    machine: str,
    raw: dict[str, Any],
    file: dict[str, Any],
    merged: dict[str, Any],
    jobs: int,
    node: tuple[int, int, int] = (1, 0, 1),
) -> Plan:
    """The budget for ``jobs`` jobs of at most ``node`` (CPUs, GPUs, MiB) each. One that another
    file of the configuration defines is left alone."""
    name = pool_name(raw, machine)
    own = _table(file, "resource_pools")
    if name not in own and name in _table(merged, "resource_pools"):
        return []
    cpus, gpus, memory = node
    totals = {
        "max-active-jobs": jobs,
        "max-total-nodes": jobs,
        "max-total-gpus": jobs * gpus,
        "max-total-cpus": jobs * cpus,
        "max-total-memory": f"{jobs * memory}M",
    }
    rates = {k: _table(own, name).get(k, v) for k, v in RATES.items()}
    return [(("resource_pools", name), totals | rates, {*totals, *rates})]


def _without_pool(raw: dict[str, Any], file: dict[str, Any], machine: str) -> Plan:
    name = pool_name(raw, machine)
    return removal(("resource_pools", name), _table(file, "resource_pools").get(name))


def removal(path: tuple[str, ...], table: Any) -> Plan:
    """Take a table away with everything below it."""
    if not isinstance(table, dict):
        return []
    out: Plan = [(path, {}, set(table))]
    for name, value in table.items():
        out.extend(removal((*path, name), value))
    return out


def _present(values: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v not in (None, "", [])}


# ---------------------------------------------------------------------- writing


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
    return "[" + ".".join(key(part) for part in path) + "]"


def write(lines: list[str], machine: str, steps: Plan) -> list[str]:
    """The file's lines with every table of ``steps`` set. New tables of the machine go before
    its environments, a new budget to the end."""
    lines = list(lines)
    mine: list[list[str]] = []
    pools: list[list[str]] = []
    for path, values, managed in steps:
        for name, value in values.items():
            if isinstance(value, dict):
                # Written inline from now on: what stood in tables of its own goes.
                _drop_tables(lines, (*path, name))
        block = _put(lines, header(path), values, managed)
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


def _drop_tables(lines: list[str], path: tuple[str, ...]) -> None:
    """Take the table ``path`` and every table below it out of ``lines``."""
    whole, below = header(path), header(path)[:-1] + "."
    out, skipping = [], False
    for line in lines:
        text = line.strip()
        if text.startswith("["):
            skipping = text == whole or text.startswith(below)
            if skipping:
                while out and not out[-1].strip():
                    out.pop()
                out.append("")
        if not skipping:
            out.append(line)
    lines[:] = out


def _line_key(line: str) -> str | None:
    text = line.strip()
    if not text or text.startswith("#") or text.startswith("[") or "=" not in text:
        return None
    name = text.split("=", 1)[0].strip()
    if name.startswith('"') and name.endswith('"'):
        try:
            name = json.loads(name)
        except ValueError:
            return name
    return name


def _put(lines: list[str], head: str, values: dict, managed: set | None) -> list[str] | None:
    """Set one table in ``lines`` (in place). Returns the lines of a new block when the table
    was not there, None otherwise. ``managed`` None: every key of the block is managed."""
    start = next((i for i, line in enumerate(lines) if line.strip() == head), None)
    if start is None:
        if not values:
            return None
        return [head, *(f"{key(k)} = {value_text(v)}" for k, v in values.items())]
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")),
        len(lines),
    )
    body, done = [], set()
    for line in lines[start + 1 : end]:
        name = _line_key(line)
        if name is None or (managed is not None and name not in managed and name not in values):
            body.append(line)
        elif name in values and name not in done:
            indent = line[: len(line) - len(line.lstrip())]
            body.append(f"{indent}{key(name)} = {value_text(values[name])}")
            done.add(name)
    tail = len(body)
    while tail and not body[tail - 1].strip():
        tail -= 1
    rest = [f"{key(k)} = {value_text(v)}" for k, v in values.items() if k not in done]
    body = [*body[:tail], *rest, *body[tail:]]
    if not any(_line_key(line) for line in body):
        # Nothing left in it: the table goes with its comments and the blank lines before it.
        while start and not lines[start - 1].strip():
            start -= 1
        lines[start:end] = [""] if start and end < len(lines) else []
        return None
    lines[start + 1 : end] = body
    return None
