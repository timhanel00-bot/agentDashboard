"""Bridge script run with *terok's* interpreter, never imported by the app.

Usage: ``<terok python> -I helper.py <command> [args...]``

terok's library prints progress and raises ``SystemExit`` on errors. This script sends all of
that to stderr (including output of child processes, by redirecting file descriptor 1) and
writes exactly one JSON object to the original stdout: ``{"ok": true, "result": ...}`` or
``{"ok": false, "error": "..."}``. Only the standard library and ``terok.lib.api`` are used.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import sys
import traceback

TASK_MODE = "cli"


def _project_info(project) -> dict:
    cfg = getattr(project, "config", project)
    run_args = list(getattr(cfg, "podman_args", None) or [])
    return {
        "name": cfg.name,
        "root": str(cfg.root),
        "tasks_root": str(cfg.tasks_root),
        "upstream": getattr(cfg, "upstream_url", None),
        "security_class": getattr(cfg, "security_class", None),
        "podman_args": run_args,
        "shield_allow": list(getattr(cfg, "shield_allow", None) or []),
        "shared_dir": str(cfg.shared_dir) if getattr(cfg, "shared_dir", None) else None,
    }


def cmd_projects() -> dict:
    from terok.lib.api import list_projects

    return {"projects": [_project_info(p) for p in list_projects()]}


def cmd_project(name: str) -> dict:
    from terok.lib.api import load_project

    return _project_info(load_project(name))


def cmd_new(project: str, name: str = "") -> dict:
    from terok.lib.api import task_new

    return {"task_id": str(task_new(project, name=name or None))}


def replace_stale_mountpoints(mounts_base, credential_paths) -> list[str]:
    """Replace empty credential files that a container left owned by another uid.

    terok-executor 0.5.x bind-mounts a read-only credential snapshot over a file
    inside a shared, writable mount folder. When the file is missing, the runtime
    creates an empty mount point there, owned by the container's root (a subuid
    on the host). The next start then fails, because terok tightens that file's
    permissions and may not chmod a file it does not own
    (``PermissionError: [Errno 1] Operation not permitted``). An empty file holds
    no credential, so replacing it is safe; the folder belongs to the user. The
    user's own empty file takes its place: were the file missing, the next container
    would leave another one, which breaks agents that start at the same moment.
    """
    import stat
    import tempfile

    replaced = []
    for relative in credential_paths:
        path = mounts_base / relative
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_size == 0 and info.st_uid != os.getuid():
            with contextlib.suppress(OSError):
                handle, own = tempfile.mkstemp(dir=path.parent)  # mode 0600
                os.close(handle)
                try:
                    os.replace(own, path)
                except OSError:
                    os.unlink(own)
                    raise
                replaced.append(str(path))
    return replaced


def _replace_stale_credential_mountpoints(project: str) -> None:
    """Workaround for the terok-executor mount point bug, before a container starts."""
    try:
        from terok.lib.api import load_project
        from terok.lib.orchestration.environment import project_mounts_dir
        from terok_executor.roster.loader import load_roster

        mounts_base = project_mounts_dir(load_project(project))
        paths = [
            f"{m.host_dir}/{m.credential_file}" for m in load_roster().mounts if m.credential_file
        ]
    except Exception:  # noqa: BLE001 - a workaround must never block a start
        return
    for path in replace_stale_mountpoints(mounts_base, paths):
        print(f"replaced stale empty mount point {path}", file=sys.stderr)


def _launch(project: str, start) -> None:
    """Run ``start`` with usable credential files. Another agent's container can leave a stale
    one between the check and terok's own look at it, so a refused start gets another try."""
    for last in (False, False, True):
        _replace_stale_credential_mountpoints(project)
        try:
            start()
            return
        except PermissionError as exc:
            if last or exc.errno != errno.EPERM:
                raise
            print("a credential file belonged to a container; trying again", file=sys.stderr)


def cmd_start(project: str, task_id: str, unrestricted: str = "") -> dict:
    from terok.lib.api import ensure_task_running

    flag = {"1": True, "0": False}.get(unrestricted)
    _launch(
        project,
        lambda: ensure_task_running(project, task_id, mode=TASK_MODE, unrestricted=flag),
    )
    return cmd_status(project, task_id)


