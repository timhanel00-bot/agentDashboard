"""Finding Apptainer on a host: the script runs in a local bash against fake installations, and
the service writes what it finds, once, without touching lines that exist. No ssh."""

from __future__ import annotations

import shutil
import subprocess

import pytest
from tests.bridge.test_environments import make_env

from agent_dashboard.bridge import runtime_search
from agent_dashboard.bridge.gateway import GatewayError, GatewayFiles, TargetConfig
from agent_dashboard.bridge.models import RuntimeSearch

MODULES = """
module() {
    case "$*" in
        "load $SITE_MODULE") echo loading; PATH="$SITE_BIN:$PATH" ;;
        "-t avail apptainer")
            printf '%s\\n' "/site/modules:" "apptainer/1.3.4" "apptainer/1.2.5 (D)" \\
                "tools/apptainer/1.4.0" 'apptainer/$(touch x)' "my-apptainer-data" >&2 ;;
        *) echo "no such module" >&2; return 1 ;;
    esac
}
"""


class Host:
    """A fake host: a root directory for the fixed places, a home, and a PATH with nothing but
    what the script needs."""

    def __init__(self, tmp_path):
        self.root, self.home = tmp_path / "root", tmp_path / "me"
        self.bin = tmp_path / "bin"
        for path in (self.root, self.home, self.bin):
            path.mkdir()
        for tool in ("bash", "timeout", "head"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.env = {"PATH": str(self.bin), "HOME": str(self.home)}

    def put(self, path, text, mode=0o755):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)

    def apptainer(self, folder, version="1.3.4-1.el8"):
        self.put(folder / "apptainer", f"#!/bin/sh\necho apptainer version {version}\n")

    def modules(self, init="etc/profile.d/lmod.sh", name="apptainer"):
        self.apptainer(self.root / "site/bin")
        self.env |= {"SITE_BIN": str(self.root / "site/bin"), "SITE_MODULE": name}
        self.put(self.root / init, MODULES, 0o644)

    def search(self) -> RuntimeSearch:
        text = runtime_search.script("agentdash-mark", str(self.root))
        done = subprocess.run(
            [self.bin / "bash", "-s"], input=text, capture_output=True, text=True, env=self.env
        )
        result = runtime_search.parse(done.stdout, "agentdash-mark")
        assert result is not None, done.stderr
        return result

    def works(self, lines) -> bool:
        """The lines, evaluated as the gateway's helper does."""
        code = 'set -euo pipefail; while IFS= read -r L; do eval "$L"; done; apptainer --version'
        return not subprocess.run(
            [self.bin / "bash", "-c", code], input="\n".join(lines) + "\n", text=True, env=self.env
        ).returncode


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


def test_on_the_path_and_in_usual_places(host):
    old = host.root / "opt/apptainer/bin"
    host.apptainer(old, version="0.9.0")  # too old: the next place wins
    host.apptainer(host.home / "bin")
    found = host.search()
    assert (found.source, found.version) == ("folder", "1.3.4-1.el8")
    assert found.lines == [f"export PATH={host.home}/bin:$PATH"] and host.works(found.lines)
    host.apptainer(host.bin)
    found = host.search()
    assert (found.source, found.lines) == ("path", [])


def test_module_systems(host):
    # A login shell that talks, an init file that fails under set -e, then one that works.
    host.put(host.home / ".bash_profile", "echo Welcome; echo agentdash-mark; module avail\n")
    host.put(host.root / "etc/profile.d/lmod.sh", "false\n" + MODULES, 0o644)
    host.modules("usr/share/modules/init/bash")
    found = host.search()
    init = host.root / "usr/share/modules/init/bash"
    assert found.source == "module" and found.searched == ["path"]
    assert found.lines == [f"source {init}", "module load apptainer >&2"]
    assert host.works(found.lines)
    # Names that are not plain never come back.
    assert found.modules == ["apptainer/1.3.4", "apptainer/1.2.5", "tools/apptainer/1.4.0"]


def test_module_under_another_name_and_from_the_login_shell(host):
    host.modules("sw/lmod/init/bash", name="tools/apptainer/1.4.0")
    host.put(host.home / ".bash_profile", f"export LMOD_PKG={host.root}/sw/lmod\n")
    found = host.search()
    assert found.lines[1] == "module load tools/apptainer/1.4.0 >&2" and host.works(found.lines)


def test_spack(host):
    spack = host.root / "opt/spack"
    host.apptainer(host.root / "store/bin")
    host.put(spack / "bin/spack", '#!/bin/sh\n[ "$1" = find ] && echo apptainer\n')
    host.put(
        spack / "share/spack/setup-env.sh",
        'spack() { [ "$*" = "load --first apptainer" ] && PATH="'
        + f'{host.root}/store/bin:$PATH"; }}',
        0o644,
    )
    found = host.search()
    assert found.source == "spack" and found.searched == ["path", "module"]
    assert found.lines[1] == "spack load --first apptainer >&2" and host.works(found.lines)


def test_nothing_found(host):
    host.put(host.bin / "sbatch", "#!/bin/sh\n")
    host.put(host.root / "etc/profile.d/modules.sh", "module() { return 1; }\n", 0o644)
    found = host.search()
    assert found.source == "" and found.searched == ["path", "module", "spack"]
    assert found.tried == [f"{host.root}/etc/profile.d/modules.sh"]
    assert found.slurm and not found.docker


