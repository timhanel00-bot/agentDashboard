"""Writing user presets (PLAN.md section 6.2). The files of built-in ones are never touched."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import unicodedata
from collections.abc import Container
from pathlib import Path

import yaml
from pydantic import Field, field_validator

from agent_dashboard.presets.loader import ORDER_FILE, PresetFile
from agent_dashboard.presets.logo import MAX_LOGO_BYTES, MEDIA_TYPES, LogoKind

_CLI_FIELDS = ("agent_cli", "model")


class PresetWrite(PresetFile):
    """A user preset as the dashboard saves it. Leave out ``agent_cli`` and ``model``, or
    ``thinking``, for new agents to inherit them (groups, project, dashboard)."""

    name: str = Field(min_length=1, max_length=100)
    instructions: str = ""
    # Base64 of a PNG or SVG. Null removes the logo; left out, it stays as it is.
    logo: str | None = Field(None, max_length=MAX_LOGO_BYTES * 4 // 3 + 4)

    @field_validator("name", mode="before")
    @classmethod
    def one_line(cls, value: object) -> object:
        return " ".join(value.split()) if isinstance(value, str) else value


def preset_yml(preset: PresetWrite) -> str:
    """The content of ``preset.yml``: what differs from the defaults."""
    values = preset.model_dump(exclude={"instructions", "logo"}, exclude_defaults=True)
    if preset.model_fields_set & set(_CLI_FIELDS):
        # Named, also when it is the default: otherwise it would mean "as the project".
        values |= {field: getattr(preset, field) for field in _CLI_FIELDS}
    if "thinking" in preset.model_fields_set:
        values["thinking"] = preset.thinking
    return yaml.safe_dump(values, sort_keys=False, allow_unicode=True)


def free_id(name: str, taken: Container[str]) -> str:
    """A directory name made from the preset's name that is not ``taken``."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:50].strip("-") or "preset"
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def create(root: Path, preset_id: str, preset: PresetWrite, logo: tuple[LogoKind, bytes] | None):
    """Write the directory beside its place and move it there, so it appears whole."""
    root.mkdir(parents=True, exist_ok=True)
    staged = root / f".new-{secrets.token_hex(8)}"
    staged.mkdir()
    try:
        _write(staged, preset, logo)
        os.rename(staged, root / preset_id)
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise


def save_order(root: Path, order: list[str]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _replace(root / ORDER_FILE, yaml.safe_dump(order).encode())


def update(directory: Path, preset: PresetWrite, logo: tuple[LogoKind, bytes] | None) -> None:
    """Replace file by file; ``preset.yml`` last. Other files in the directory stay."""
    _write(directory, preset, logo)


def delete(directory: Path) -> None:
    """Take the preset out of sight in one step, then remove it."""
    gone = directory.with_name(f".gone-{secrets.token_hex(8)}")
    os.rename(directory, gone)
    if gone.is_symlink():
        gone.unlink()
    else:
        shutil.rmtree(gone)


def _write(directory: Path, preset: PresetWrite, logo: tuple[LogoKind, bytes] | None) -> None:
    if logo is not None:
        _replace(directory / f"logo.{logo[0]}", logo[1])
    if "logo" in preset.model_fields_set:
        for kind in MEDIA_TYPES:
            if logo is None or kind != logo[0]:
                (directory / f"logo.{kind}").unlink(missing_ok=True)
    _replace(directory / "instructions.md", preset.instructions.strip().encode() + b"\n")
    _replace(directory / "preset.yml", preset_yml(preset).encode())


def _replace(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}-{secrets.token_hex(8)}")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