def cmd_restart(project: str, task_id: str) -> dict:
    from terok.lib.api import task_restart

    _launch(project, lambda: task_restart(project, task_id))
    return cmd_status(project, task_id)


def cmd_recreate(project: str, task_id: str) -> dict:
    """Restart with a fresh container, so changed ``run.podman_args`` apply."""
    from terok.lib.api import task_restart

    _launch(project, lambda: task_restart(project, task_id, fresh=True))
    return cmd_status(project, task_id)


def cmd_set_podman_args(project: str, args_json: str) -> dict:
    """Replace ``run.podman_args`` in ``project.yml``, keeping comments (round-trip YAML)."""
    from pathlib import Path

    from terok.lib.api import load_project
    from terok.lib.util.yaml import dump, load

    args = json.loads(args_json)
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise SystemExit("podman args must be a list of strings")
    cfg = load_project(project)
    path = Path(getattr(cfg, "config", cfg).root) / "project.yml"
    data = load(path.read_text(encoding="utf-8")) or {}
    run = data.get("run")
    if run is None:
        data["run"] = run = {}
    if args:
        run["podman_args"] = args
    else:
        run.pop("podman_args", None)
        if not run:
            data.pop("run", None)
    tmp = path.with_suffix(".yml.tmp")
    tmp.write_text(dump(data), encoding="utf-8")
    os.replace(tmp, path)
    return _project_info(load_project(project))


def cmd_set_shield_allow(project: str, allow_json: str) -> dict:
    """Replace ``shield.allow`` in ``project.yml``, keeping comments (round-trip YAML)."""
    from pathlib import Path

    from terok.lib.api import load_project
    from terok.lib.util.yaml import dump, load

    allow = json.loads(allow_json)
    if not isinstance(allow, list) or not all(isinstance(a, str) for a in allow):
        raise SystemExit("shield allow entries must be a list of strings")
    cfg = load_project(project)
    path = Path(getattr(cfg, "config", cfg).root) / "project.yml"
    data = load(path.read_text(encoding="utf-8")) or {}
    shield = data.get("shield")
    if shield is None:
        data["shield"] = shield = {}
    if allow:
        shield["allow"] = allow
    else:
        shield.pop("allow", None)
        if not shield:
            data.pop("shield", None)
    tmp = path.with_suffix(".yml.tmp")
    tmp.write_text(dump(data), encoding="utf-8")
    os.replace(tmp, path)
    return _project_info(load_project(project))


def cmd_stop(project: str, task_id: str) -> dict:
    from terok.lib.api import task_stop

    task_stop(project, task_id)
    return cmd_status(project, task_id)


