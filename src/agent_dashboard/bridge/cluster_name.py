"""Read Slurm's own name of a machine's cluster on its login host.

computeMCP needs it (``cluster-id``) before a machine can have job kinds: it passes the name to
``squeue``, ``sacct`` and ``scancel`` and compares it with what accounting reports, so it must
be the scheduler's ``ClusterName`` exactly. The dashboard asks once, the way it looks for
Apptainer (``runtime_search``): one ``ssh`` that never prompts and writes nothing.

What the host answers is untrusted: the name counts only behind a marker drawn for this run
and only when it is a plain name.
"""

from __future__ import annotations

import re
import secrets

from agent_dashboard.bridge.gateway import GatewayFiles, TargetConfig
from agent_dashboard.bridge.models import ClusterName
from agent_dashboard.bridge.runtime_search import Run, _no_login, run, ssh_argv

TIMEOUT_S = 30
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")

_SCRIPT = r"""
NAME=$(bash -lc 'scontrol show config' 2>/dev/null | awk '$1 == "ClusterName" { print $3; exit }')
printf '\n%s name %s\n' "$1" "$NAME"
"""


def script(mark: str) -> str:
    return f"set -- {mark}\n{_SCRIPT}"


def parse(out: str, mark: str) -> ClusterName | None:
    """The answer behind ``mark``; None when the script never ran."""
    for line in out.splitlines():
        words = line.split()
        if words[:2] == [mark, "name"]:
            name = words[2] if len(words) == 3 else ""
            if _NAME.fullmatch(name):
                return ClusterName(cluster=name)
            return ClusterName(
                problem="The login host does not answer `scontrol show config` with a cluster "
                "name. Type the name Slurm uses for this cluster."
            )
    return None


async def read(files: GatewayFiles, cfg: TargetConfig, run: Run = run) -> ClusterName:
    """Ask the machine's login host. A failure is a result with ``problem``."""
    if not cfg.host:
        return ClusterName(problem="The machine has no SSH host in its configuration.")
    mark = f"agentdash-{secrets.token_hex(8)}"
    try:
        code, out, err = await run(ssh_argv(files, cfg), script(mark), TIMEOUT_S)
    except (OSError, ValueError) as exc:
        return ClusterName(problem=f"The dashboard could not start ssh: {exc}")
    return parse(out, mark) or ClusterName(problem=_no_login(code, err, cfg))
