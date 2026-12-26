"""Failed CI jobs of a repo, read on the host (``anet repo ci``, PLAN.md 11.10).

Agents never hold a forge credential, so the host reads CI for them with the user's token and
puts a report into the caller's shared folder:
``<shared>/agents/<id>/ci/<random>/summary.json`` plus one ``.log`` per failed job.

Forge-neutral: the forge of the repo's host (``repos.forges``: GitLab, GitHub) answers the
questions; this module picks the targets, writes the report and limits its size. Only current
runs are read, never an older failure. The token goes only to the host of the repo's own URL,
over https, and is never written anywhere.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from agent_dashboard.repos.forges import CiError, Forge, forge_for
from agent_dashboard.repos.forges.base import new_entry

MAX_LOGS_TOTAL = 120  # logs per call; an overview stops after the context that passes it
KEEP_REPORTS = 5  # per agent; older reports are removed

__all__ = ["CiError", "check_project", "failed_jobs", "forge_project", "new_report_dir"]


def forge_project(url: str) -> tuple[str, str]:
    """``(host, project path)`` of a repo URL: ``git@host:a/b.git``, ``ssh://..`` or ``https://..``."""
    match = re.fullmatch(r"[\w.-]+@([\w.-]+):(.+)", url)
    if match:
        host, path = match.group(1), match.group(2)
    else:
        parts = urlsplit(url)
        if parts.scheme not in ("https", "ssh") or not parts.hostname:
            raise CiError(f"cannot tell the forge project of {url!r}")
        host, path = parts.hostname, parts.path
    path = path.strip("/").removesuffix(".git")
    if not path or ".." in path.split("/"):
        raise CiError(f"cannot tell the forge project of {url!r}")
    return host, path


def new_report_dir(ci_dir: Path) -> Path:
    """A fresh, unguessable folder under ``ci_dir``; keeps the newest ``KEEP_REPORTS``."""
    ci_dir.mkdir(parents=True, exist_ok=True)
    ci_dir.chmod(0o711)
    old = sorted(
        (p for p in ci_dir.iterdir() if p.is_dir() and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime,
    )
    for stale in old[: max(0, len(old) - KEEP_REPORTS + 1)]:
        shutil.rmtree(stale, ignore_errors=True)
    folder = ci_dir / secrets.token_hex(12)
    folder.mkdir(mode=0o755)
    return folder


def check_project(project: str) -> str:
    project = project.strip().strip("/").removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)+", project) or ".." in project:
        raise CiError(f"invalid project {project!r}; give owner/name or group/name")
    return project


def _entry(forge: Forge, target: tuple, out: Path, errors: list) -> dict | None:
    number, branch, project = target
    try:
        if number is not None:
            context, runs = forge.change(project, number)
        else:
            context, runs = forge.branch(project, branch)
    except (CiError, KeyError, ValueError, TypeError) as exc:
        label = f"{forge.change_mark}{number}" if number is not None else branch
        errors.append(f"{label}: {exc}")
        return None
    entry = new_entry(context, runs, errors)
    seen: set = set()
    for run in runs:
        forge.collect(project, run, out, entry, seen)
    return entry


def failed_jobs(
    url: str,
    out: Path,
    number: int | None,
    branch: str | None,
    project: str | None = None,
    default_branch: str = "main",
    change_project: str | None = None,
    token_id: str | None = None,
    account: str | None = None,
) -> dict[str, Any]:
    """Blocking: write ``summary.json`` and the failed job logs to ``out``; return the summary.

    ``number`` is a merge request (GitLab) or pull request (GitHub). ``project`` (``owner/name``)
    is the project whose CI counts, on the repo's host (a fork's upstream); default: the repo
    URL's project. ``change_project``: where the changes are, when not there (a fork whose
    merge requests stay in the fork). With neither ``number`` nor ``branch``: an overview, the
    current runs of ``default_branch`` and of every open change (from the fork only, where the
    forge can tell). ``contexts`` holds one entry per branch or change.
    """
    host, own = forge_project(url)
    path = check_project(project) if project else own
    changes = check_project(change_project) if change_project else path
    forge = forge_for(host, account=account, token_id=token_id)
    errors: list[str] = []
    report: dict[str, Any] = {
        "forge": forge.kind,
        "host": f"https://{host}",
        "project": path,
        "contexts": [],
        "errors": errors,
    }
    try:
        targets: list[tuple[int | None, str | None, str]]
        if number is not None:
            targets = [(number, None, changes)]
        elif branch:
            targets = [(None, branch, path)]
        else:
            targets = [(None, default_branch, path)]
            targets += [(n, None, changes) for n in forge.open_changes(changes, own)]
        logs = 0
        for target in targets:
            entry = _entry(forge, target, out, errors)
            if entry is None:
                continue
            report["contexts"].append(entry)
            logs += sum(1 for j in entry["jobs"] if j.get("log"))
            if logs >= MAX_LOGS_TOTAL:
                report["truncated"] = True
                break
    except (CiError, KeyError, ValueError) as exc:
        errors.append(str(exc))
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    (out / "summary.json").chmod(0o644)
    return report