def cmd_delete(project: str, task_id: str) -> dict:
    """Delete the task (container, workspace, metadata) and terok's archive of it: the
    dashboard keeps nothing of a deleted agent. ``warnings`` lists cleanup steps that failed."""
    import shutil

    from terok.lib.api import task_delete
    from terok.lib.orchestration.tasks.meta import tasks_archive_dir

    result = task_delete(project, task_id)
    warnings = list(getattr(result, "warnings", None) or [])
    try:
        archive = tasks_archive_dir(project)
        for entry in archive.glob(f"*_{task_id}*") if archive.is_dir() else []:
            if entry.name.split("_")[1] == task_id:
                shutil.rmtree(entry, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001 - reported, the task itself is gone
        warnings.append(f"removing the archive of {task_id} failed: {exc}")
    return {"deleted": task_id, "warnings": warnings}


def cmd_status(project: str, task_id: str) -> dict:
    from terok.lib.api import container_name, get_task_meta, load_project

    try:
        meta = get_task_meta(project, task_id)
    except SystemExit as exc:
        return {"exists": False, "detail": str(exc)}
    cfg = load_project(project)
    cfg = getattr(cfg, "config", cfg)
    mode = meta.mode or TASK_MODE
    return {
        "exists": True,
        "project": project,
        "task_id": task_id,
        "name": meta.name,
        "mode": meta.mode,
        "status": meta.status,
        "container_state": meta.container_state,
        "initialized": meta.initialized,
        "work_status": meta.work_status,
        "work_message": meta.work_message,
        "unrestricted": meta.unrestricted,
        "container": container_name(project, mode, task_id),
        "task_dir": str(cfg.tasks_root / task_id),
        "workspace": meta.workspace,
    }


# ---------------------------------------------------------------------- provisioning
# Projects the dashboard provisions (PLAN.md 11.3, Decisions made in WP-G1). Nothing outside
# this prefix is ever created or deleted here.
PROVISION_PREFIX = "agentdash-"


def _check_provisioned_name(name: str) -> None:
    import re

    if not re.fullmatch(r"agentdash-[a-z0-9]{4,40}", name):
        raise SystemExit(f"refusing {name!r}: dashboard projects are named agentdash-<id>")


def _project_yml(name: str, upstream: str, shared: str) -> str:
    return (
        "# Provisioned by agentDashboard for one dashboard project. The dashboard deletes it\n"
        "# together with that project; edit with care.\n"
        "project:\n"
        f'  name: "{name}"\n'
        '  security_class: "gatekeeping"\n'
        "git:\n"
        f'  upstream_url: "file://{upstream}"\n'
        '  default_branch: "main"\n'
        "image:\n"
        '  base_image: "ubuntu:24.04"\n'
        '  user_snippet_inline: ""\n'
        "gatekeeping:\n"
        "  upstream_polling:\n"
        "    enabled: false\n"
        "run:\n"
        f'  podman_args: ["--volume", "{shared}:/agentdash:ro,z"]\n'
    )


def _seed_repo(repo: str) -> None:
    """An empty bare repository with one empty commit on ``main`` (terok clones ``main``)."""
    import subprocess
    from pathlib import Path

    path = Path(repo)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "agentDashboard",
        "GIT_AUTHOR_EMAIL": "agentdashboard@localhost",
        "GIT_COMMITTER_NAME": "agentDashboard",
        "GIT_COMMITTER_EMAIL": "agentdashboard@localhost",
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": str(path.parent),
    }

    def git(*args: str, data: str | None = None) -> str:
        done = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", f"--git-dir={repo}", *args],
            input=data,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if done.returncode:
            raise SystemExit(f"git {args[0]} failed: {done.stderr.strip()}")
        return done.stdout.strip()

    if not (path / "HEAD").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "main", repo], capture_output=True, text=True
        )
        if done.returncode:
            raise SystemExit(f"git init failed: {done.stderr.strip()}")
    if subprocess.run(
        ["git", f"--git-dir={repo}", "rev-parse", "--verify", "-q", "refs/heads/main"],
        capture_output=True,
    ).returncode:
        tree = git("mktree", data="")
        commit = git("commit-tree", tree, "-m", "Empty start of an agentDashboard project")
        git("update-ref", "refs/heads/main", commit)


def _podman(*args: str) -> tuple[int, str]:
    import subprocess

    done = subprocess.run(["podman", *args], capture_output=True, text=True, check=False)
    return done.returncode, (done.stdout + done.stderr).strip()


def _has_input_protocol(image: str) -> bool:
    """Whether ``image`` carries the task-input protocol this terok wants (terok 0.10+
    refuses images without it); True for a terok that has no such protocol."""
    try:
        from terok_executor.task_files import INPUTS_PROTOCOL, INPUTS_PROTOCOL_LABEL
    except ImportError:
        return True
    code, out = _podman(
        "image", "inspect", "--format", f'{{{{index .Labels "{INPUTS_PROTOCOL_LABEL}"}}}}', image
    )
    return code == 0 and out.strip() == INPUTS_PROTOCOL


