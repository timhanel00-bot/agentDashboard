"""One-click setup of the computeMCP gateway on this host (PLAN.md 7.2).

The gateway runs once per host; task containers only get the client kit (``mounts.py``). This
module does what the manual installation did: a venv with computeMCP in the dashboard's state
directory, the first gateway configuration and a systemd user service. An
existing configuration or gateway service of the user is used as it is. A target is added as
computeMCP's own wizard does it, as a file under ``systems/`` next to ``config.toml``; the SSH
side is in ``ssh_config.py``.

Everything here blocks (``subprocess``); the service calls it in a worker thread.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

from agent_dashboard.bridge import config_files, mounts, slurm, ssh_config
from agent_dashboard.bridge.gateway import GatewayFiles, _load_merged, parse_targets

UNIT = "agentdash-compute-gateway.service"
# The unit computeMCP ships: a gateway the user installed by hand is started, not replaced.
USER_UNIT = "compute-mcp-gateway.service"

# Both scripts run in the gateway's venv and read their arguments as JSON on stdin. They go
# through computeMCP's own setup code, which validates the result and cleans up on failure.
BOOTSTRAP_SCRIPT = """
import json, sys
from compute_mcp.setup import Wizard, run_bootstrap
a = json.load(sys.stdin)
# Listen address, port, allow enrollment, set up a target now. No enrollment: the dashboard adds
# its clients itself, and nobody else can ask for access then.
answers = iter(["127.0.0.1", str(a["port"]), "n", "n"])
wizard = Wizard(input_fn=lambda _: next(answers), print_fn=lambda *_: None, terminal=True)
sys.exit(run_bootstrap(a["config"], wizard=wizard))
"""

# The gateway's own loader and the check it makes at every start and reload, on a copy of the
# configuration (``config_files.staged``).
CHECK_SCRIPT = """
import json, sys
a = json.load(sys.stdin)
try:
    from compute_mcp.config import load_config
    from compute_mcp.gateway import validate_config_allocations
    validate_config_allocations(load_config(a["config"]))
    error = ""
except Exception as exc:
    error = str(exc) or type(exc).__name__
print(json.dumps({"error": error}))
"""
# Whether an installed computeMCP knows limits of a container: asked when the gateway has no
# target yet whose ``container_limits`` would say it.
LIMITS_SCRIPT = """
import json
from compute_mcp.config import ContainerConfig
print(json.dumps(sorted(ContainerConfig.__dataclass_fields__)))
"""
TARGET_FIELDS_SCRIPT = """
import json
from compute_mcp.config import TargetConfig
print(json.dumps(sorted(TargetConfig.__dataclass_fields__)))
"""
# Sessions per client in a configuration the dashboard creates (computeMCP's default: 16).
MAX_SESSIONS = 64

# The account computeMCP makes in a Docker container for the gateway, with the user's id on that
# host. computeMCP's default is ``ubuntu``, which Ubuntu images already have with id 1000: for
# everybody with another id the container refuses to start.
CONTAINER_USER = "computemcp"

ADD_TARGET_SCRIPT = """
import json, sys
from compute_mcp import setup
a = json.load(sys.stdin)
answers = setup.TargetAnswers(
    name=a["name"],
    transport="tunnel",
    ssh_targets=(a["ssh_host"],),
    # No user: the gateway takes it from the SSH configuration when it logs in.
    client_key=a["key"],
    # The wizard's default: the container's host key does not exist yet. It is reached through
    # the SSH route, so what protects it is the route's pin below.
    host_key_check="off",
    host_key_algorithms=("ssh-ed25519",),
    interactive_auth=a["second_factor"],
    auto_connect=False,
    container_runtime=a["runtime"],
    container_storage_root=a["storage"],
    container_image=("docker://" if a["runtime"] == "apptainer" else "") + a["image"],
    container_gpus=tuple(a["gpus"]),
    bundle=True,
)
setup.collect_target = lambda wizard, existing: answers
# Settings the wizard does not ask for; the loader knows them. The gateway would reconnect a
# dropped route by itself, and cannot be told not to: it waits a year first. The user reconnects.
more = "connect_backoff_initial = 31536000\\n"
if a["container_user"]:
    more += f'container_user = "{a["container_user"]}"\\n'
if a["route_pin"]:
    more += f'route_host_key_sha256 = "{a["route_pin"]}"\\n'
