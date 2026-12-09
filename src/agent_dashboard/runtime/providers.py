"""Providers available to dashboard agents."""

import json
from pathlib import Path

from pydantic import Field, TypeAdapter

from agent_dashboard.domain.base import DomainModel


class Provider(DomainModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")
    name: str = Field(min_length=1, max_length=80)


BUILTINS = {
    "claude": "Claude Code",
    "claude-api": "Claude API",
    "codex": "Codex",
    "opencode": "OpenCode",
}
_custom = TypeAdapter(list[Provider])


class Providers:
    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self) -> dict[str, Provider]:
        providers = {key: Provider(id=key, name=name) for key, name in BUILTINS.items()}
        try:
            data = self.path.read_text("utf-8")
        except FileNotFoundError:
            return providers
        providers.update((provider.id, provider) for provider in _custom.validate_json(data))
        return providers

    def add(self, provider: Provider) -> None:
        providers = self.all()
        if provider.id in providers:
            raise ValueError(f"Provider {provider.id!r} already exists.")
        providers[provider.id] = provider
        data = [item.model_dump() for key, item in providers.items() if key not in BUILTINS]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.path)
