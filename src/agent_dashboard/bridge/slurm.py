"""A machine's Slurm settings (computeMCP configuration 9 to 13) and how they are written.

The settings live in the machine's own ``systems/<id>.toml`` as the tables ``[node]``,
``[allocation]``, ``[slurm.sbatch]``, ``[slurm.srun]`` with their mappings, and two keys of
``[bundle]``. ``write`` changes exactly these in the file's lines: a key that is set again keeps
its line, comments and keys the dashboard does not manage stay, a table that becomes empty goes,
a new one is placed before the machine's environments. ``HostSetup.set_slurm`` writes the result
only when it parses to the old content with exactly this change.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from pydantic import ValidationError

from agent_dashboard.bridge.models import (
    SlurmAllocation,
    SlurmBundle,
    SlurmNode,
    SlurmOption,
    SlurmSettings,
    SlurmStage,
    SlurmStart,
)

STAGES = ("sbatch", "srun")
# Keys of [allocation] and [bundle] the dashboard sets; the others stay as written.
ALLOCATION_KEYS = {
    "single_node": "single-node",
    "multi_node": "multi-node",
    "max_nodes": "max-nodes",
    "default_cpus": "default-cpus",
}
BUNDLE_KEYS = ("deploy-dir", "provision-env")

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


class SlurmEditError(ValueError):
    """The settings cannot be read or written safely; the message says what to do."""


def key(name: str) -> str:
    return name if _BARE.match(name) else json.dumps(name)


def value_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(value_text(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


# ---------------------------------------------------------------------- reading


def read(raw: dict[str, Any], job_limit: int) -> SlurmSettings:
    """The settings of a machine's raw target table. Raises ``SlurmEditError`` for values the
    dashboard cannot show (and therefore must not write back)."""
    slurm = raw.get("slurm") if isinstance(raw.get("slurm"), dict) else {}
    node = raw.get("node") if isinstance(raw.get("node"), dict) else {}
    alloc = raw.get("allocation") if isinstance(raw.get("allocation"), dict) else {}
    bundle = raw.get("bundle") if isinstance(raw.get("bundle"), dict) else {}
    try:
        stages = {stage: _read_stage(slurm, stage) for stage in STAGES}
        memory = node.get("memory")
        return SlurmSettings(
            jobs=bool(slurm) and bool(bundle),
            node=SlurmNode(
                cpus=node.get("cpus"),
                gpus=node.get("gpus"),
                memory=str(memory) if memory is not None else "",
            ),
            allocation=SlurmAllocation(**{f: alloc.get(k) for f, k in ALLOCATION_KEYS.items()}),
            sbatch=stages["sbatch"],
            srun=stages["srun"],
            bundle=SlurmBundle(
                deploy_dir=str(bundle.get("deploy-dir") or ""),
                provision_env=list(bundle.get("provision-env") or []),
            ),
            job_limit=job_limit,
        )
    except (ValidationError, TypeError, AttributeError) as exc:
        raise SlurmEditError(
            f"the Slurm settings use values the dashboard cannot show: {exc}"
        ) from exc


def _read_stage(slurm: dict[str, Any], stage: str) -> SlurmStage:
    table = slurm.get(stage) or {}
    mapping = {**(table.get("mapping") or {}), **(slurm.get(f"{stage}-map") or {})}
    options = [
        SlurmOption(key=k, value=v) for k, v in table.items() if k not in ("account", "mapping")
    ]
    return SlurmStage(account=str(table.get("account") or ""), options=options, mapping=mapping)


def start(begin: SlurmStart) -> SlurmSettings:
    """A new cluster's settings: its site options and one task per node, the rest default."""
    options = [
        SlurmOption(key=k, value=v)
        for k, v in (("partition", begin.partition), ("time", begin.time))
        if v
    ]
    options.append(SlurmOption(key="ntasks-per-node", value=1))
    return SlurmSettings(jobs=True, sbatch=SlurmStage(account=begin.account, options=options))


# ---------------------------------------------------------------------- writing