render, head = setup.render_target_file, f"[targets.{a['name']}]\\n"
setup.render_target_file = lambda t: render(t).replace(head, head + more, 1)
wizard = setup.Wizard(print_fn=lambda *_: None, terminal=True)
sys.exit(setup.run_add_target(a["config"], wizard=wizard))
"""


def update_by_hand() -> str:
    spec = mounts.source_spec()
    return (
        f"The computeMCP gateway does not run as the dashboard's service ({UNIT}), so the "
        "dashboard does not update it. Install the tested computeMCP where it runs, "
        f"`pip install --force-reinstall '{spec}'`, and restart it."
    )


class SetupError(Exception):
    """A setup step failed; the message is for the user."""


class RestartNeeded(Exception):
    """The gateway must restart first, and the user has not agreed to that yet."""


class HostSetup:
    def __init__(self, state_dir: Path) -> None:
        self.venv = state_dir / "compute-gateway" / "venv"
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        self.unit = Path(base) / "systemd" / "user" / UNIT
        self._limits: tuple[str, frozenset[str]] | None = None

    def install(self, files: GatewayFiles, port: int) -> None:
        """Install, configure and start the gateway. Every step may be repeated."""
        if files.config.exists():
            self._check_config(files)
        if self._run(["systemctl", "--user", "cat", USER_UNIT], check=False).returncode == 0:
            self._run(["systemctl", "--user", "enable", "--now", USER_UNIT])
            return
        self._install_package()
        if not files.config.exists():
            self._script(BOOTSTRAP_SCRIPT, {"config": str(files.config), "port": port})
            # A new gateway knows its own SSH hosts file from the start: no restart later.
            self._use_own_ssh_config(files)
            text = config_files.set_sessions(
                files.config.read_text(), {"max_per_client": MAX_SESSIONS}
            )
            ssh_config._write(files.config, text, files.config.stat().st_mode & 0o777)
        self.unit.parent.mkdir(parents=True, exist_ok=True)
        self.unit.write_text(self._unit_text(files.config))
        self._run(["systemctl", "--user", "daemon-reload"])
        self._run(["systemctl", "--user", "enable", UNIT])
        self._run(["systemctl", "--user", "restart", UNIT])

    def paths(self, files: GatewayFiles) -> list[str]:
        """What ``install`` creates."""
        return [str(self.venv.parent), str(files.directory), str(self.unit)]

    @staticmethod
    def default_key(files: GatewayFiles) -> Path:
        """The proposed key for target containers: with the gateway's other secrets, which
        agents can never read (file policy)."""
        return files.directory / "container_key"

    def free_id(self, files: GatewayFiles, target: dict[str, Any]) -> str:
        """The target name for a new bridge: made from its display name, and not one that stands
        for something else. The host keeps the container of a removed target under its name, so
        that name is used again only for the same host and image."""
        base = re.sub(r"[^A-Za-z0-9_-]+", "-", target["name"]).strip("-_").lower()[:36] or "bridge"
        try:
            # Also what an environment's name becomes in its MCP server name (``hal.rocm`` is
            # ``compute-hal-rocm``): a machine ``hal-rocm`` would get the same one.
            known = {
                form for n in files.targets() for form in (n.lower(), n.lower().replace(".", "-"))
            }
        except (OSError, ValueError) as exc:
            raise SetupError(f"The gateway configuration cannot be read: {exc}") from exc
        number, name = 1, base
        while name in known or not self._reusable(files, name, target):
            number += 1
            name = f"{base}-{number}"
        return name

    def _reusable(self, files: GatewayFiles, name: str, target: dict[str, Any]) -> bool:
        if self._target_file(files, name).exists():
            return False
        path = self._target_file(files, name)
        removed = path.with_name(path.name + ".removed")
        if not removed.exists():
            return True
        try:
            old = parse_targets(tomllib.loads(removed.read_text())).get(name)
        except (OSError, ValueError):
            return False
        # A typed host may be another one than last time.
        host = target.get("ssh_host")
        return (
            old is not None
            and host is not None
            and (old.host, old.image) == (host, target["image"])
        )

    def add_target(self, files: GatewayFiles, target: dict[str, Any]) -> bool:
        """Write ``systems/<name>.toml`` and include it; the caller reloads the gateway. Returns
        whether the gateway was restarted. Raises ``RestartNeeded`` when a manual host needs
        that and ``restart_gateway`` is not set; nothing was changed then."""
        name, manual = target["name"], target.get("manual")
        try:
            known = {n.lower() for n in files.targets()}
            own_config = ssh_config.configured(files) == str(ssh_config.managed_path(files))
        except (OSError, ValueError) as exc:
            raise SetupError(f"The gateway configuration cannot be read: {exc}") from exc
        if name.lower() in known or self._target_file(files, name).exists():
            raise SetupError(f"The target '{name}' already exists.")
        key = Path(target.get("container_key") or self.default_key(files)).expanduser()
        self._check_key(key)
        unit = None
        if manual:
            self._check_login_key(manual.get("identity_file") or "")
            if not own_config:
                unit = self._active_unit()
                if not target.get("restart_gateway"):
                    raise RestartNeeded
        self._install_package()
        self._make_key(key)
        if unit:
            self._use_own_ssh_config(files)
            self._run(["systemctl", "--user", "restart", unit])
        ssh_host = target.get("ssh_host")
        try:
            if manual:
                ssh_host = ssh_config.alias(name)
                ssh_config.add_host(files, ssh_host, manual)
            self._script(
                ADD_TARGET_SCRIPT,
                {
                    "config": str(files.config),
                    "key": str(key),
                    "route_pin": target.get("host_key_sha256") or "",
                    "ssh_host": ssh_host,
                    "container_user": CONTAINER_USER if target["runtime"] == "docker" else "",
                    **{
                        k: target[k]
                        for k in ("name", "runtime", "image", "gpus", "storage", "second_factor")
                    },
                },
            )
        except (SetupError, OSError, ValueError) as exc:
            if manual:
                ssh_config.remove_host(files, ssh_config.alias(name))
            raise SetupError(str(exc)) from exc
        return unit is not None

    def remove_target(self, files: GatewayFiles, name: str) -> None:
        """Take a target with its own file out of the configuration. The file stays next to it
        as ``<name>.toml.removed``; the caller reloads the gateway."""
        path, entry = self._target_file(files, name), f"systems/{name}.toml"
        try:
            text = files.config.read_text()
            before = tomllib.loads(text)
        except (OSError, ValueError) as exc:
            raise SetupError(f"The gateway configuration cannot be read: {exc}") from exc
        if entry not in (before.get("include") or []) or not path.is_file():
            raise SetupError(
                f"'{name}' is not a target file of its own in {files.config}; remove it there."
            )
        quoted = rf'"{re.escape(entry)}"[ \t]*,?[ \t]*'
        new = re.sub(rf"^[ \t]*{quoted}\n", "", text, count=1, flags=re.MULTILINE)
        if new == text:
            new = re.sub(quoted, "", text, count=1)
        expected = {**before, "include": [e for e in before["include"] if e != entry]}
        try:
            unchanged = tomllib.loads(new) == expected
        except ValueError:
            unchanged = False
        if not unchanged:
            raise SetupError(f"{files.config} could not be edited safely; remove '{entry}' there.")
        ssh_config._write(files.config, new, files.config.stat().st_mode & 0o777)
        os.replace(path, path.with_name(path.name + ".removed"))
        ssh_config.remove_host(files, ssh_config.alias(name))

    # ------------------------------------------------------------------ update

    def own_gateway(self) -> bool:
        """Whether the gateway runs as the dashboard's own service, from the venv here: only
        then the dashboard may update it."""
        if not (self.venv / "bin" / "python").exists():
            return False
        argv = ["systemctl", "--user", "is-active", "--quiet", UNIT]
        return self._run(argv, check=False).returncode == 0

    def outdated(self) -> bool:
        """The gateway's venv was built from something else than ``mounts.source_spec()``."""
        stamp = self.venv / ".agentdash-source"
        try:
            return stamp.read_text() != mounts.source_spec()
        except OSError:
            return True

    def update(self) -> None:
        """Reinstall computeMCP from ``mounts.source_spec()`` and restart the dashboard's unit.
        The reinstall is forced: the version number may be the same."""
        if not self.own_gateway():
            raise SetupError(update_by_hand())
        self._install_package(force=True)
        self._run(["systemctl", "--user", "restart", UNIT])

    # ------------------------------------------------------------------ the gateway's computeMCP

    def gateway_python(self) -> str | None:
        """The Python the gateway runs with: of the user's own service when that is the one
        that runs, else of the dashboard's installation."""
        show = ["systemctl", "--user", "show", "-p", "ExecStart", "--value", USER_UNIT]
        active = ["systemctl", "--user", "is-active", "--quiet", USER_UNIT]
        if self._run(active, check=False).returncode == 0:
            found = re.search(r"path=(\S+)", self._run(show, check=False).stdout)
            try:
                first = Path(found[1]).read_bytes().split(b"\n", 1)[0] if found else b""
            except OSError:
                return None
            words = first.removeprefix(b"#!").decode(errors="replace").split()
            return words[0] if first.startswith(b"#!") and len(words) == 1 else None
        return self._python if (self.venv / "bin" / "python").exists() else None

    def check_config(self, files: GatewayFiles, changed: dict[Path, str]) -> str:
        """What the gateway's own loader says about the configuration with ``changed`` in it
        ("" when it loads). Nothing is written but a temporary copy."""
        python = self.gateway_python()
        if python is None:
            raise SetupError(
                "The configuration cannot be checked: the dashboard does not find the computeMCP "
                "the gateway runs with. Edit the file by hand and reload the gateway."
            )
        with config_files.staged(files, changed) as config:
            done = self._run(
                [python, "-c", CHECK_SCRIPT], stdin=json.dumps({"config": str(config)})
            )
            copy, place = str(config.parent), str(files.directory)
        try:
            error = str(json.loads(done.stdout.strip().splitlines()[-1])["error"])
        except (ValueError, IndexError, KeyError) as exc:
            raise SetupError("computeMCP gave no answer to the check.") from exc
        return error.replace(copy, place)

    def _container_fields(self) -> frozenset[str]:
        """The fields of the installed computeMCP's ``ContainerConfig``."""
        try:
            stamp = (self.venv / ".agentdash-source").stat().st_mtime_ns
        except OSError:
            stamp = 0
        if self._limits is None or self._limits[0] != str(stamp):
            python = self.gateway_python()
            done = self._run([python, "-c", LIMITS_SCRIPT], check=False) if python else None
            try:
                fields = (
                    frozenset(json.loads(done.stdout.strip().splitlines()[-1]))
                    if done
                    else frozenset()
                )
            except (ValueError, IndexError, TypeError):
                fields = frozenset()
            self._limits = (str(stamp), fields)
        return self._limits[1]

    def knows_limits(self) -> bool:
        """Whether the gateway's computeMCP takes ``cpus`` and ``memory`` of a container."""
        return "cpus" in self._container_fields()

    def knows_docker_args(self) -> bool:
        """Whether the gateway's computeMCP takes further ``docker create`` flags."""
        return "docker_args" in self._container_fields()

    def knows_job_profiles(self) -> bool:
        """Whether the gateway's computeMCP takes ``job-profiles`` of a target."""
        python = self.gateway_python()
        done = self._run([python, "-c", TARGET_FIELDS_SCRIPT], check=False) if python else None
        try:
            return (
                "job_profiles" in json.loads(done.stdout.strip().splitlines()[-1])
                if done
                else False
            )
        except (ValueError, IndexError, TypeError):
            return False

    def can_restart(self) -> bool:
        try:
            self._active_unit()
        except SetupError:
            return self.unit.exists()
        return True

    def restart(self) -> None:
        """Restart the service the gateway runs as (or start the dashboard's, when it is down)."""
        try:
            unit = self._active_unit()
        except SetupError:
            if not self.unit.exists():
                raise SetupError(
                    "The gateway does not run as a service. Restart it where you started it."
                ) from None
            unit = UNIT
        self._run(["systemctl", "--user", "restart", unit])

    # ------------------------------------------------------------------ environments

    def environment_file(self, files: GatewayFiles, machine: str) -> Path:
        """The machine's own file, the only file environments are written to. Raises
        ``SetupError`` for a machine that has none (``config.toml`` must include it)."""
        path, entry = self._target_file(files, machine), f"systems/{machine}.toml"
        try:
            included = entry in (tomllib.loads(files.config.read_text()).get("include") or [])
            own = machine in (tomllib.loads(path.read_text()).get("targets") or {})
        except (OSError, ValueError):
            included = own = False
        if not (included and own):
            raise SetupError(
                f"'{machine}' is not a target file of its own in {files.config}; add its "
                "environments there by hand."
            )
        return path

    def add_environment(
        self, files: GatewayFiles, machine: str, slug: str, values: dict[str, Any]
    ) -> str:
        """Append ``[targets.<machine>.environments.<slug>]`` to the machine's own file; the
        caller reloads the gateway."""

        def change(tables: dict[str, Any], lines: list[str]) -> list[str]:
            if slug in tables:
                raise SetupError(f"'{machine}' already has an environment '{slug}'.")
            tables[slug] = dict(values)
            block = [_environment_header(machine, slug), *_value_lines(values)]
            while lines and not lines[-1].strip():
                lines.pop()
            return [*lines, "", *block] if lines else block

        return self._edit_environments(files, machine, change)

    def update_environment(
        self, files: GatewayFiles, machine: str, slug: str, values: dict[str, Any]
    ) -> str:
        """Set ``values`` (keys of ``ENVIRONMENT_KEYS``; None removes the key, the machine's
        value counts then) in an environment's block; every other key of it, also one written by
        hand, stays as it is."""
        gone = {k for k, v in values.items() if v is None}

        def change(tables: dict[str, Any], lines: list[str]) -> list[str]:
            start, end = _block(lines, machine, slug, tables)
            tables[slug] = {k: v for k, v in {**tables[slug], **values}.items() if k not in gone}
            kept = [
                line
                for line in lines[start + 1 : end]
                if line.split("=", 1)[0].strip() not in values
            ]
            tail = len(kept)
            while tail and not kept[tail - 1].strip():
                tail -= 1
            set_ = {k: v for k, v in values.items() if k not in gone}
            body = [*kept[:tail], *_value_lines(set_), *kept[tail:]]
            return [*lines[: start + 1], *body, *lines[end:]]

        return self._edit_environments(files, machine, change)

    def remove_environment(self, files: GatewayFiles, machine: str, slug: str) -> str:
        """Drop an environment's block from the machine's own file."""

        def change(tables: dict[str, Any], lines: list[str]) -> list[str]:
            start, end = _block(lines, machine, slug, tables, family=True)
            del tables[slug]
            # The blank lines around the block go with it; one stays between its neighbours.
            while start and not lines[start - 1].strip():
                start -= 1
            before, after = lines[:start], lines[end:]
            return [*before, "", *after] if before and after else [*before, *after]

        return self._edit_environments(files, machine, change)

    def restore_environments(self, files: GatewayFiles, machine: str, text: str) -> None:
        """Put back the text an environment edit returned (the gateway refused the change)."""
        path = self.environment_file(files, machine)
        ssh_config._write(path, text, path.stat().st_mode & 0o777)

    def set_container(self, files: GatewayFiles, machine: str, values: dict[str, Any]) -> str:
        """Set keys of the machine's own ``[container]`` (None removes one). Returns the old
        text for ``restore_environments``; the caller reloads the gateway."""
        path = self.environment_file(files, machine)
        try:
            text = path.read_text()
            before = tomllib.loads(text)
        except (OSError, ValueError) as exc:
            raise SetupError(f"{path} cannot be read: {exc}") from exc
        expected = copy.deepcopy(before)
        container = expected["targets"][machine].get("container")
        if not isinstance(container, dict):
            raise SetupError(f"'{machine}' has no [container] in {path}.")
        wanted = {k: v for k, v in values.items() if v is not None}
        for key in values:
            container.pop(key, None)
        container.update(wanted)
        lines = text.split("\n")
        slurm._put(lines, slurm.header(machine, ("container",)), wanted, set(values))
        new = "\n".join(lines).rstrip("\n") + "\n"
        try:
            safe = tomllib.loads(new) == expected
        except ValueError:
            safe = False
        if not safe:
            raise SetupError(f"{path} could not be edited safely; change [container] there.")
        ssh_config._write(path, new, path.stat().st_mode & 0o777)
        return text

    def _edit_environments(self, files: GatewayFiles, machine: str, change: Any) -> str:
        """Change the machine's environment tables through ``change(tables, lines) -> lines``,
        which edits ``tables`` to what the new lines must parse to. The new text replaces the
        file (atomically, keeping its mode) only when it parses to exactly the old content with
        that one change. Returns the old text."""
        path = self.environment_file(files, machine)
        try:
            text = path.read_text()
            before = tomllib.loads(text)
        except (OSError, ValueError) as exc:
            raise SetupError(f"{path} cannot be read: {exc}") from exc
        expected = copy.deepcopy(before)
        target = expected["targets"][machine]
        tables = target.setdefault("environments", {})
        lines = change(tables, text.splitlines())
        if not tables:
            del target["environments"]
        new = "\n".join(lines).rstrip("\n") + "\n"
        try:
            safe = tomllib.loads(new) == expected
        except ValueError:
            safe = False
        if not safe:
            raise SetupError(f"{path} could not be edited safely; change its environments there.")
        ssh_config._write(path, new, path.stat().st_mode & 0o777)
        return text

    # ------------------------------------------------------------------ job profiles

    def set_job_profile(
        self,
        files: GatewayFiles,
        machine: str,
        env: str | None,
        name: str,
        options: dict[str, Any] | None,
    ) -> str:
        """Write ``job-profiles.<name>`` of the machine (``env`` None) or of one of its
        environments, with exactly ``options`` (None removes it). Written only when the result
        parses to the old content with exactly that change; returns the old text for
        ``restore_environments``. The caller reloads the gateway."""
        path = self.environment_file(files, machine)
        try:
            text = path.read_text()
            before = tomllib.loads(text)
        except (OSError, ValueError) as exc:
            raise SetupError(f"{path} cannot be read: {exc}") from exc
        expected = copy.deepcopy(before)
        owner = expected["targets"][machine]
        if env is not None:
            owner = (owner.get("environments") or {}).get(env)
            if not isinstance(owner, dict):
                raise SetupError(f"'{machine}' has no environment '{env}' in {path}.")
        profiles = owner.setdefault("job-profiles", {})
        if options is None:
            if name not in profiles:
                raise SetupError(f"There is no job profile '{name}' to remove.")
            del profiles[name]
        else:
            profiles[name] = dict(options)
        if not profiles:
            del owner["job-profiles"]
        unit = ("environments", env) if env is not None else ()
        head = slurm.header(machine, (*unit, "job-profiles", name))
        lines = text.splitlines()
        start = next((i for i, line in enumerate(lines) if line.strip() == head), None)
        body = [f"{slurm.key(k)} = {slurm.value_text(v)}" for k, v in (options or {}).items()]
        if start is not None:
            end = _next_header(lines, start)
            if options is None:
                while start and not lines[start - 1].strip():
                    start -= 1
                lines[start:end] = [""] if start and end < len(lines) else []
            else:
                tail = end
                while tail > start + 1 and not lines[tail - 1].strip():
                    tail -= 1
                lines[start + 1 : tail] = body
        elif options is not None:
            at = _profile_place(lines, machine, env)
            while at and not lines[at - 1].strip():
                at -= 1
            after = lines[at:]
            while after and not after[0].strip():
                after = after[1:]
            lines = [*lines[:at], "", head, *body, *([""] if after else []), *after]
        new = "\n".join(lines).rstrip("\n") + "\n"
        try:
            safe = tomllib.loads(new) == expected
        except ValueError:
            safe = False
        if not safe:
            raise SetupError(
                f"{path} could not be edited safely (its job profiles are written in a way the "
                "dashboard does not change); change them there."
            )
        ssh_config._write(path, new, path.stat().st_mode & 0o777)
        return text

    # ------------------------------------------------------------------ Slurm

    def slurm_table(self, files: GatewayFiles, machine: str) -> dict[str, Any]:
        """The machine's target table as its own file has it."""
        path = self.environment_file(files, machine)
        try:
            return tomllib.loads(path.read_text())["targets"][machine]
        except (OSError, ValueError, KeyError) as exc:
            raise SetupError(f"{path} cannot be read: {exc}") from exc

    def set_slurm(self, files: GatewayFiles, machine: str, settings: Any) -> str:
        """Write where the machine's containers run and its Slurm settings (``[node]``,
        ``[allocation]``, ``[slurm.*]``, two keys of ``[bundle]``) into its own file. Written
        only when the result parses to the old content with exactly that change; returns the old
        text for ``restore_environments``. The caller reloads the gateway."""
        path = self.environment_file(files, machine)
        try:
            text = path.read_text()
            before = tomllib.loads(text)
        except (OSError, ValueError) as exc:
            raise SetupError(f"{path} cannot be read: {exc}") from exc
        raw = before["targets"][machine]
        if not isinstance(raw.get("bundle"), dict) or not isinstance(raw.get("container"), dict):
            raise SetupError(
                f"'{machine}' has no [container] and [bundle] in {path}: the gateway could not "
                "run its containers in Slurm jobs."
            )
        plan = slurm.tables(raw, settings)
        self._write_tables(path, text, before, machine, plan, slurm_off=not settings.jobs)
        return text

    def set_setup_lines(self, files: GatewayFiles, machine: str, lines: list[str]) -> str:
        """Write ``[bundle] provision-env`` of a machine that has no such lines yet, into its own
        file; nothing else changes. Returns the old text for ``restore_environments``; the caller
        reloads the gateway."""
        path = self.environment_file(files, machine)
        try:
            text = path.read_text()
            before = tomllib.loads(text)
        except (OSError, ValueError) as exc:
            raise SetupError(f"{path} cannot be read: {exc}") from exc
        bundle = before["targets"][machine].get("bundle")
        if not isinstance(bundle, dict):
            raise SetupError(f"'{machine}' has no [bundle] in {path}.")
        if bundle.get("provision-env"):
            raise SetupError(f"'{machine}' has setup lines in {path} already.")
        plan = [(("bundle",), {"provision-env": lines}, {"provision-env"})]
        self._write_tables(path, text, before, machine, plan, slurm_off=False)
        return text

    @staticmethod
    def _write_tables(
        path: Path, text: str, before: dict[str, Any], machine: str, plan: list, slurm_off: bool
    ) -> None:
        """Set the tables of ``plan`` in the machine's file, only when the result parses to the
        old content with exactly that change."""
        new_lines = slurm.write(text.splitlines(), machine, plan, slurm_off=slurm_off)
        new = "\n".join(new_lines).rstrip("\n") + "\n"
        try:
            safe = tomllib.loads(new) == slurm.expected(before, machine, plan)
        except ValueError:
            safe = False
        if not safe:
            raise SetupError(
                f"{path} could not be edited safely (its tables are written in a way the "
                "dashboard does not change); change them there."
            )
        if new != text:
            ssh_config._write(path, new, path.stat().st_mode & 0o777)

    # ------------------------------------------------------------------ steps

    @staticmethod
    def _check_config(files: GatewayFiles) -> None:
        try:
            _load_merged(files.config)
        except (OSError, ValueError) as exc:
            raise SetupError(f"{files.config} cannot be read: {exc}") from exc

    def _install_package(self, force: bool = False) -> None:
        source = mounts.source_spec()
        stamp = self.venv / ".agentdash-source"
        if not force and stamp.is_file() and stamp.read_text() == source:
            return
        try:
            spec = mounts._resolve_source(source)
        except FileNotFoundError as exc:
            raise SetupError(str(exc)) from exc
        self._run([sys.executable, "-m", "venv", str(self.venv)])
        pip = [self._python, "-m", "pip", "--disable-pip-version-check", "install", "--quiet"]
        self._run([*pip, *(["--force-reinstall"] if force else []), spec])
        stamp.write_text(source)

    @staticmethod
    def _target_file(files: GatewayFiles, name: str) -> Path:
        return files.directory / "systems" / f"{name}.toml"

    @staticmethod
    def _use_own_ssh_config(files: GatewayFiles) -> None:
        try:
            ssh_config.create(files)
            ssh_config.activate(files)
        except (OSError, ValueError) as exc:
            raise SetupError(str(exc)) from exc

    def _active_unit(self) -> str:
        """The service the gateway runs as; a gateway started by hand cannot be restarted."""
        for unit in (UNIT, USER_UNIT):
            argv = ["systemctl", "--user", "is-active", "--quiet", unit]
            if self._run(argv, check=False).returncode == 0:
                return unit
        raise SetupError(
            "The first host entered by hand needs a restart of the gateway, but it does not run "
            f"as a service ({UNIT}). Add the host to your SSH configuration and use its name."
        )

    @staticmethod
    def _check_key(key: Path) -> None:
        if key.suffix == ".pub":
            raise SetupError(f"{key} is a public key; give the private key file.")
        if key.is_dir() or not (key.exists() or key.parent.is_dir()):
            raise SetupError(f"The container key cannot be created at {key}.")

    @staticmethod
    def _check_login_key(identity_file: str) -> None:
        """Only whether the file is there: the dashboard never opens the user's keys."""
        if not identity_file:
            return
        path = Path(identity_file).expanduser()
        if path.suffix == ".pub":
            raise SetupError(f"{path} is a public key; give the private key file.")
        if not path.is_file():
            raise SetupError(f"There is no key file at {path}.")

    def _make_key(self, key: Path) -> None:
        """The gateway's identity for the containers it builds, never the user's own key."""
        if key.exists():
            return
        self._run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "computeMCP-gateway"]
            + ["-f", str(key)]
        )

    def _unit_text(self, config: Path) -> str:
        def quote(value: Path) -> str:
            text = str(value).replace("\\", "\\\\").replace('"', '\\"')
            return '"' + text.replace("%", "%%").replace("$", "$$") + '"'

        return (
            "# Written by agentDashboard (Bridge: set up computeMCP).\n"
            "[Unit]\n"
            "Description=computeMCP gateway for agentDashboard\n\n"
            "[Service]\n"
            f"ExecStart={quote(self.venv / 'bin' / 'computeMCP-gateway')} "
            f"--config {quote(config)} --no-console\n"
            "ExecReload=/bin/kill -HUP $MAINPID\n"
            "Restart=on-failure\n"
            "RestartSec=3\n"
            "NoNewPrivileges=true\n"
            "PrivateTmp=true\n\n"
            "[Install]\n"
            "WantedBy=default.target\n"
        )

    @property
    def _python(self) -> str:
        return str(self.venv / "bin" / "python")

    def _script(self, script: str, args: dict[str, Any]) -> None:
        self._run([self._python, "-c", script], stdin=json.dumps(args))

    @staticmethod
    def _run(
        argv: list[str], stdin: str | None = None, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        try:
            done = subprocess.run(
                argv,
                input=stdin if stdin is not None else "",
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
        except FileNotFoundError as exc:
            raise SetupError(f"{argv[0]} is not installed on this host.") from exc
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SetupError(f"{Path(argv[0]).name} failed: {exc}") from exc
        if check and done.returncode:
            reason = (done.stderr.strip() or done.stdout.strip())[-600:]
            raise SetupError(f"{Path(argv[0]).name} failed: {reason}")
        return done


# ---------------------------------------------------------------------- environment blocks

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _key(name: str) -> str:
    return name if _BARE.match(name) else json.dumps(name)


def _environment_header(machine: str, slug: str) -> str:
    return f"[targets.{_key(machine)}.environments.{_key(slug)}]"


# What the dashboard sets in an environment's table; computeMCP refuses any other key but
# ``host_key_sha256`` and ``node_info``, which are left to the file.
ENVIRONMENT_KEYS = (
    "image",
    "gpus",
    "idle_stop",
    "cpus",
    "memory",
    "docker-args",
    "host-home",
    "auto_connect",
    "sandbox",
    "build-location",
)


def _value_lines(values: dict[str, Any]) -> list[str]:
    for key in values:
        if key not in ENVIRONMENT_KEYS:
            raise SetupError(f"An environment cannot set '{key}' from the dashboard.")
    return [f"{key} = {slurm.value_text(value)}" for key, value in values.items()]


def _next_header(lines: list[str], start: int) -> int:
    return next(
        (i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")),
        len(lines),
    )


def _profile_place(lines: list[str], machine: str, env: str | None) -> int:
    """Where a new job profile table goes: after the environment's block and its tables, or, for
    the machine, before its environments (else at the end)."""
    if env is None:
        envs = slurm.header(machine, ("environments",))[:-1] + "."
        return next(
            (i for i, line in enumerate(lines) if line.strip().startswith(envs)), len(lines)
        )
    own = _environment_header(machine, env)
    inside = own[:-1] + "."
    start = next((i for i, line in enumerate(lines) if line.strip() == own), None)
    if start is None:
        raise SetupError(f"The environment '{env}' of '{machine}' is not written as {own}.")
    end = _next_header(lines, start)
    while end < len(lines) and lines[end].strip().startswith(inside):
        end = _next_header(lines, end)
    return end


def _block(
    lines: list[str], machine: str, slug: str, tables: dict[str, Any], family: bool = False
) -> tuple[int, int]:
    """Line range of the environment's block: its header up to the next table header; with
    ``family`` also the tables inside it (its job profiles) that follow."""
    if slug not in tables:
        raise SetupError(f"'{machine}' has no environment '{slug}'.")
    header = _environment_header(machine, slug)
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == header)
    except StopIteration:
        raise SetupError(
            f"The environment '{slug}' of '{machine}' is not written as {header}; "
            "change it by hand."
        ) from None
    end = _next_header(lines, start)
    inside = header[:-1] + "."
    while family and end < len(lines) and lines[end].strip().startswith(inside):
        end = _next_header(lines, end)
    return start, end
