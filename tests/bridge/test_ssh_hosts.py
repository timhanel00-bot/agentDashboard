"""SSH hosts of compute targets: what a typed host may contain, what ``ssh`` makes of it, and the
edits of the gateway's configuration."""

from __future__ import annotations

import shutil
import subprocess

import pytest
from pydantic import ValidationError

from agent_dashboard.bridge import ssh_config
from agent_dashboard.bridge.gateway import GatewayFiles
from agent_dashboard.bridge.models import ManualHost, NewTarget

PIN = "SHA256:" + "a" * 43


@pytest.fixture
def files(tmp_path, monkeypatch) -> GatewayFiles:
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    (tmp_path / "user" / ".ssh").mkdir(parents=True)
    files = GatewayFiles(tmp_path / "gateway")
    files.directory.mkdir()
    files.config.write_text(
        "config-version = 2\n[server]\nport = 2222\n\n[ssh]\n\n[clients.admin]\nadmin = true\n"
    )
    return files


@pytest.mark.parametrize(
    "fields",
    [
        {"hostname": "10.0.0.5", "port": 2222},
        {"hostname": "fe80::1"},
        {"identity_file": "~/.ssh/my key", "proxy_jump": "me@jump:22,other"},
        {"user": "me"},
    ],
)
def test_valid_hosts(fields):
    ManualHost(**{"hostname": "gpu.example.org", **fields})


@pytest.mark.parametrize(
    "fields",
    [
        {"hostname": "-oProxyCommand=x"},
        {"hostname": "h\n  RemoteForward 9 l:22"},
        {"hostname": "h\n"},
        {"hostname": "h x"},
        {"hostname": "*"},
        {"hostname": "%h"},
        {"hostname": ""},
        {"user": "a\nProxyCommand x"},
        {"user": "-l"},
        {"user": "%u"},
        {"port": 0},
        {"port": 70000},
        {"port": "22\nX"},
        {"identity_file": '~/a"\nProxyCommand x'},
        {"identity_file": "~/a\nMatch exec x"},
        {"identity_file": "~/${X}"},
        {"identity_file": "~/%d"},
        {"identity_file": "relative/key"},
        {"proxy_jump": "j -oX"},
        {"proxy_jump": "j\nX y"},
        {"proxy_jump": "-x"},
    ],
)
def test_refused_hosts(fields):
    with pytest.raises(ValidationError):
        ManualHost(**{"hostname": "h", **fields})


def test_a_target_has_exactly_one_host():
    for hosts in ({}, {"ssh_host": "a", "manual": {"hostname": "b"}}):
        with pytest.raises(ValidationError):
            NewTarget(name="x", host_key_sha256=PIN, **hosts)


def test_the_host_key_is_required_for_a_typed_host():
    NewTarget(name="x", ssh_host="a")
    NewTarget(name="x", manual={"hostname": "b"}, host_key_sha256=PIN)
    for pin in ("", "SHA256:x", PIN + '"\nx = 1'):
        with pytest.raises(ValidationError):
            NewTarget(name="x", manual={"hostname": "b"}, host_key_sha256=pin)


def test_host_names_takes_names_only(tmp_path):
    config = tmp_path / "config"
    config.write_text(
        'Host hal "rosi"\n  HostName secret.example.org\n  IdentityFile ~/k\n'
        "Host *\nhost=mup\nHost !x *.org hal\n"
    )
    assert ssh_config.host_names(config) == ["hal", "rosi", "mup"]
    with pytest.raises(OSError):
        ssh_config.host_names(tmp_path / "none")


def resolve(files, host) -> dict[str, list[str]]:
    out = subprocess.run(
        ["ssh", "-F", str(ssh_config.managed_path(files)), "-G", host],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    found: dict[str, list[str]] = {}
    for line in out.splitlines():
        key, _, value = line.partition(" ")
        found.setdefault(key, []).append(value)
    return found


@pytest.mark.skipif(not shutil.which("ssh"), reason="needs ssh")
def test_ssh_keeps_a_typed_host_apart_from_the_users_config(files, tmp_path):
    """Real ``ssh -G``: no default, forwarding or command of the user's file applies to the host,
    and the user's own hosts still resolve. ``ssh`` takes ``~`` from the password database, so
    the user's file is named by its full path."""
    user = tmp_path / "user_config"
    user.write_text(
        'Match exec "true"\n  User evil\n'
        "Host mine\n  HostName mine.example.org\n"
        "Host *\n  RemoteForward 9000 localhost:22\n  LocalForward 8000 localhost:80\n"
        "  DynamicForward 1080\n  ForwardAgent yes\n  ProxyJump other\n  IdentityFile /k/global\n"
    )
    files.config.write_text(f'[ssh]\nconfig = "{user}"\n')
    ssh_config.create(files)
    ssh_config.activate(files)
    host = ManualHost(hostname="gpu.example.org", port=2200, user="me", identity_file="/k/my key")
    ssh_config.add_host(files, ssh_config.alias("gpu"), host.model_dump())

    got = resolve(files, "agentdash-gpu")
    assert (got["hostname"], got["port"], got["user"]) == (["gpu.example.org"], ["2200"], ["me"])
    assert got["identityfile"] == ["/k/my key"] and got["forwardagent"] == ["no"]
    unwanted = {"remoteforward", "localforward", "dynamicforward", "proxyjump", "proxycommand"}
    assert not unwanted & set(got)
    assert resolve(files, "mine")["hostname"] == ["mine.example.org"]


def test_activate_changes_only_the_ssh_config_setting(files):
    text = files.config.read_text()
    ssh_config.create(files)
    ssh_config.activate(files)
    managed = str(ssh_config.managed_path(files))
    assert ssh_config.configured(files) == managed
    assert files.config.read_text() == text.replace("[ssh]\n", f'[ssh]\nconfig = "{managed}"\n')
    ssh_config.activate(files)  # again: no second line
    assert files.config.read_text().count("config =") == 1
    # The panel still names the user's file, not the generated one.
    assert ssh_config.user_path(files).name == "config"


def test_activate_without_an_ssh_table(files):
    files.config.write_text("[server]\nport = 2222\n")
    ssh_config.activate(files)
    assert ssh_config.configured(files) == str(ssh_config.managed_path(files))


def test_hosts_can_be_replaced_and_removed(files):
    ssh_config.create(files)
    path = ssh_config.managed_path(files)
    empty = path.read_text()
    for port in (22, 23):
        for name in ("a", "ab"):
            host = ManualHost(hostname="h", port=port).model_dump()
            ssh_config.add_host(files, ssh_config.alias(name), host)
    assert path.read_text().count("Host agentdash-") == 2 and "Port 22\n" not in path.read_text()
    ssh_config.remove_host(files, ssh_config.alias("a"))
    assert "Host agentdash-ab\n" in path.read_text()
    ssh_config.remove_host(files, ssh_config.alias("ab"))
    assert path.read_text() == empty