def tables(raw: dict[str, Any], settings: SlurmSettings) -> list[tuple[tuple[str, ...], dict, set]]:
    """Every table to set: (path below the target, the keys to set, the keys it manages). A
    managed key that is not set is removed; a table that ends up empty goes."""
    node = settings.node
    out: list[tuple[tuple[str, ...], dict, set]] = [
        (
            ("node",),
            _present({"cpus": node.cpus, "gpus": node.gpus, "memory": _memory(node.memory)}),
            {"cpus", "gpus", "memory"},
        ),
        (
            ("allocation",),
            _present({k: getattr(settings.allocation, f) for f, k in ALLOCATION_KEYS.items()}),
            set(ALLOCATION_KEYS.values()),
        ),
    ]
    slurm = raw.get("slurm") if isinstance(raw.get("slurm"), dict) else {}
    for stage in STAGES:
        old = slurm.get(stage) if isinstance(slurm.get(stage), dict) else {}
        conf: SlurmStage = getattr(settings, stage)
        options = {o.key: o.value for o in conf.options} if settings.jobs else {}
        if settings.jobs and conf.account:
            options = {"account": conf.account, **options}
        out.append(((("slurm", stage)), options, {*old} - {"mapping"} | {*options}))
        mapping = dict(conf.mapping) if settings.jobs else {}
        # The legacy spelling stays where a file uses it; the other one is emptied.
        legacy = f"{stage}-map" in slurm
        place, other = (f"{stage}-map",), ("mapping",)
        if not legacy:
            place, other = other, place
        for path, values in ((place, mapping), (other, {})):
            full = ("slurm", stage, *path) if path == ("mapping",) else ("slurm", *path)
            out.append((full, values, set(MAPPING_KEYS) | set(_old(raw, full))))
    bundle = settings.bundle
    out.append(
        (
            ("bundle",),
            _present({"deploy-dir": bundle.deploy_dir, "provision-env": bundle.provision_env}),
            set(BUNDLE_KEYS),
        )
    )
    return out


MAPPING_KEYS = ("nodes", "gpus-per-node", "cpus-per-node", "memory-per-node", "exclusive")


def _old(raw: dict[str, Any], path: tuple[str, ...]) -> dict[str, Any]:
    at: Any = raw
    for part in path:
        at = at.get(part) if isinstance(at, dict) else None
    return at if isinstance(at, dict) else {}


def _memory(text: str) -> int | str:
    """A bare number is MiB, written as an integer as computeMCP documents it."""
    return int(text) if text.isdigit() else text


def _present(values: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v not in (None, "", [])}


def expected(before: dict[str, Any], machine: str, plan: list) -> dict[str, Any]:
    """What the file must parse to after ``plan``."""
    result = copy.deepcopy(before)
    target = result["targets"][machine]
    for path, values, managed in plan:
        parent = target
        for part in path[:-1]:
            parent = parent.setdefault(part, {})
        old = parent.get(path[-1]) if isinstance(parent.get(path[-1]), dict) else {}
        new = {k: v for k, v in old.items() if k not in managed} | values
        if new:
            parent[path[-1]] = new
        else:
            parent.pop(path[-1], None)
    # Tables left empty under [slurm] are not written; an empty [slurm] means no Slurm at all.
    _prune(target, "slurm")
    return result


def _prune(parent: dict[str, Any], name: str) -> None:
    table = parent.get(name)
    if not isinstance(table, dict):
        return
    for child in list(table):
        _prune(table, child)
    if not table:
        del parent[name]


def header(machine: str, path: tuple[str, ...]) -> str:
    return "[" + ".".join(["targets", key(machine), *(key(p) for p in path)]) + "]"


def write(lines: list[str], machine: str, plan: list, slurm_off: bool) -> list[str]:
    """The file's lines with every table of ``plan`` set."""
    lines = list(lines)
    added: list[list[str]] = []
    for path, values, managed in plan:
        block = _put(lines, header(machine, path), values, managed)
        if block:
            added.append(block)
    if slurm_off:
        _put(lines, header(machine, ("slurm",)), {}, None)
    if not added:
        return lines
    # New tables go before the machine's environments, else at the end.
    envs = header(machine, ("environments",))[:-1] + "."
    at = next((i for i, line in enumerate(lines) if line.strip().startswith(envs)), len(lines))
    while at and not lines[at - 1].strip():
        at -= 1
    new = [line for block in added for line in ["", *block]]
    tail = lines[at:]
    while tail and not tail[0].strip():
        tail = tail[1:]
    return [*lines[:at], *new, *([""] if tail else []), *tail]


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
