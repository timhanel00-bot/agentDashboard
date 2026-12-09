"""File bundles (PLAN.md 11.7): named lists of host paths, one YAML file each in
``<config>/bundles/<id>.yml`` (``~/.config/agentDashboard/bundles/``), editable by hand::

    name: Paper sources
    description: Data and drafts for the paper
    entries:
      - path: ~/papers/draft          # absolute or ~/...
        mode: link                    # link (default, live and read-only) or copy (frozen)
        via: mirror                   # for links: mirror (default) or mount
        name: draft                   # optional: the name it gets

A bundle is applied to a level (dragged onto the canvas or a node, ticked in the create
dialog, or named in a preset's ``bundles``): each entry becomes a share. Editing the bundle later
does not change shares made from it.
"""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

import yaml
from pydantic import ValidationError

from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.sharing.models import Bundle, BundleBody

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_FILE_BYTES = 256 * 1024


def slug_of(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48]
    return slug or "bundle"


class BundleStore:
    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)

    def _file(self, bundle_id: str) -> Path:
        if not ID_RE.match(bundle_id):
            raise GraphError(f"invalid bundle id {bundle_id!r} (a-z, 0-9, '-', '_')")
        return self.dir / f"{bundle_id}.yml"

    def list(self) -> list[Bundle]:
        if not self.dir.is_dir():
            return []
        result = []
        for path in sorted(self.dir.glob("*.yml")):
            if ID_RE.match(path.stem):
                result.append(self._load(path))
        return sorted(result, key=lambda b: b.name.lower())

    def get(self, bundle_id: str) -> Bundle:
        path = self._file(bundle_id)
        if not path.is_file():
            raise NotFound(f"bundle {bundle_id} not found")
        return self._load(path)

    def _load(self, path: Path) -> Bundle:
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError("file larger than 256 KiB")
            raw = yaml.safe_load(path.read_text("utf-8")) or {}
            if not isinstance(raw, dict):
                raise ValueError("the file must be a mapping with name and entries")
            raw.setdefault("name", path.stem)
            body = BundleBody.model_validate(raw)
        except (OSError, ValueError, yaml.YAMLError, ValidationError) as exc:
            text = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            return Bundle(id=path.stem, name=path.stem, file=str(path), errors=[text])
        return Bundle(**body.model_dump(), id=path.stem, file=str(path))

    def put(self, bundle_id: str | None, body: BundleBody) -> Bundle:
        if not body.name.strip():
            raise GraphError("a bundle needs a name")
        if bundle_id is None:
            base = candidate = slug_of(body.name)
            n = 2
            while self._file(candidate).exists():
                candidate = f"{base}-{n}"
                n += 1
            bundle_id = candidate
        path = self._file(bundle_id)
        self.dir.mkdir(parents=True, exist_ok=True)
        data = body.model_dump(mode="json", by_alias=True)
        if data.get("managed_by") is None:
            data.pop("managed_by", None)
        for entry in data["entries"]:
            for key in ("name", "repo", "as", "ref"):
                if entry.get(key) is None:
                    entry.pop(key, None)
            if entry.get("repo"):
                entry.pop("path", None)
                entry.pop("mode", None)
                entry.pop("via", None)
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        tmp = self.dir / f".{bundle_id}.{secrets.token_hex(4)}.tmp"
        tmp.write_text(text, "utf-8")
        os.replace(tmp, path)
        return self.get(bundle_id)

    def delete(self, bundle_id: str) -> None:
        path = self._file(bundle_id)
        if not path.exists():
            raise NotFound(f"bundle {bundle_id} not found")
        path.unlink()
