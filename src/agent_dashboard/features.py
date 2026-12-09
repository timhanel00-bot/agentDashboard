"""Automatic discovery of feature packages.

Every module named ``feature`` anywhere under ``agent_dashboard`` (``graph/feature.py``,
``runtime/terok/feature.py``, ...) is a feature. It may define any of:

``router``            a FastAPI ``APIRouter``; routes use full paths (``/api/...``)
``register(services)``  sync; runs while the app is built, after the core services exist and
                        before startup. Register runtimes, event subscriptions, hooks, services.
``async startup(services)``   runs at app startup (in module-name order)
``async shutdown(services)``  runs at app shutdown (reverse order)
``background_tasks``  list of ``async fn(services)``; started after startup, cancelled at
                        shutdown. Loop forever with your own sleep.

Tables are discovered separately from ``tables.py`` modules (see ``agent_dashboard.store``).
Nobody edits ``app.py`` to add a feature.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from dataclasses import dataclass
from types import ModuleType

import agent_dashboard

log = logging.getLogger(__name__)


@dataclass
class Feature:
    name: str
    module: ModuleType

    @property
    def router(self):
        return getattr(self.module, "router", None)

    def hook(self, name: str):
        return getattr(self.module, name, None)

    @property
    def background_tasks(self) -> list:
        return list(getattr(self.module, "background_tasks", []) or [])


def discover_features(exclude: set[str] | None = None) -> list[Feature]:
    """Import all ``agent_dashboard.**.feature`` modules, sorted by module name.

    ``exclude`` takes names like ``"runtime.terok"`` (the package path without the prefix).
    A feature that fails to import is logged and skipped (listed in ``FAILED`` and at
    ``/api/health``), so one package's work in progress does not break the others.
    """
    exclude = exclude or set()
    features: list[Feature] = []
    FAILED.clear()
    for info in pkgutil.walk_packages(
        agent_dashboard.__path__, "agent_dashboard.", onerror=_walk_error
    ):
        if info.name.rsplit(".", 1)[-1] != "feature":
            continue
        name = info.name.removeprefix("agent_dashboard.").removesuffix(".feature")
        if name in exclude:
            continue
        try:
            module = importlib.import_module(info.name)
        except Exception as exc:
            log.exception("feature %s failed to import; skipped", name)
            FAILED[name] = f"{type(exc).__name__}: {exc}"
            continue
        features.append(Feature(name=name, module=module))
    return sorted(features, key=lambda f: f.name)


FAILED: dict[str, str] = {}


def _walk_error(name: str) -> None:
    log.error("could not import package %s while discovering features", name)
    FAILED[name.removeprefix("agent_dashboard.")] = "package import failed"
