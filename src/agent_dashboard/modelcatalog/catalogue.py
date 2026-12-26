"""The model catalogue (PLAN.md 11.11): per vendor (agent CLI) its models and their effort stages.

Merged in this order, a later source winning per model id:

1. ``builtin.yml`` beside this module (shipped, only checked entries),
2. the user's ``<config>/models.yml`` (same schema),
3. what live sessions reported (``<state>/models-learned.json``): the models a session's CLI
   offers and the effort stages of the model it ran, so the list corrects itself after the
   first real start.

The catalogue never lists the CLI default; the UI offers it and "Other..." (free text) itself.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.runtime.base import ModelReport

log = logging.getLogger(__name__)

BUILTIN_FILE = Path(__file__).with_name("builtin.yml")

Source = Literal["builtin", "user", "session"]


class EffortStage(DomainModel):
    id: str
    label: str


class CatalogueModel(DomainModel):
    id: str
    label: str
    # Stages the model accepts, lowest first; empty: the model has no effort setting.
    efforts: list[EffortStage] = Field(default_factory=list)
    # Where the entry (its efforts included) last came from.
    source: Source = "builtin"


class Vendor(DomainModel):
    # The agent CLI (``AgentNode.agent_cli``).
    id: str
    name: str
    models: list[CatalogueModel] = Field(default_factory=list)
    # Stages offered while the model is the CLI default.
    default_efforts: list[EffortStage] = Field(default_factory=list)


class ModelCatalogue(DomainModel):
    vendors: list[Vendor]
    # Files that could not be read (path -> error); their entries are left out.
    errors: dict[str, str] = Field(default_factory=dict)


def stage_label(stage: str) -> str:
    """``xhigh`` -> ``Xhigh``, ``extra_high`` -> ``Extra High`` (as the adapters name them)."""
    return " ".join(p[:1].upper() + p[1:] for p in stage.replace("-", "_").split("_") if p)


def _stage(value: Any) -> EffortStage:
    if isinstance(value, dict):
        return EffortStage(
            id=str(value["id"]), label=str(value.get("label") or stage_label(value["id"]))
        )
    return EffortStage(id=str(value), label=stage_label(str(value)))


class _FileModel(BaseModel):
    id: str
    label: str | None = None
    efforts: list[Any] | None = None


class _FileVendor(BaseModel):
    name: str | None = None
    default_efforts: list[Any] | None = None
    models: list[_FileModel] = Field(default_factory=list)


class _File(BaseModel):
    vendors: dict[str, _FileVendor] = Field(default_factory=dict)

    @field_validator("vendors", mode="before")
    @classmethod
    def _none_is_empty(cls, value: Any) -> Any:
        return value or {}


def _read_yaml(path: Path) -> _File | None:
    if not path.is_file():
        return None
    return _File.model_validate(yaml.safe_load(path.read_text("utf-8")) or {})


class _Builder:
    def __init__(self) -> None:
        self.vendors: dict[str, Vendor] = {}

    def vendor(self, vendor_id: str) -> Vendor:
        if vendor_id not in self.vendors:
            self.vendors[vendor_id] = Vendor(id=vendor_id, name=vendor_id)
        return self.vendors[vendor_id]

    def model(
        self,
        vendor: Vendor,
        model_id: str,
        label: str | None,
        efforts: list[EffortStage] | None,
        source: Source,
    ) -> None:
        existing = next((m for m in vendor.models if m.id == model_id), None)
        if existing is None:
            vendor.models.append(
                CatalogueModel(
                    id=model_id, label=label or model_id, efforts=efforts or [], source=source
                )
            )
            return
        if label:
            existing.label = label
        if efforts is not None:
            existing.efforts = efforts
            existing.source = source

    def add_file(self, data: _File, source: Source) -> None:
        for vendor_id, entry in data.vendors.items():
            vendor = self.vendor(vendor_id)
            if entry.name:
                vendor.name = entry.name
            if entry.default_efforts is not None:
                vendor.default_efforts = [_stage(s) for s in entry.default_efforts]
            for model in entry.models:
                efforts = None if model.efforts is None else [_stage(s) for s in model.efforts]
                self.model(vendor, model.id, model.label, efforts, source)


class Catalogue:
    """Reads the files on every call, so edits to ``models.yml`` show up without a restart."""

    def __init__(
        self, user_file: Path, learned_file: Path, builtin_file: Path = BUILTIN_FILE
    ) -> None:
        self.user_file = user_file
        self.learned_file = learned_file
        self.builtin_file = builtin_file
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ reading

    def get(self) -> ModelCatalogue:
        builder = _Builder()
        errors: dict[str, str] = {}
        for path, source in ((self.builtin_file, "builtin"), (self.user_file, "user")):
            try:
                data = _read_yaml(path)
            except (OSError, yaml.YAMLError, ValidationError, KeyError) as exc:
                errors[str(path)] = str(exc)
                log.warning("model catalogue %s skipped: %s", path, exc)
                continue
            if data is not None:
                builder.add_file(data, source)  # type: ignore[arg-type]
        for vendor_id, learned in self._learned().items():
            vendor = builder.vendor(vendor_id)
            for model in learned.get("models", []):
                builder.model(vendor, model["id"], model.get("label"), None, "session")
            # Stages of a model the CLI no longer offers do not bring it back.
            offered = {m.id for m in vendor.models} if learned.get("models") else None
            for model_id, stages in learned.get("efforts", {}).items():
                if offered is not None and model_id not in offered:
                    continue
                builder.model(vendor, model_id, None, [_stage(s) for s in stages], "session")
            if "default_efforts" in learned:
                vendor.default_efforts = [_stage(s) for s in learned["default_efforts"]]
        return ModelCatalogue(vendors=list(builder.vendors.values()), errors=errors)

    def _learned(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.learned_file.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ learning

    def learn(self, vendor_id: str, report: ModelReport, chosen_model: str | None) -> None:
        """Remember what a session of ``vendor_id`` reported. ``chosen_model`` is the agent's
        model (None: the CLI default), whose stages the report's efforts are."""
        with self._lock:
            data = self._learned()
            entry = data.setdefault(vendor_id, {})
            if report.models:
                entry["models"] = [m.model_dump() for m in report.models]
            stages = [s.model_dump() for s in report.efforts]
            efforts = entry.setdefault("efforts", {})
            if report.current_model:
                efforts[report.current_model] = stages
            if chosen_model and chosen_model != report.current_model:
                efforts[chosen_model] = stages  # an alias such as "opus" runs a concrete id
            if chosen_model is None:
                entry["default_efforts"] = stages
            self.learned_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.learned_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), "utf-8")
            tmp.replace(self.learned_file)
