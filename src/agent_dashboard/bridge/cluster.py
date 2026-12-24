"""Ask a machine's login host about its Slurm cluster: partitions, nodes, who may use them, and
where a folder really is.

computeMCP answers questions about partitions only for queues that are configured already, so it
cannot say what there is to choose from. The dashboard asks itself, the way it looks for
Apptainer (``runtime_search``): one ``ssh`` that never prompts and writes nothing. A machine
whose login needs a one-time code cannot be asked this way; there the partition is typed.

What the host answers is untrusted: a line counts only behind a marker drawn for this run, and
its fields only when they are plain names and numbers.
"""

from __future__ import annotations

import re
import secrets
import shlex
from typing import Any

from agent_dashboard.bridge.gateway import GatewayFiles, TargetConfig
from agent_dashboard.bridge.models import NodeShape, Partition, Partitions
from agent_dashboard.bridge.runtime_search import Run, _no_login, run, ssh_argv
from agent_dashboard.events import now_iso

TIMEOUT_S = 45
MAX_ROWS = 2000

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
_HOME = re.compile(r"(?:/[A-Za-z0-9._+@-]+)+")
_GPU = re.compile(r"gpu(?::([A-Za-z0-9][A-Za-z0-9_.-]*))?:(\d+)")
_LIMIT = re.compile(r"(?:(\d+)-)?(\d+)(?::(\d+))?(?::(\d+))?")

# One line per partition and kind of node: name, up or down, time limit, nodes, their state,
# CPUs, MiB and generic resources of one node; then the partitions' rules and the user's Slurm
# accounts. A login shell, because sites put Slurm on its PATH. The home directory without links:
# computeMCP refuses a storage folder that is reached through one.
_SCRIPT = r"""
M=__MARK__
printf '\n%s home %s\n' "$M" "$(readlink -f -- "$HOME" || printf '%s' "$HOME")"
if ! OUT=$(bash -lc 'sinfo -a -h -e -o "@%R|%a|%l|%D|%T|%c|%m|%G" || exit 1
    me=$(id -un)
    timeout 10 scontrol -o show partition | sed -n "s/^PartitionName=/@@rule /p"
    timeout 10 sacctmgr -nP show assoc user="$me" format=account | sed "s/^/@@account /"
    timeout 10 sacctmgr -nP show user "$me" format=defaultaccount | sed "s/^/@@default /"
    exit 0' </dev/null 2>/dev/null); then
    printf '\n%s failed\n' "$M"
    exit 0
fi
printf '%s\n' "$OUT" | while IFS= read -r L; do
    case $L in
    @@*) printf '%s %s\n' "$M" "${L#@@}" ;;
    @*) printf '%s row %s\n' "$M" "${L#@}" ;;
    esac
done
printf '\n%s done\n' "$M"
"""

NO_SLURM = (
    "`sinfo` does not work on the login host. Type the partition and the size of its nodes by hand."
)


def script(mark: str) -> str:
    return _SCRIPT.replace("__MARK__", mark, 1)


def _path(text: str) -> str:
    """An absolute path a host answered with, "" for anything else."""
    return text if len(text) <= 300 and _HOME.fullmatch(text) and ".." not in text else ""


def _account(rule: str, accounts: list[str], default: str) -> str | None:
    """The Slurm account a job must name to be let into a partition with ``rule`` (one line of
    ``scontrol show partition``): "" when the user's default one is, None when none of theirs is."""
    fields = dict(f.split("=", 1) for f in rule.split() if "=" in f)
    allowed, denied = (
        {
            a.lower()
            for a in fields.get(key, "").split(",")
            if a and a.upper() not in ("ALL", "(NULL)")
        }
        for key in ("AllowAccounts", "DenyAccounts")
    )
    if not accounts or not (allowed or denied):
        return ""
    mine = (
        [a for a in accounts if a in allowed]
        if allowed
        else [a for a in accounts if a not in denied]
    )
    if default in mine:
        return ""
    return mine[0] if mine else None


def _minutes(text: str) -> int | None:
    """Slurm's time limit in minutes; None: no limit (or one that is not a time)."""
    found = _LIMIT.fullmatch(text)
    if not found:
        return None
    days, a, b, c = (int(g) if g else 0 for g in found.groups())
    if found[1]:
        return days * 1440 + a * 60 + b
    return a * 60 + b if found[4] else a