def test_odd_answers_are_dropped():
    def said(*words):
        return runtime_search.parse("".join(f"m {w}\n" for w in ("start", *words)), "m")

    assert runtime_search.parse("Welcome\nfound path\n", "m") is None
    for answer in (
        "found module /etc/x.sh apptainer;id",
        "found module /etc/$(id).sh apptainer",
        "found module /etc/../x.sh apptainer",
        "found folder relative/bin",
        "found folder /opt/a b",
        "found spack /opt/spack --first --now",
    ):
        result = said(answer)
        assert (result.source, result.lines) == ("", []) and result.problem, answer
    assert said("module apptainer/1;x", "module -r/apptainer", "module apptainer/1").modules == [
        "apptainer/1"
    ]


def test_ssh_never_asks_and_checks_the_confirmed_key(tmp_path):
    files = GatewayFiles(tmp_path)
    files.config.write_text('[ssh]\nconfig = "/cfg/ssh_config"\n')
    pin = "SHA256:" + "a" * 43
    argv = runtime_search.ssh_argv(files, TargetConfig("x", host="gpu", host_pin=pin))
    assert argv[:3] == ["ssh", "-F", "/cfg/ssh_config"] and argv[-3:] == ["--", "gpu", "bash -s"]
    assert "BatchMode=yes" in argv and any(a.startswith("KnownHostsCommand=") for a in argv)
    assert not any("KnownHosts" in a for a in runtime_search.ssh_argv(files, TargetConfig("x")))


# ------------------------------------------------------------------------------- the service

LINES = ["source /etc/profile.d/lmod.sh", "module load apptainer >&2"]


@pytest.fixture
def hal(client, tmp_path):
    """The machine ``hal`` with Apptainer, a gateway that finds it only with setup lines (and
    with ``needs`` met), and a search that finds ``answer``."""
    _, gateway, bridge = make_env(client, tmp_path)
    path = gateway.files.directory / "systems" / "hal.toml"
    path.write_text(path.read_text().replace('"docker"', '"apptainer"'))
    connect, env = gateway.connect, {"gateway": gateway, "path": path, "searches": 0}
    env["answer"] = RuntimeSearch(source="module", lines=LINES)

    async def picky(target, factor=None):
        if not gateway.files.targets()["hal"].setup_lines or env.get("broken"):
            gateway.calls.append(("connect", target, factor))
            gateway.routes[target].update(state="failed", last_error="apptainer not found.")
            raise GatewayError(502, "exit 1: apptainer not found.")
        return await connect(target, factor)

    async def search(files, cfg):
        env["searches"] += 1
        return env["answer"].model_copy()

    gateway.connect, bridge.search_host = picky, search
    env["connects"] = lambda: sum(c[0] == "connect" for c in gateway.calls)
    return env


def test_a_failed_connect_searches_saves_and_tries_once_more(client, hal):
    rosi = hal["path"].with_name("rosi.toml").read_text()
    r = client.post("/api/bridges/hal/connect", json={})
    assert r.status_code == 200 and r.json()["route"] == "connected", r.text
    assert r.json()["setup_lines"] == LINES and r.json()["apptainer"]["written"]
    assert (hal["searches"], hal["connects"]()) == (1, 2)
    assert hal["path"].with_name("rosi.toml").read_text() == rosi


def test_never_more_than_one_retry_and_one_search(client, hal):
    hal["broken"] = True  # the lines do not help
    for _ in range(2):
        r = client.post("/api/bridges/hal/connect", json={})
        assert r.status_code == 409 and "apptainer not found" in r.text
    assert (hal["searches"], hal["connects"]()) == (1, 3)  # the second click: one attempt
    client.post("/api/bridges/hal/apptainer")
    assert hal["searches"] == 2  # the user asked


def test_existing_lines_stay(client, hal):
    hal["broken"] = True
    mine = hal["path"].read_text().replace("[targets.hal.bundle]\n", MINE)
    hal["path"].write_text(mine)
    assert client.post("/api/bridges/hal/connect", json={}).status_code == 409
    assert hal["path"].read_text() == mine and hal["connects"]() == 1
    machine = next(b for b in client.get("/api/bridges").json() if b["id"] == "hal")
    assert machine["apptainer"]["lines"] == LINES and not machine["apptainer"]["written"]


MINE = '[targets.hal.bundle]\nprovision-env = ["export PATH=/my/own:$PATH"]  # mine\n'


def test_nothing_found_changes_nothing(client, hal):
    hal["answer"] = RuntimeSearch(searched=["path", "module", "spack"])
    before = hal["path"].read_text()
    assert client.post("/api/bridges/hal/connect", json={}).status_code == 409
    assert hal["path"].read_text() == before and (hal["searches"], hal["connects"]()) == (1, 1)


def test_switching_to_apptainer_in_the_editor_searches(client, hal):
    name = "systems/hal.toml"
    hal["path"].write_text(hal["path"].read_text().replace('"apptainer"', '"docker"'))
    client.app.state.services.get("bridge")._info = None
    for runtime in ('"docker"', '"apptainer"'):
        file = client.get("/api/compute/config/file", params={"name": name}).json()
        body = {"name": name, "hash": file["hash"]}
        body["text"] = "# seen\n" + file["text"].replace('"docker"', runtime)
        client.app.state.services.get("bridge").host.check_config = lambda *_: ""
        r = client.put("/api/compute/config/file", json=body)
        assert r.status_code == 200 and r.json()["saved"], r.text
    assert client.post("/api/bridges/hal/apptainer").json()["lines"] == LINES
    assert hal["path"].read_text().count("provision-env") == 1
