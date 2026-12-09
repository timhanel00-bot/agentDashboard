"""Paths and settings.

State lives in ``$XDG_DATA_HOME/agentDashboard`` and config in ``$XDG_CONFIG_HOME/agentDashboard``.
``AGENT_DASHBOARD_HOME=<dir>`` overrides both: state goes to ``<dir>/state`` and config to
``<dir>/config``. Tests always set it.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8737
APP_NAME = "agentDashboard"

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    return Path(value) if value else Path.home() / fallback


@dataclass
class Config:
    state_dir: Path
    config_dir: Path
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    frontend_dist: Path = field(default_factory=lambda: PROJECT_ROOT / "frontend" / "dist")
    # Runtime used by the create dialog when the user picks none. Falls back to "fake" when the
    # named runtime is not registered.
    default_runtime: str = "terok"
    default_unrestricted: bool = False
    # Every agent is compacted at the end of a turn once its reported context reaches this many
    # tokens, whatever its own auto-compaction settings say; 0 turns the cap off.
    context_cap_tokens: int = 200_000

    @property
    def db_path(self) -> Path:
        return self.state_dir / "dashboard.db"

    @property
    def skills_dir(self) -> Path:
        return self.state_dir / "skills"

    @property
    def uploads_dir(self) -> Path:
        return self.state_dir / "uploads"

    @property
    def shared_dir(self) -> Path:
        """Host-owned folder every agent sees read-only (PLAN.md 7.1): skills, ``bin/anet``,
        link embeds. Agents cannot write there."""
        return self.state_dir / "shared"

    def project_dir(self, project_id: str) -> Path:
        """Host-owned files of one dashboard project (PLAN.md 11.3): ``shared/`` (mounted
        read-only at ``/agentdash``) and, for terok, ``upstream.git``."""
        return self.state_dir / "projects" / project_id

    @property
    def presets_dir(self) -> Path:
        return self.config_dir / "presets"

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.yml"

    def runtime_dir(self, runtime: str) -> Path:
        """Scratch directory a runtime may use for its own files."""
        return self.state_dir / "runtimes" / runtime

    def ensure_dirs(self) -> None:
        for path in (
            self.state_dir,
            self.config_dir,
            self.skills_dir,
            self.uploads_dir,
            self.shared_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def load_config(**overrides) -> Config:
    home = os.environ.get("AGENT_DASHBOARD_HOME")
    if home:
        state_dir = Path(home) / "state"
        config_dir = Path(home) / "config"
    else:
        state_dir = _xdg("XDG_DATA_HOME", ".local/share") / APP_NAME
        config_dir = _xdg("XDG_CONFIG_HOME", ".config") / APP_NAME
    cfg = Config(state_dir=state_dir, config_dir=config_dir)
    if cfg.config_file.is_file():
        settings = yaml.safe_load(cfg.config_file.read_text(encoding="utf-8"))
        if isinstance(settings, dict):
            cfg.default_unrestricted = settings.get("default_unrestricted") is True
    if os.environ.get("AGENT_DASHBOARD_DEFAULT_RUNTIME"):
        cfg.default_runtime = os.environ["AGENT_DASHBOARD_DEFAULT_RUNTIME"]
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}


def is_loopback_host(host: str) -> bool:
    """True for loopback host names or addresses, without port. ``[::1]`` is accepted."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
