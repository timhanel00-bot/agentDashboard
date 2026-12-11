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

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

from agent_dashboard.bridge import mounts, ssh_config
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


class SetupError(Exception):
    """A setup step failed; the message is for the user."""


class RestartNeeded(Exception):
    """The gateway must restart first, and the user has not agreed to that yet."""


class HostSetup:
    def __init__(self, state_dir: Path) -> None:
        self.venv = state_dir / "compute-gateway" / "venv"
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        self.unit = Path(base) / "systemd" / "user" / UNIT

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
            known = {n.lower() for n in files.targets()}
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

    # ------------------------------------------------------------------ steps

    @staticmethod
    def _check_config(files: GatewayFiles) -> None:
        try:
            _load_merged(files.config)
        except (OSError, ValueError) as exc:
            raise SetupError(f"{files.config} cannot be read: {exc}") from exc

    def _install_package(self) -> None:
        source = mounts.source_spec()
        stamp = self.venv / ".agentdash-source"
        if stamp.is_file() and stamp.read_text() == source:
            return
        try:
            spec = mounts._resolve_source(source)
        except FileNotFoundError as exc:
            raise SetupError(str(exc)) from exc
        self._run([sys.executable, "-m", "venv", str(self.venv)])
        self._run(
            [self._python, "-m", "pip", "--disable-pip-version-check", "install", "--quiet", spec]
        )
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