def _gpus(text: str) -> tuple[int, str]:
    """GPUs of one node and their types, from ``gpu:a100:4(S:0-1),tmp:1``."""
    found = _GPU.findall(re.sub(r"\([^)]*\)", "", text))
    kinds = sorted({kind for kind, _ in found if kind})
    return sum(int(count) for _, count in found), ", ".join(kinds)


def _int(text: str) -> int:
    found = re.fullmatch(r"(\d{1,12})\+?", text)
    return int(found[1]) if found else 0


def parse(out: str, mark: str) -> Partitions | None:
    """What the script said; None when it never ran."""
    said = [line[len(mark) + 1 :] for line in out.splitlines() if line.startswith(f"{mark} ")]
    if not said:
        return None
    result, found = Partitions(), {}
    shapes: dict[str, dict[tuple[Any, ...], int]] = {}
    rules: dict[str, str] = {}
    accounts: list[str] = []
    default = ""
    for line in said[:MAX_ROWS]:
        word, _, rest = line.partition(" ")
        if word == "home":
            result.home = _path(rest)
        elif word == "rule":
            name, _, rule = rest.partition(" ")
            rules[name] = rule
        elif word == "account" and _NAME.fullmatch(rest) and rest.lower() not in accounts:
            accounts.append(rest.lower())
        elif word == "default" and _NAME.fullmatch(rest):
            default = rest.lower()
        elif word == "failed":
            result.problem = NO_SLURM
        elif word == "row":
            fields = rest.split("|")
            if len(fields) != 8 or not _NAME.fullmatch(fields[0]):
                continue
            name, up, limit, count, state, cpus, memory, gres = fields
            nodes = _int(count)
            row = found.setdefault(
                name, Partition(name=name, up=up == "up", time_limit=_minutes(limit))
            )
            row.nodes += nodes
            word = re.sub(r"[^a-z].*", "", state.lower())
            if word == "idle":
                row.idle += nodes
            elif word == "mixed":
                row.mixed += nodes
            elif word in ("allocated", "completing"):
                row.allocated += nodes
            shape = (_int(cpus), *_gpus(gres), _int(memory))
            per = shapes.setdefault(name, {})
            per[shape] = per.get(shape, 0) + nodes
    for name, row in found.items():
        row.shapes = [
            NodeShape(cpus=c, gpus=g, gpu_type=t, memory_mib=m, count=n)
            for (c, g, t, m), n in sorted(shapes[name].items(), key=lambda s: -s[1])
            if c and m
        ]
        account = _account(rules.get(name, ""), accounts, default)
        row.account, row.allowed = account or "", account is not None
    result.partitions = [found[name] for name in sorted(found)]
    if not result.partitions and not result.problem:
        result.problem = NO_SLURM
    result.observed = now_iso()
    return result


async def read(files: GatewayFiles, cfg: TargetConfig, run: Run = run) -> Partitions:
    """Ask the machine's login host. A failure is a result with ``problem``."""
    if not cfg.host:
        return Partitions(problem="The machine has no SSH host in its configuration.")
    if cfg.interactive_auth:
        return Partitions(
            problem="The login of this machine needs a one-time code, so the dashboard cannot "
            "look up its partitions. Type the partition and the size of its nodes by hand."
        )
    mark = f"agentdash-{secrets.token_hex(8)}"
    try:
        code, out, err = await run(ssh_argv(files, cfg), script(mark), TIMEOUT_S)
    except (OSError, ValueError) as exc:
        return Partitions(problem=f"The dashboard could not start ssh: {exc}")
    return parse(out, mark) or Partitions(problem=_no_login(code, err, cfg))


async def real_path(files: GatewayFiles, cfg: TargetConfig, path: str, run: Run = run) -> str:
    """``path`` on the machine without links in it (its last parts need not exist); "" when the
    machine cannot be asked."""
    if not cfg.host or cfg.interactive_auth or not _path(path):
        return ""
    mark = f"agentdash-{secrets.token_hex(8)}"
    ask = f"printf '\\n%s path %s\\n' {mark} \"$(readlink -m -- {shlex.quote(path)})\"\n"
    try:
        _, out, _ = await run(ssh_argv(files, cfg), ask, TIMEOUT_S)
    except (OSError, ValueError):
        return ""
    head = f"{mark} path "
    return next((_path(x[len(head) :]) for x in out.splitlines() if x.startswith(head)), "")