def _image_ready(name: str, sources: list[str]) -> str:
    """Give the project its L2 image without a build: tag an existing L2 image whose build
    context is identical (with gatekeeping it does not depend on the project). Returns
    ``present``, ``tagged from <source>`` or ``missing``."""
    from terok.lib.api import project_image_exists
    from terok.lib.core.images import project_cli_image
    from terok.lib.orchestration.image import build_context_hash

    if project_image_exists(name):
        if _has_input_protocol(project_cli_image(name)):
            return "present"
        print("the project's image is from an older terok", file=sys.stderr)
        return "missing"
    wanted = build_context_hash(name)
    for source in sources:
        if source == name:
            continue
        try:
            if not project_image_exists(source):
                continue
        except SystemExit:
            continue
        code, out = _podman(
            "image",
            "inspect",
            "--format",
            '{{index .Labels "terok.build_context_hash"}}',
            project_cli_image(source),
        )
        if code or out.strip() != wanted or not _has_input_protocol(project_cli_image(source)):
            continue
        print(f"reusing the image of {source}", file=sys.stderr)
        code, out = _podman("tag", project_cli_image(source), project_cli_image(name))
        if code:
            raise SystemExit(f"podman tag failed: {out}")
        return f"tagged from {source}"
    return "missing"


def cmd_provision(name: str, shared: str, upstream: str, sources_json: str = "[]") -> dict:
    """Create (or complete) a dashboard-owned terok project: a seeded bare upstream, a
    ``project.yml`` with the shared folder mounted read-only at ``/agentdash``, its gate, and
    its image (reused when an identical one exists). Idempotent."""
    from pathlib import Path

    from terok.lib.api import get_project
    from terok.lib.core.config import user_projects_dir

    _check_provisioned_name(name)
    print("creating the project's empty repository", file=sys.stderr)
    _seed_repo(upstream)
    config = Path(user_projects_dir()) / name / "project.yml"
    if not config.exists():
        print(f"writing terok project {name}", file=sys.stderr)
        config.parent.mkdir(parents=True, exist_ok=True)
        tmp = config.with_suffix(".yml.tmp")
        tmp.write_text(_project_yml(name, upstream, shared), encoding="utf-8")
        os.replace(tmp, config)
    print("syncing the project's git gate", file=sys.stderr)
    get_project(name).gate.sync()
    print("looking for a container image to reuse", file=sys.stderr)
    image = _image_ready(name, list(json.loads(sources_json)))
    info = cmd_project(name)
    info["image"] = image
    return info


def cmd_build_image(name: str, refresh: str = "") -> dict:
    """Build the project's images (only when no identical image could be reused); ``refresh``
    fetches the current releases of the agent programs instead of the cached ones."""
    from terok.lib.orchestration.image import build_images

    _check_provisioned_name(name)
    build_images(name, refresh_agents=bool(refresh))
    return {"image": "built"}


def cmd_supervision(container: str) -> dict:
    """Which of terok's own services for a started container never came up (the vault, which
    signs the agent in, and the git gate), and the last error in their log."""
    import subprocess

    from terok.lib.core.config import make_sandbox_config
    from terok_sandbox.supervision import verify_supervision

    def container_id() -> str | None:
        done = subprocess.run(
            ["podman", "inspect", "--format", "{{.Id}}", container],
            capture_output=True, text=True, timeout=30, check=False,
        )  # fmt: skip
        return done.stdout.strip() or None

    found = verify_supervision(make_sandbox_config(), container, find_container_id=container_id)
    log, why = found.supervisor_log, ""
    if log is not None and log.is_file():
        lines = log.read_text(errors="replace")[-20000:].splitlines()
        errors = [x.strip() for x in lines if re.match(r"\s*[\w.]*(Error|Exception)\b.*:", x)]
        why = errors[-1][:500] if errors else ""
    return {"missing": [e.service for e in found.missing], "why": why, "log": str(log or "")}


def cmd_image_status(name: str) -> dict:
    from terok.lib.api import project_image_exists

    return {"exists": bool(project_image_exists(name))}


