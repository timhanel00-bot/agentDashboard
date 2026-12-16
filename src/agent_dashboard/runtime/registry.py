from __future__ import annotations

from agent_dashboard.runtime.base import AgentRuntime, RuntimeInfo


class UnknownRuntime(KeyError):
    pass


class RuntimeRegistry:
    """Runtimes by name. A runtime package registers itself from its ``feature.py``::

    def register(services):
        services.runtimes.register(MyRuntime(services.config))
    """

    def __init__(self, default: str = "terok") -> None:
        self._runtimes: dict[str, AgentRuntime] = {}
        self.preferred_default = default

    def register(self, runtime: AgentRuntime) -> None:
        self._runtimes[runtime.name] = runtime

    def get(self, name: str) -> AgentRuntime:
        try:
            return self._runtimes[name]
        except KeyError:
            raise UnknownRuntime(name) from None

    def names(self) -> list[str]:
        return list(self._runtimes)

    @property
    def default(self) -> str:
        preferred = self._runtimes.get(self.preferred_default)
        if preferred is not None and preferred.describe().available:
            return self.preferred_default
        return "fake" if "fake" in self._runtimes else next(iter(self._runtimes), "fake")

    def describe(self) -> list[RuntimeInfo]:
        """The runtimes to choose from. The fake runtime (scripted replies) is offered only when
        terok is off (``--fake``, ``TEROK_PYTHON=``) or unavailable; it stays registered, so
        agents that were made on it keep working."""
        infos = []
        terok = self._runtimes.get("terok")
        hide_fake = terok is not None and terok.describe().available
        for name, runtime in self._runtimes.items():
            if name == "fake" and hide_fake:
                continue
            info = runtime.describe()
            info.default = name == self.default
            infos.append(info)
        return infos