def cmd_deprovision(name: str) -> dict:
    """Delete a dashboard-owned terok project with everything terok keeps for it (tasks,
    gate, config, clone cache, the archive terok writes before deleting, the image tag)."""
    import shutil
    from pathlib import Path

    from terok.lib.api import delete_project
    from terok.lib.core.config import archive_dir, make_sandbox_config
    from terok.lib.core.images import project_cli_image

    _check_provisioned_name(name)
    result: dict = {"deleted": [], "skipped": []}
    try:
        from terok.lib.api import load_project

        load_project(name)
        exists = True
    except SystemExit:
        exists = False
    if exists:
        outcome = delete_project(name)
        result["deleted"] = list(outcome.get("deleted") or [])
        result["skipped"] = list(outcome.get("skipped") or [])
        archive = outcome.get("archive")
        if archive and Path(archive).name.endswith(f"_{name}.tar.gz"):
            Path(archive).unlink(missing_ok=True)
    for path in Path(archive_dir()).glob(f"*_{name}.tar.gz"):
        path.unlink(missing_ok=True)
    cache = Path(make_sandbox_config().clone_cache_base_path) / name
    if cache.is_dir():
        shutil.rmtree(cache, ignore_errors=True)
    # ``podman rmi`` of one tag of a multi-tagged image removes only that tag. Never use
    # ``podman untag <image>`` with one argument here: it strips every tag of the image.
    code, out = _podman("image", "exists", project_cli_image(name))
    if code == 0:
        code, out = _podman("rmi", project_cli_image(name))
        if code:
            result["skipped"].append(f"image {project_cli_image(name)}: {out}")
    return result


def cmd_claude_api_key(operation: str, project: str = "") -> dict:
    """Read or update the API-only vault entry; the key travels over stdin."""
    from terok.lib.domain.auth import authenticated_entries, resolve_credential_routing
    from terok_executor import store_api_key
    from terok_executor.integrations.sandbox import SandboxConfig

    scope = project or None
    if operation == "put":
        key = sys.stdin.read(401).strip()
        _, credential_set = resolve_credential_routing(scope)
        if key:
            store_api_key("anthropicapi", key, credential_set=credential_set)
        else:
            db = SandboxConfig().open_credential_db()
            try:
                db.delete_credential(credential_set, "anthropicapi")
            finally:
                db.close()
    elif operation != "get":
        raise ValueError("unknown Claude API key operation")
    entries = authenticated_entries(scope)
    return {"key_set": None if entries is None else "anthropicapi" in entries}


def cmd_shared_mounts() -> dict:
    """Container paths terok mounts from one host folder into every task (CLI configs)."""
    from terok_executor.roster.loader import load_roster

    return {"paths": sorted(m.container_path for m in load_roster().mounts)}


COMMANDS = {
    "shared-mounts": cmd_shared_mounts,
    "projects": cmd_projects,
    "project": cmd_project,
    "new": cmd_new,
    "start": cmd_start,
    "restart": cmd_restart,
    "recreate": cmd_recreate,
    "set-podman-args": cmd_set_podman_args,
    "set-shield-allow": cmd_set_shield_allow,
    "stop": cmd_stop,
    "delete": cmd_delete,
    "status": cmd_status,
    "provision": cmd_provision,
    "build-image": cmd_build_image,
    "image-status": cmd_image_status,
    "supervision": cmd_supervision,
    "deprovision": cmd_deprovision,
    "claude-api-key": cmd_claude_api_key,
}


def main(argv: list[str]) -> int:
    real_stdout = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # child processes of terok write progress to stderr too
    sys.stdout = io.TextIOWrapper(os.fdopen(1, "wb", closefd=False), line_buffering=True)
    try:
        if not argv or argv[0] not in COMMANDS:
            raise SystemExit(f"unknown command {argv[:1]}; known: {', '.join(COMMANDS)}")
        with contextlib.redirect_stdout(sys.stderr):
            result = COMMANDS[argv[0]](*argv[1:])
        payload = {"ok": True, "result": result}
        code = 0
    except SystemExit as exc:
        payload = {"ok": False, "error": str(exc.code) if exc.code not in (None, 0) else "exit"}
        code = 1 if exc.code not in (None, 0) else 0
        if code == 0:
            payload = {"ok": True, "result": None}
    except Exception as exc:  # noqa: BLE001 - reported to the app as JSON
        traceback.print_exc()
        payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        code = 1
    real_stdout.write(json.dumps(payload, default=str) + "\n")
    real_stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
